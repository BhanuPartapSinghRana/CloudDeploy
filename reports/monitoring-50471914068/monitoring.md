## CloudDeploy monitoring · passed

Commit `932e8526c5c6fc73c48a15731c4a3ef11e3363e7`

Prometheus 3.8.1 · Grafana 12.3.0 · Alertmanager 0.30.0

12 clients sent 79,476 release reads in 90.008 s with 0 errors.

### Prometheus during load · 18 observations

| Metric | Peak | Valid samples |
| --- | ---: | ---: |
| Release reads/s | 1036.633 | 15 |
| Server p95, ms | 70.987 | 15 |
| API 5xx/s | 0.000 | 18 |
| API CPU, cores | 1.069 | 18 |
| API working set, MiB | 194.000 | 18 |
| Healthy API targets | 4.000 | 18 |
| Available replicas | 4.000 | 18 |
| Desired replicas | 4.000 | 18 |

Rates and server p95 use 45-second windows. CPU and memory sum the API pods. The histogram estimates server latency. Client latency is measured separately in the performance report.

### Grafana dashboard

Queried through Grafana at 2026-12-19T09:47:55.186680+00:00.

| Panel | Data series |
| --- | ---: |
| API requests / second | 1 |
| Server error rate | 1 |
| p95 request latency | 1 |
| Available replicas | 1 |
| CPU by pod | 2 |
| Memory by pod | 2 |

### Alert verification

Rule health at baseline

- `CloudDeployAtCapacity` — ok
- `CloudDeployCILoad` — ok
- `CloudDeployHighErrorRate` — ok
- `CloudDeployScrapeFailed` — ok
- `CloudDeploySlowRequests` — ok
- `CloudDeployUnavailable` — ok

The CI-only rule evaluates every five seconds and fires after the successful release read rate exceeds 10/s for ten seconds. Only the local test receiver gets notifications.

- **firing** at 2026-12-19T09:47:53.677372+00:00 · fingerprint `7edf04e0769f2a13`
- **resolved** at 2026-12-19T09:49:33.677022+00:00 · fingerprint `7edf04e0769f2a13`
