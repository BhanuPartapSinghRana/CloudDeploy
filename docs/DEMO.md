# Demonstration and measurements

Start Compose and kind using the [installation guide](INSTALL.md). Keep an inspection terminal pointed at the generated kind kubeconfig. You can stop Compose before running monitoring if memory is limited.

## GitHub Actions

Leave the repository variable `AWS_ENABLED` set to `false`. In **Actions → CloudDeploy → Run workflow**, choose `main` and `development`. Pull requests and main pushes also exercise kind. Check your included GitHub Actions allowance before starting a run in a private repository.

1. Open the **image** job and expand **Verify rolling updates and automatic rollback in kind**. After Compose, the action creates a single-node kind cluster and deploys a development release with PostgreSQL. The [CI values](../helm/clouddeploy/ci.yaml) fix the replica count at two for reproducible observations. Use the local walkthrough for autoscaling.
2. The baseline uses the same source with a distinct image label and tag. The upgrade uses the exact tested commit image. During the rollout the verifier polls non-terminating pods and requests `/readyz` through the Kubernetes Service proxy. It requires ready versions to overlap, at least two ready pods in every sample and a final pair running the commit SHA.
3. A new tag on that image and a nonexistent readiness path trigger an expected Helm error after 50 seconds. The verifier requires a matching HTTP 404 readiness event, failed revision 3, and an automatic rollback to revision 2 recorded as revision 4. It checks `/healthz`, `/readyz`, the running image, the restored probe and the PostgreSQL release journal.
4. Check the cluster removal step and the skipped AWS jobs. Download **kind-verification** within seven days. Inspect `verification.json` for the sampled versions, health responses, release records and Helm history. Sampling cannot rule out an interruption between requests. On failure, use the rollout diagnostics in the job log and any partial report.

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
