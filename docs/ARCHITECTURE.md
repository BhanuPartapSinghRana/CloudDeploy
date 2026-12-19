# Architecture and trust boundaries

## Delivery pipeline

```mermaid
flowchart LR
  pr[PR or main] --> check[Checkout and install]
  check --> t[Ruff and pytest]
  pg[(Isolated PostgreSQL)] --- t
  t --> validate[Helm render and Terraform tests]
  validate --> image[Multi-stage image]
  image --> compose[Compose and smoke load]
  compose --> reports[GitHub artifacts]
  compose --> kind[Load tested image into kind]
  kind --> update[Baseline to SHA with two replicas]
  update --> bad[Inject failing readiness probe]
  bad --> recover[Check automatic rollback and journal]
  recover --> metrics[Enable Metrics Server and CPU HPA]
  metrics --> stack[Install kube-prometheus-stack]
  stack --> client[Load pod to ClusterIP Service]
  client --> data[Check Prometheus and Grafana during load]
  data --> receiver[Verify local firing and resolved notifications]
  client --> traffic[Verify more ready pods and served requests]
  traffic --> idle[Wait for scale-in and recheck version]
  idle --> baseline[Select stable pods and hold the CI HPA at two]
  receiver --> baseline
  baseline --> exitTest[Stop API process and verify kubelet restart]
  exitTest --> replace[Remove second pod and verify ReplicaSet replacement]
  replace --> incidents[Check both alert lifecycles and Service health]
  incidents --> crash[Commit marker and stop PostgreSQL immediately]
  crash --> replay[Verify automatic recovery, alert and journal]
  replay --> recreate[Delete database pod and retain PVC]
  recreate --> persist[Verify new pod UID, alert, rows and writes]
  persist --> pause[Pause API writers and capture both tables]
  pause --> dump[Stream pg_dump to runner memory]
  dump --> testRestore{Full restore matches source?}
  testRestore -- No --> abort[Fail without clearing tables]
  testRestore -- Yes --> loss[Commit row loss and verify empty tables]
  loss --> restore[Restore data and sequence from archive]
  restore --> verifyData[Compare both tables and verify API reads and writes]
  abort --> remove[Delete kind cluster]
  verifyData --> physical[Verify physical backup against WAL archive]
  physical --> markers[Capture target between two API commits]
  markers --> replayCopy[Recover a copy and compare both tables at target]
  replayCopy --> promote[Promote copy and prove separate writes]
  promote --> remove
  remove --> reports
  remove --> gate{Tests passed, main and AWS enabled?}
  gate -- Yes --> publish[OIDC publisher]
  publish --> registry[(Private ECR / SHA)]
  registry --> env{GitHub environment protection}
  env --> runner[Isolated Linux runner with OIDC]
  runner --> helm[Helm atomic rollout]
  helm --> http{Rollout, readiness, tag and DB read}
  http -- Pass --> journal[Record success]
  http -- Fail --> undo[Previous revision or first-install cleanup]
  undo --> verify[Verify recovery and fail job]
```

The image job uses read-only repository access. Its [local action](../.github/actions/kind/action.yml) loads the same image archive the optional publisher uses. It creates a private kubeconfig on the hosted runner, refuses an existing cluster and schedules cleanup even on failure. The application image uses `pullPolicy: Never` in CI. PostgreSQL runs in the cluster with generated credentials. The action uploads verification, performance, monitoring and incident reports separately.

The rollback test runs with a fixed replica count. After it succeeds, Helm enables the chart's HPA on the restored release. A [non-root load pod](../ci/load-pod.yaml) uses the tested image, a read-only ConfigMap containing the client, and a temporary output volume. It receives no application Secrets or service account token. Its labels exclude it from the API Service and the Deployment's CPU measurements.

The [performance check](../scripts/kind_performance.py) combines HPA recommendations, Deployment readiness and application counters. Metrics Server supplies CPU usage. The runner reads the Prometheus text endpoint on each API pod before and after load. A new pod must serve successful reads and the change in total successful reads must equal the client count.

