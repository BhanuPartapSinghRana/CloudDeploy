# Demonstration and measurements

Start Compose and kind using the [installation guide](INSTALL.md). Keep an inspection terminal pointed at the generated kind kubeconfig. You can stop Compose before running monitoring if memory is limited.

## GitHub Actions

Leave the repository variable `AWS_ENABLED` set to `false`. In **Actions → CloudDeploy → Run workflow**, choose `main` and `development`. Pull requests and main pushes also exercise kind. Check your included GitHub Actions allowance before starting a run in a private repository.

1. Open the **image** job and expand **Verify rollout, scaling, alerts and API and PostgreSQL recovery in kind**. After Compose, the action creates a single-node kind cluster and deploys a development release with PostgreSQL. The [CI values](../helm/clouddeploy/ci.yaml) keep two replicas during the rollout checks.
2. The baseline uses the same source with a distinct image label and tag. The upgrade uses the exact tested commit image. During the rollout the verifier polls non-terminating pods and requests `/readyz` through the Kubernetes Service proxy. It requires ready versions to overlap, at least two ready pods in every sample and a final pair running the commit SHA.
3. A new tag on that image and a nonexistent readiness path trigger an expected Helm error after 50 seconds. The verifier requires a matching HTTP 404 readiness event, failed revision 3, and an automatic rollback to revision 2 recorded as revision 4. It checks `/healthz`, `/readyz`, the running image, the restored probe and the PostgreSQL release journal.
4. After recovery, Helm enables autoscaling from two to four replicas. Wait for the HPA to report CPU usage at or below the 50% target and two available replicas. The load pod sends 12 concurrent streams of reads to `GET /api/releases` through the ClusterIP Service for 90 seconds. Each client requests again as soon as a response completes. Connections renew every ten requests so new pods can receive traffic.
5. The run must show CPU pressure, a higher desired count, extra available replicas, successful reads on a new pod and no client errors. After traffic stops, the verifier waits for two consecutive idle samples at the minimum and checks the running SHA again. Only CI shortens the scale-down stabilization window from 120 to 30 seconds. Metrics collection and controller timing add delay.
6. In the same step, find **Deploy Prometheus, Grafana and Alertmanager in kind** and **Verify dashboards, alerts, load and HPA scale-out and scale-in**. The stack starts before the load client. The log shows request rate, Prometheus rule state and whether Alertmanager currently has an active alert.
7. Watch **Exercise API process termination and pod loss, verify alerts and recovery** after the load alert clears. The two [incident drills](#incident-drills) run sequentially.
8. Watch **Verify PostgreSQL crash recovery, pod replacement, alerts and journal integrity**. Check the [database evidence](#postgresql-recovery) after both faults.
9. Watch **Back up PostgreSQL, rehearse restoration, simulate data loss and verify recovery** and follow the [backup and restore checklist](#backup-and-restore).
10. Watch **Verify PostgreSQL point-in-time recovery from archived WAL**. Use the [PITR checklist](#point-in-time-recovery) to compare the two timelines.
11. Confirm cluster removal and skipped AWS jobs. Open the run summary or download the artifacts within seven days. On failure, inspect the image job log and any partial reports.

| Artifact | Evidence |
| --- | --- |
| `kind-verification` | `verification.json` contains readiness samples, release records and Helm history. |
| `kind-performance` | `performance.md` shows throughput, latencies, ten-second windows, HPA phases and reads per pod. |
| `kind-performance` | `performance.json` contains the workload, samples, per-pod counters, rescale events and final readiness response. |
| `kind-performance` | `autoscaling.csv` records UTC sample time, phase, CPU utilization, desired, configured, ready and available replica counts, and whether scaling is active. |
| `kind-monitoring` | `monitoring.md` summarizes peaks, Grafana panel checks, rule health and notification receipts. |
| `kind-monitoring` | `monitoring.json` contains component versions, PromQL, observed values, states and webhook evidence. `signals.csv` aligns the sampled metrics with elapsed client time. |
| `kind-incidents` | `incidents.md` summarizes the fault, impact and recovery. `incidents.json` contains identities, PromQL, timeline and matched receipts. `timeline.csv` records individual observations. |
| `kind-postgres-incidents` | `incidents.md` summarizes each database fault. `incidents.json` records Kubernetes and database identities, journal digests, PromQL and receipt pairs. `timeline.csv` records readiness, liveness, journal reads and alert states. |
| `kind-postgres-recovery` | `recovery.md` summarizes integrity and timings. `recovery.json` contains the archive digest, checkpoint fingerprints and write evidence. `timeline.csv` records UTC timestamps and duration for each phase. |
| `kind-postgres-pitr` | `pitr.md` lists the recovery target, markers and elapsed times. `pitr.json` adds commit times, replay position, timelines, segment hashes and data fingerprints. `timeline.csv` records every phase. |

The CI load alert evaluates every five seconds. It requires more than ten successful release reads per second over a 45-second rate window for ten seconds. Look for a firing notification during load and a resolved notification with the same fingerprint and start time after traffic stops. The rolling window can keep the alert active during cooldown. The five service rules retain their normal thresholds. This test verifies the notification path and checks their evaluation health. It does not force five separate incidents.

Compare the six Grafana queries with the [dashboard](../monitoring/dashboard.json). Dashboard expressions use longer windows than the CI report. Prometheus estimates p95 from server histogram buckets, while the performance report measures complete client requests. Missing samples remain blank in CSV or null in JSON.

CPU percentages are relative to the 40 millicore request per API pod. They can exceed 100%. Latencies use nearest-rank percentiles and include reading the response. Time windows group requests by start time. The single-node runner shares CPU with PostgreSQL, the load client and the control plane. Sampling cannot rule out an interruption between requests.

## Incident drills

Use the same GitHub Actions run described above. These drills operate only on the disposable hosted kind cluster. They wait for a healthy two-replica baseline, a verified SHA and recent kube-state-metrics samples.

Check `incident_hpa` in the JSON report. After the HPA demonstrates scaling from two to four and back under load, the verifier lowers its maximum to two for the drills. This isolates the kubelet and ReplicaSet responses from any additional scaling caused by container startup. The normal Helm values stay unchanged.

| Fault | Prometheus evidence | Recovery evidence |
| --- | --- | --- |
| SIGTERM to one Uvicorn process | `CloudDeployCIProcessRestart` detects an increased restart counter for the chosen pod. | Same pod UID, different container ID and exactly one additional restart. |
| Normal deletion of the other API pod | `CloudDeployCIPodLoss` detects that a recently present pod has disappeared. | A different pod name and UID, with the surviving replica unchanged. |

For each drill compare the first observation of two available replicas and successful database-backed Service checks with the notification times. The verifier samples readiness and the latest release records. It checks both the running version and journal again at the end. The rules evaluate every five seconds, use a 60-second lookback and hold for five seconds. Recovery may precede alert delivery. Confirmation of resolution can take another minute. Each drill has a 125-second observation budget.

These tests demonstrate native container restart and pod replacement after controlled faults. They do not exercise a node failure or a multi-zone outage. A successful sample cannot rule out a brief interruption between polls.

## PostgreSQL recovery

The database drills run against `clouddeploy-db-0` in the hosted development cluster. The job has a 20-minute ceiling, with up to 150 seconds of observation per database fault. Inspect the [saved evidence](../reports/README.md#postgresql-recovery) to demonstrate the checks without starting a runner.

| Fault | Required Kubernetes and PostgreSQL evidence | Alert |
| --- | --- | --- |
| [Immediate server shutdown](https://www.postgresql.org/docs/16/app-pg-ctl.html) | Same pod UID, new container ID, one additional restart, automatic recovery in PostgreSQL's startup log | `CloudDeployCIPostgresRestart` |
| Normal deletion of the database pod | Same StatefulSet and pod name, different pod UID, original bound claim and volume | `CloudDeployCIPostgresPodLoss` |

1. Compare the database system identifier and server start time before and after each fault. The identifier must stay constant and the start time must advance.
2. Compare `before_data` and `recovered_data` in each incident. The committed test marker must survive and the release counts and digests must match. Then check `write_data` for one additional marker. Four markers in total must have been added to the original journal.
3. Inspect the probe timeline from one pinned API pod. A database outage can return HTTP 503 for readiness and journal reads while liveness stays HTTP 200. These are separate requests, and their statuses can differ as connections recover. CI checks the full journal again through the Kubernetes Service after each new write.
4. Match the old pod UID in Prometheus and Alertmanager and check the firing and resolved webhook receipts share a fingerprint and start time. Each rule evaluates every five seconds with a five-second hold and 60-second lookback. Delivery can occur after the database is healthy again.

These two incidents cover one PostgreSQL instance and its existing volume. Dashboard counters keep changing during the incidents. The next drill pauses writers to compare dashboard data as well.

## Backup and restore

Open the [measured backup report](../reports/README.md#backup-and-restore) or inspect the `kind-postgres-recovery` artifact from the same run. The job pauses the API during this test. It uses only the disposable kind database.

1. Check that `initial` in `recovery.json` matches `final_data` in the PostgreSQL incident artifact. A new authenticated marker becomes the last release before backup.
2. Compare `source` with `trial`. The full restore must reproduce all release and sample rows, schema checks and sequence state in a clean database before the job can clear any source rows.
3. Check `empty` for two zero counts, a reset identity sequence and the original schema fingerprint. The check reads committed state from a new connection.
4. Compare `restored` with `source`. Every field and digest must agree. After two API replicas return, check `ready`, `live` and `after_write`. The new marker must receive the next ID and appear in the SQL and HTTP journal with every prior record.
5. Compare `loss_to_verified_s`, `loss_to_service_s` and `maintenance_s`. The first two start at confirmation of the loss transaction. The maintenance interval starts earlier, at the scale-down request. It includes the backup and rehearsal. These workflow observations cannot establish exact client outage times.

To check the reported fingerprints yourself, run this from the repository in a POSIX shell with GitHub CLI and Python 3. Set `RUN_ID` to the number in the Actions URL. You can also run the Python portion on the saved `reports/backup-<run-id>/recovery.json` after the artifact expires.

```sh
gh run download "${RUN_ID:?Set RUN_ID first}" -n kind-postgres-recovery -D ".local/backup-$RUN_ID"
python3 - ".local/backup-$RUN_ID/recovery.json" <<'PY'
import json, sys
from pathlib import Path

r = json.loads(Path(sys.argv[1]).read_text())
assert r["passed"] and r["source"] == r["trial"] == r["restored"]
for table in ("releases", "samples"):
    assert r["source"][table]["count"] > 0 and r["empty"][table]["count"] == 0
    print(table, r["restored"][table])
assert r["after_write"]["marker_id"] == r["restored"]["sequence"]["last_value"] + 1
print("Verified report for run", r["run_id"], "commit", r["sha"])
PY
```

The logical archive is ephemeral. The following drill uses a separate physical backup and WAL archive.

## Point-in-time recovery

Open the [PITR results](../reports/README.md#point-in-time-recovery) or download `kind-postgres-pitr` for a new run. The [architecture diagram](ARCHITECTURE.md#point-in-time-recovery) shows how the original server and recovery copy stay separate.

1. Match the starting journal in `initial` to the preceding logical restore's `after_write`. Check `base.verified`, the manifest digest and the WAL range. Both marker writes happened after the physical backup.
2. Check that `included.committed_at` precedes `target_utc` and `excluded.committed_at` follows it. The target came from the PostgreSQL clock. The last replayed transaction can precede the target when there was no commit at that exact instant.
3. Inspect `segments` for the base segment and the post-backup segment in `archive.last_archived_wal`. Each entry identifies a successful restore command. The workflow requires a paused server and compares all releases, dashboard samples and schema details with the target snapshot.
4. Compare `paused.timeline` with `promoted.timeline`. The promoted copy must accept a new release without altering any recovered row. Sequence gaps are possible. The original Service should still serve the later marker, with the same journal digest it had before the copy started.
5. Compare `verified_s` and `writable_s`. Both start when the verifier begins copying the verified base into a fresh directory. They include command transport and checks. The application stays connected to the original server throughout this drill.

To check the saved evidence, point this Python snippet at the extracted JSON file. Use the same command on a saved repository report by changing the path.

```sh
python3 - pitr.json <<'PY'
import json, sys
from datetime import datetime
from pathlib import Path

d = json.loads(Path(sys.argv[1]).read_text())
time = datetime.fromisoformat
assert d["passed"] and d["base"]["verified"] and d["paused"]["paused"]
assert (time(d["included"]["committed_at"]) <= time(d["paused"]["last_replay_at"])
        <= time(d["target_utc"]) < time(d["excluded"]["committed_at"]))
assert time(d["included"]["committed_at"]) < time(d["target_utc"])
for key in ("releases", "samples", "schema_sha256", "system_id"):
    assert d["expected"][key] == d["recovered"][key]
segments = {s["name"] for s in d["segments"]}
assert {d["base"]["start_segment"], d["archive"]["last_archived_wal"]} <= segments
assert d["promoted"]["timeline"] > d["paused"]["timeline"]
assert d["live_after_commits"]["sha256"] == d["final"]["sha256"]
print("Checked recovery to", d["target_utc"], "in run", d["run_id"])
PY
```

The source volume holds the WAL archive. Both servers run in the same temporary pod. Backups and WAL files are excluded from artifacts. Off-site retention, volume loss, multi-node failover, application cutover and RDS require separate validation.

## Walkthrough

1. Show [the development dashboard](http://127.0.0.1:8080) and the three service checks. Compare `/healthz` with `/readyz`. Check the automatically recorded Compose outcome. Use the generated token to add any subsequent observed releases. The table updates immediately. Metrics refresh every ten seconds.
2. Run `python scripts/load.py --users 10 --seconds 30`. Choose **Last 5 minutes** and point to the real request counts. Compare the in-process average with client p95 in `reports/runs/load.json`.
3. Run `python scripts/kind_demo.py up` and inspect pods. The Helm installer records a release automatically. Use `python scripts/kind_demo.py serve` in a separate terminal to access the cluster UI on 8081.
4. Wait for idle CPU and an HPA replica count below four. Watch `kubectl -n clouddeploy-development get hpa,pods -w`. In another terminal run `python scripts/kind_demo.py scale`. The script polls ready and desired counts during 100 seconds of concurrent reads. It fails if ready capacity never rises or any client sees an error. The port-forward targets one pod. This exercise measures controller behavior and client time through the tunnel. Use a load balancer for a capacity study.
5. Stop the UI forward before upgrades. Run `python scripts/kind_demo.py rollout`. The script builds a distinct versioned image, waits for the rolling update, then deliberately sets a nonexistent readiness path on a second upgrade. Expect one Helm error. Helm restores the last release. The wrapper checks revision status, probes the running version and reads PostgreSQL again. Reconnect the port-forward to see the journal.
6. Run `python scripts/monitor.py install` and wait for image pulls and dashboard provisioning. Run `python scripts/monitor.py check`. Inspect CPU, memory, request rate, latency, error ratio and available replicas. A quiet API may have no histogram observations yet. Refresh the kind dashboard for several scrape intervals.
7. Review `reports/runs/rolling.json`, `history.json` and `recovery.json`. Check for old and new images together, the failed revision, the rollback description and the final version. Readiness samples alone cannot prove zero downtime.

## Observability

Use separate terminals for `python scripts/monitor.py grafana` and `python scripts/monitor.py prometheus`. Open [Grafana](http://127.0.0.1:3000) and search **CloudDeploy** under Dashboards. The EKS profile adds bundled Kubernetes dashboards. The lighter kind profile keeps only the CloudDeploy dashboard and custom alert rules. Open [Prometheus targets](http://127.0.0.1:9090/targets) and [alerts](http://127.0.0.1:9090/alerts). Use the admin username and read the generated password only in a private terminal.

```sh
kubectl -n monitoring get secret grafana-login -o jsonpath='{.data.admin-password}' | base64 -d
```

PowerShell equivalent

```powershell
[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String((kubectl -n monitoring get secret grafana-login -o jsonpath='{.data.admin-password}')))
```

The app alert group covers unavailability, failed scrapes, high server error ratio, slow p95 and sustained maximum replicas. The Helm stack includes Alertmanager. Rules evaluate locally. No outbound paging destination is configured. Add an approved receiver and route with mounted Secret files before relying on notifications. Monitoring data uses ephemeral storage. For durable cloud operation add an EBS CSI driver, appropriate storage classes and volume claims or remote write. Back up Grafana data if adding dashboards outside Git.

### Useful PromQL

```promql
sum by (namespace) (rate(clouddeploy_http_requests_total[2m]))
histogram_quantile(0.95, sum by (namespace, le) (rate(clouddeploy_request_duration_seconds_bucket[5m])))
sum by (pod) (rate(container_cpu_usage_seconds_total{container="api"}[2m]))
sum by (pod) (container_memory_working_set_bytes{container="api"})
```

## Cleanup

`python scripts/cleanup.py --confirm clouddeploy` destroys both local databases, the dedicated kind cluster, project image tags and the local credentials. This command assumes the project-generated `.env` is disposable. It preserves other clusters, unrelated images, downloaded tools, the virtual environment, AWS files and reports. Use the targeted stop commands when retaining data.
