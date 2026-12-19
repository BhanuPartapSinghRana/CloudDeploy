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
  idle --> remove[Delete kind cluster]
  receiver --> remove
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

The image job uses read-only repository access. Its [local action](../.github/actions/kind/action.yml) loads the same image archive the optional publisher uses. It creates a private kubeconfig on the hosted runner, refuses an existing cluster and schedules cleanup even on failure. The application image uses `pullPolicy: Never` in CI. PostgreSQL runs in the cluster with generated credentials. The action uploads verification, performance and monitoring reports separately.

The rollback test runs with a fixed replica count. After it succeeds, Helm enables the chart's HPA on the restored release. A [non-root load pod](../ci/load-pod.yaml) uses the tested image, a read-only ConfigMap containing the client, and a temporary output volume. It receives no application Secrets or service account token. Its labels exclude it from the API Service and the Deployment's CPU measurements.

The [performance check](../scripts/kind_performance.py) combines HPA recommendations, Deployment readiness and application counters. Metrics Server supplies CPU usage. The runner reads the Prometheus text endpoint on each API pod before and after load. A new pod must serve successful reads and the change in total successful reads must equal the client count.

The [monitoring check](../scripts/kind_monitoring.py) runs alongside this same workload. The action checks the SHA-256 of kube-prometheus-stack 80.6.0 before installation. Prometheus discovers application endpoints through a ServiceMonitor. It also collects kube-state-metrics, kubelet and node exporter data. The runner uses loopback port forwards, retrieves the generated Grafana login in memory and executes the provisioned dashboard's queries through Grafana's data source proxy. It saves selected metrics and panel values without credentials.

The [CI overlay](../monitoring/ci.yaml) routes only [CloudDeployCILoad](../ci/load-alert.yaml) to a [ClusterIP webhook](../ci/alert-receiver.yaml). The receiver runs as a non-root user without a service account token. Its log records receipt time, alert status, fingerprint and incident start. Verification requires an active alert during the client's measured window and matching delivery of the resolved event after load. The deployment and cluster teardown jobs do not send external notifications.

After a successful main build the publisher can push to the API repository. Each environment uses a different role and a namespace RoleBinding. The runner needs network access to the EKS API. Restrict its runner group to this protected workflow. A publisher cannot deploy through EKS. A deployment role has broad control of workloads and secrets in its own namespace and must be treated as privileged there.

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