The [monitoring check](../scripts/kind_monitoring.py) runs alongside this same workload. The action checks the SHA-256 of kube-prometheus-stack 80.6.0 before installation. Prometheus discovers application endpoints through a ServiceMonitor. It also collects kube-state-metrics, kubelet and node exporter data. The runner uses loopback port forwards, retrieves the generated Grafana login in memory and executes the provisioned dashboard's queries through Grafana's data source proxy. It saves selected metrics and panel values without credentials.

The [CI overlay](../monitoring/ci.yaml) routes the [load alert](../ci/load-alert.yaml), two [API alerts](../ci/incident-alerts.yaml) and two [PostgreSQL alerts](../ci/postgres-alerts.yaml) to a [ClusterIP webhook](../ci/alert-receiver.yaml). The receiver runs as a non-root user without a service account token. It records the alert name, affected pod when present, delivery time, status, fingerprint and incident start. External notifications are disabled.

The [incident verifier](../scripts/kind_incidents.py) accepts only the hosted workflow's private kind context. Before each fault it compares the live kube-system namespace UID with the one captured immediately after cluster creation, checks the single node, walks the Deployment and ReplicaSet ownership chain and validates the commit image and two available replicas. It targets one container or pod in `clouddeploy-development` and waits for full recovery and alert clearance before continuing. Kubernetes performs the repair. The verifier makes no manual replica or restart adjustments.

After the load test proves scale-out and scale-in, the verifier checks the HPA target and confirms both current and desired counts are two. A conditional JSON Patch changes only that temporary HPA's maximum from four to two. This prevents startup CPU from triggering a second scaling cycle that could remove the restarted pod. The deployment already has two replicas. The cluster is deleted after the drills, so the cap lasts only for this test.

The restart rule detects an increase in the API container restart counter. The pod loss rule compares recent pod presence with current kube-state-metrics data. Rules bind to the two pod names selected after scale-in, which keeps autoscaler removals out of the test. The verifier checks the Prometheus firing state and Alertmanager fingerprint for the affected pod, pairs the firing and resolved webhook receipts, and checks that the release journal and running version are unchanged.

The [database verifier](../scripts/kind_postgres.py) requires a successful API incident report for the current run and SHA. It checks the isolated cluster, the Helm StatefulSet, the named PostgreSQL container and the bound volume claim before each fault. The kubelet restarts the crashed server. The StatefulSet controller replaces the deleted pod under the same name with a new UID. The second alert compares pod UIDs so a replacement between scrapes cannot hide the loss of the original pod.

The [data comparison](../scripts/postgres_data.py) reads all releases directly through a local Unix socket inside PostgreSQL and independently through FastAPI. CI normalizes timestamp offsets to UTC, compares every field in descending ID order and records row counts and SHA-256 digests. The API page is limited to 100 rows. A larger journal fails the drill to prevent a partial comparison. Every marker write must return HTTP 201 and append exactly one row. The [report writer](../scripts/postgres_report.py) omits credentials and row contents.

