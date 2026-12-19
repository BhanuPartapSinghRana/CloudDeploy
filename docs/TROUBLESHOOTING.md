# Troubleshooting

Start by identifying the target. Never diagnose the local demo against a production context. Use the project kubeconfig shown in [installation](INSTALL.md). Avoid printing Secrets or the full interpolated Compose configuration into CI logs.

| Symptom | Inspect | Recovery |
| --- | --- | --- |
| Docker cannot connect | `docker version`, `docker context show` | Start Docker Desktop with Linux containers or the Linux daemon. Wait for a Server section. |
| Address already in use | `docker compose ps` | Set APP_PORT or PG_PORT in .env and recreate. Update browser and load URLs accordingly. |
| Login fails after regenerating .env | `docker compose logs --tail=40 db` | Recover the original password or change it in PostgreSQL. A populated volume ignores initialization variables. Purge only disposable data. |
| API starts but is unready | `kubectl -n clouddeploy-development logs deploy/clouddeploy --tail=50` | Check DNS, DB role and database, security group, secret keys and statement timeout. A live process can still have a failed dependency. |
| kind image import reports missing digest | Inspect `docker image inspect clouddeploy:local` on the host | Use the provided kind build with --provenance=false. Allow the database image to pull directly inside the node. |
| HPA reports unknown | `kubectl top pods -A`, `kubectl -n kube-system logs deploy/metrics-server` | Wait for two samples. Check APIService registration, kubelet reachability and container CPU requests. Use the insecure certificate flag only in the disposable kind setup. |
| HPA already at maximum | Inspect current CPU, ready containers and previous rollout times | Allow the 120-second stabilization period plus metric lag. Run scaling on an idle cluster. Stop other local demos before retrying. |
| CI cannot establish a baseline or scale back in | Inspect `kind-performance/autoscaling.csv`, the HPA description and Metrics Server rollout in the image job | Check CPU readings, scaling conditions and readiness. CI waits up to 150 seconds per idle phase and requires two consecutive settled samples. |
| CI reports missing traffic on new pods | Compare `before`, `after` and `load.status` in `performance.json` | Check the Service selector, pod restarts, connection renewal and the API's Prometheus counter labels. Extra readers or a counter reset can also cause reconciliation to fail. |
| Helm timeout or port-forward dies | `helm history clouddeploy -n clouddeploy-development`, pod events and logs | Check PVC, image tag, Secret and first-pull times. A port-forward targets a specific pod. Restart it after an update. Do not delete release Secrets to clear a pending operation. |
| Missing Prometheus data | `kubectl get servicemonitors -A`, targets, `kubectl -n monitoring get pods` | Confirm CRDs exist, ServiceMonitor label release=observability, port http and environment namespace selection. Send API traffic and allow several scrapes. |
| CI dashboard query returns no series | Check the provisioned dashboard UID, data source UID, `panels` and `samples` in the monitoring artifact | Ensure the dashboard ConfigMap is labeled `grafana_dashboard=1` in monitoring, the data source UID is `prometheus` and the workload has generated requests. |
| CI misses an alert or its resolution | Compare `rule_state`, `alertmanager_active` and the receiver's `deliveries` timestamps | Check the CI rule selector, rate window, local receiver route and `send_resolved`. Confirm the receiver pod is ready. Use the job diagnostics after cluster cleanup. |
| Incident drill stops before injection | Check the cluster UID, runner type, image SHA and the two available replicas | Use a fresh hosted workflow run. Check that the load test completed and that kube-state-metrics exports the target pod and restart counter. Keep the cluster identity checks enabled. |
| The verifier times out waiting for HPA status or the patch is rejected | Compare `kubectl describe hpa` in the diagnostics with `kind-performance/autoscaling.csv` | The HPA can take another reconciliation cycle to report the Deployment's current count. The verifier waits up to 60 seconds. Confirm the CI target, two current and desired replicas, and limits of two to four. |
| Replica recovered but the drill failed | Compare `kind-incidents/timeline.csv`, pod identities and `incidents.json` | Check the named rule in Prometheus and the matching fingerprint and start time in both webhook deliveries. An alert can still be active after the API recovers because the rule looks back 60 seconds. |
| PostgreSQL drill did not start | Check the API incident result, `clouddeploy-db` StatefulSet, PVC binding and kube-state-metrics series | The first fault requires a ready PostgreSQL container, the expected Helm release and recent samples for its exact UID. Keep the cluster and volume guards enabled. |
| Readiness or journal probes return HTTP 503 | Compare `ready_http`, `journal_http`, `live_http` and `db_ready` in `kind-postgres-incidents/timeline.csv` | Short database interruptions can invalidate pooled connections. Check whether liveness stayed healthy, the database became ready and fresh reads succeeded. HTTP 0 denotes a transport failure. |
| The database name matches but the recovery check fails | Compare `before`, `after`, `storage`, `storage_after` and server start times | A container restart must retain the pod UID. Pod replacement must change it. Both require the original claim, volume and database identifier. Investigate missing startup recovery evidence in the crash drill. |
| The release digests differ | Inspect `before_data`, `recovered_data` and `write_data` | Only the explicit marker writes should alter the journal. Check IDs, UTC timestamps, all release fields and any concurrent writers. Preserve the failed report and never overwrite the baseline to make a comparison pass. |
| Backup preflight or pause fails | Inspect the preceding PostgreSQL incident result and `kind-postgres-recovery/timeline.csv` | Verify the run, commit, pod, claim and journal match. Check for terminating API pods and final dashboard writes. A scaling error or active writer blocks loss simulation. |
| Archive rehearsal fails | Compare the archive metadata, `source` and `trial` in `recovery.json` | Check the PostgreSQL tools inside the pod and the role's ability to create a scratch database. The job rejects an incomplete archive or mismatched copy before clearing rows. Keep the archive out of logs. |
| In-place recovery or API restart fails | Locate the first failed phase and compare `empty`, `restored` and `after_write` | Check the row and schema digests, sequence value, API rollout and marker ID. A failed job still removes the cluster. Reproduce on a fresh hosted run with AWS disabled. |
| Physical backup or archive verification fails | Inspect `kind-postgres-pitr/timeline.csv`, the CI Helm arguments and `primary.archive_failures` | The pod needs a writable archive outside the data directory, working local replication authentication and enough space. Check the base backup and archived WAL together. Keep both out of the logs. |
| PITR cannot reach its requested pause | Compare marker commit timestamps, UTC target, archived segment and `paused.last_replay_at` when available | Verify the later commit was archived. Check the recovery signal and restore command. Never bypass the pause or substitute the latest available state for the target. |
| Recovered data differs or promotion fails | Compare `expected`, `recovered`, the paused and promoted timeline IDs, and `copy_write` | Each target row and the schema must match. A forward sequence gap alone can be valid. Check that the next ID is safe and the original Service still sees the later marker. Never direct the Service to this CI copy. |
| Local probes time out across unrelated pods | `docker stats --no-stream`, `kubectl top nodes` | Pause the project's Compose stack and finish large builds or Terraform provider tests before installing monitoring. Increase available memory or run phases separately. |
| ECR publish fails | Inspect configured role, region, repository and exact commit tag | Verify exact GitHub subject, IAM audience, SHA immutability and ECR permissions. Use a new commit for changed content. |
| EKS connection fails | `aws sts get-caller-identity`, `kubectl config current-context`, `kubectl auth can-i patch deployments -n clouddeploy-staging` | Confirm runner routing, private DNS, fixed egress, cluster access entry and bootstrap RoleBinding. |
| Bootstrap fails after some SQL ran | Check RDS role/database existence as administrator | Reconcile the affected environment, restore its Secret or change the role password and recreate the Secret. Keep all other environments intact. |
| Terraform destroy fails | Review ECR contents, RDS protection and orphaned network interfaces | Follow the deployment teardown order. Verify final snapshot ID uniqueness and remove only the intended resources. |

### Failure triage

```sh
kubectl -n clouddeploy-development get events --sort-by=.metadata.creationTimestamp
kubectl -n clouddeploy-development describe deployment clouddeploy
kubectl -n clouddeploy-development describe hpa clouddeploy
kubectl -n clouddeploy-development get endpointslices
kubectl -n clouddeploy-development logs deploy/clouddeploy --previous
```

For a failed revision compare the requested image with the running tag, probe path, secret reference and last successful revision. Verify the earlier version and perform a DB-backed read before declaring recovery. Record the incident separately if the journal is unavailable.