The [backup drill](../scripts/kind_backup.py) accepts only the preceding successful PostgreSQL report for the same run and commit. It checks cluster ownership, StatefulSet, database pod, claim, volume and the live journal. An authenticated marker identifies this run and attempt. Scaling the API to zero uses Kubernetes [HPA maintenance mode](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/#implicit-maintenance-mode-deactivation). The job waits for terminating pods to exit so their final dashboard writes are included.

The [archive code](../scripts/postgres_backup.py) runs the matching PostgreSQL tools inside the database pod. A binary stream carries one [custom-format pg_dump](https://www.postgresql.org/docs/16/app-pgdump.html) to runner memory. The job verifies the digest and archive contents, restores into a fresh database created from `template0`, compares it with the source and removes that copy. Before clearing data the verifier checks the source again. Inside an exclusive transaction it checks the database name, system identifier, counts and marker. After committing it verifies empty tables and a reset sequence with another connection.

The original schema remains in place. A [data-only pg_restore](https://www.postgresql.org/docs/16/app-pgrestore.html) uses the same verified bytes and runs in a single transaction. The comparison covers both tables, their column definitions, constraints, indexes and release identity sequence. Sample latency values use PostgreSQL's binary float representation. After restoration the action scales the API back to two, verifies the Service and writes one more release. On failure, diagnostics and cluster cleanup still run. Only [report files](../scripts/backup_report.py) are eligible for upload.

After a successful main build the publisher can push to the API repository. Each environment uses a different role and a namespace RoleBinding. The runner needs network access to the EKS API. Restrict its runner group to this protected workflow. A publisher cannot deploy through EKS. A deployment role has broad control of workloads and secrets in its own namespace and must be treated as privileged there.

## Point-in-time recovery

The [CI Helm profile](../helm/clouddeploy/ci.yaml) enables [continuous WAL archiving](https://www.postgresql.org/docs/16/continuous-archiving.html) and [commit timestamp tracking](https://www.postgresql.org/docs/16/runtime-config-replication.html#GUC-TRACK-COMMIT-TIMESTAMP) on the development StatefulSet. PostgreSQL writes each completed segment to a temporary file on the same disposable volume, outside `PGDATA`, then renames it. If a file already exists the command accepts only identical bytes. Ordinary development, staging and production values leave these extra arguments empty.

```mermaid
flowchart TD
  api[FastAPI] --> source[(Original PostgreSQL)]
  source -->|archive_command| wal[(WAL archive on temporary PVC)]
  source -->|pg_basebackup without WAL| base[Physical backup]
  base --> verify[pg_verifybackup]
  wal --> verify
  verify -->|Copy base into a new directory| copy[(Socket-only PostgreSQL)]
  wal -->|restore_command| copy
  copy --> pause{Paused at requested time?}
  pause -->|Yes| compare{Do both tables match the target?}
  compare -->|Match| fork[Promote on a new timeline and test a write]
  fork --> recheck[Check the original Service still serves both markers]
  pause -->|No| stop[Fail the drill and clean up]
  compare -->|Mismatch| stop
```

1. The [workflow verifier](../scripts/kind_pitr.py) checks cluster ownership, storage, database identity and the journal from the preceding logical restore. The [PostgreSQL helper](../scripts/postgres_pitr.py) takes a physical [base backup](https://www.postgresql.org/docs/16/app-pgbasebackup.html) with `--wal-method=none`. It checks the SHA-256 manifest and required WAL with [pg_verifybackup](https://www.postgresql.org/docs/16/app-pgverifybackup.html), and confirms the backup contains no WAL files.
2. FastAPI commits the first marker after the backup. A short transaction holds shared table locks while PostgreSQL reads both tables and its UTC clock. After the second marker, the verifier checks the actual transaction commit times on either side of the target. It requests a WAL switch and waits for the completed segment to reach the archive.
3. PostgreSQL starts on a private Unix socket using a copy of the backup, `recovery.signal`, an archive-only restore command and [time-based recovery with a pause](https://www.postgresql.org/docs/16/runtime-config-wal.html#RUNTIME-CONFIG-WAL-RECOVERY-TARGET). There is no replication connection or TCP listener. The verifier checks the replay timestamp and the actual segment reads, including the segment archived after the backup. It compares the complete target release journal, sample rows, schema and system identity before promotion.
4. Resuming replay at the target starts a new timeline. The verifier tests a write on that timeline, stops the copy and checks the original journal through SQL, FastAPI and the Kubernetes Service. The [report writer](../scripts/pitr_report.py) exports only measurements, identifiers and fingerprints. PostgreSQL files and the WAL archive disappear with the pod and cluster.

This arrangement tests the recovery procedure within one failure domain. It cannot demonstrate survival of volume loss, off-site durability, production recovery times or application failover.

## Runtime

```mermaid
flowchart TB
  viewer[Operator browser] --> gateway[Optional TLS Ingress or port-forward]
  subgraph k[Kubernetes / one environment]
    gateway --> svc[ClusterIP service :80]
    svc --> a[API pod :8080]
    svc --> b[API pod :8080]
    cfg[ConfigMap and existing Secret] -.-> a & b
    ms[Metrics Server] --> hpa[HPA CPU utilization]
    hpa --> deploy[Deployment / maxUnavailable 0]
    deploy --> a & b
    sm[ServiceMonitor] -.-> svc
  end
  a & b --> db[(PostgreSQL)]
  subgraph obs[Monitoring namespace]
    prom[Prometheus] --> am[Alertmanager]
    graf[Grafana] --> prom
  end
  sm --> prom
  node[Node exporter, kubelet and kube-state-metrics] --> prom
  eks[EKS control plane] --> cw[CloudWatch Logs]
```

The browser uses the same origin as FastAPI. A single container serves the static files, release API, probes and Prometheus exposition. This keeps assets and API versioned together. Each pod runs one process with a pool of up to six PostgreSQL connections. Budget up to six connections per pod including rolling surge and reserve capacity for administrators. Configure database limits and a pooler before running large replica counts.

| Path | Contract |
| --- | --- |
| `GET /`, `/docs`, `/openapi.json` | Dashboard, interactive schema and machine-readable API |
| `GET /healthz` | Process responds, independent of the database |
| `GET /readyz` | A pooled connection can query the journal |
| `GET /api/releases?limit=10&before=123` | Newest first, exclusive numeric cursor, up to 100 rows |
| `POST /api/releases` | Bearer token, service, version, outcome, optional duration in milliseconds |
| `GET /api/overview?minutes=15` | 60 aligned buckets. Choices are 5, 15, 60, 360 and 1440 minutes |
| `GET /metrics` | Prometheus counters, latency histogram and runtime statistics |

### Data and failure semantics

Each environment gets a separate database. The local StatefulSet uses one 1 GiB PVC. AWS uses separate roles and databases on a private RDS instance. The app initializes additive schema changes in a transaction guarded by a PostgreSQL advisory lock. Track future breaking changes in explicitly ordered migrations. Expand first, release readers and writers, then remove old fields after the rollback window. Helm cannot restore database changes.

The charts use completed `/api/` requests, including dashboard reads. A five-second per-process flush merges samples in PostgreSQL. The chart includes the current partial interval, treats empty buckets as zero volume, and drops a sample if storage is unavailable. History expires after about 25 hours on a subsequent flush. The journal has independent retention. Success excludes 4xx and 5xx. Latency measures server response generation. Load reports include client and transport time. The alert ratio counts 5xx only. Probes and Prometheus scrapes stay outside the application totals.

A failed Helm upgrade triggers atomic recovery. A successful upgrade that fails live verification is explicitly rolled back. The first install has no earlier revision and is uninstalled on failure. A journal write failure after verified delivery fails the job and requires reconciliation. It does not undo a healthy release. A journal entry documents an observation and cannot initiate a deployment.

### Network and secrets

The AWS VPC spans two availability zones. Private subnets host the cluster and database. The public subnets carry outbound NAT infrastructure. Private EKS access is the default. A public endpoint is optional with fixed trusted CIDRs only. The security group on RDS accepts PostgreSQL from the EKS cluster security group. Public load balancing, DNS, ingress controller, certificate provisioning, authentication gateway and a private runner are operator integrations. Local access uses loopback only.

Never expose this dashboard directly to the public internet. Read routes, docs and metrics are designed for a trusted internal network. Restrict ingress to authenticated operators, block external access to metrics and docs, and use trusted TLS. Rotate the write token by updating the runtime Secret and restarting the Deployment. The dashboard sends it only on submission. App pods have no mounted service-account token. Protect the database URL and kubeconfigs like passwords.
