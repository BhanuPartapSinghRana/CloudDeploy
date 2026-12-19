## CloudDeploy kind performance · passed

Commit `932e8526c5c6fc73c48a15731c4a3ef11e3363e7`

12 concurrent clients read `GET /api/releases` through the development Service for 90.008 s.

| Requests | Errors | Requests/s | Mean ms | p50 ms | p95 ms | p99 ms | Max ms |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 79,476 | 0 | 882.99 | 13.58 | 9.75 | 45.74 | 67.76 | 141.97 |

### Load by request start time

| Seconds | Requests | Errors | p95 ms |
| ---: | ---: | ---: | ---: |
| 0–10 | 7,163 | 0 | 59.01 |
| 10–20 | 6,936 | 0 | 63.53 |
| 20–30 | 7,183 | 0 | 61.94 |
| 30–40 | 6,531 | 0 | 56.92 |
| 40–50 | 10,144 | 0 | 29.08 |
| 50–60 | 10,337 | 0 | 28.02 |
| 60–70 | 10,303 | 0 | 28.41 |
| 70–80 | 10,475 | 0 | 28.45 |
| 80–90 | 10,404 | 0 | 28.44 |

### HPA observations

CPU target 50% of a 40m request per pod. Range 2–4 replicas. Scale-down stabilization 30 s.

| Phase | Samples | Peak CPU % | Peak desired | Ready range | Final ready |
| --- | ---: | ---: | ---: | ---: | ---: |
| baseline | 2 | 5 | 2 | 2–2 | 2 |
| load | 21 | 937 | 4 | 2–4 | 4 |
| cooldown | 14 | 746 | 4 | 2–4 | 2 |

### Successful reads per API pod

| Pod | Present at baseline | HTTP 200 |
| --- | --- | ---: |
| `clouddeploy-799c99ccc9-662mn` | No | 12,535 |
| `clouddeploy-799c99ccc9-9dr52` | No | 12,471 |
| `clouddeploy-799c99ccc9-9gfv4` | Yes | 26,861 |
| `clouddeploy-799c99ccc9-b4z8c` | Yes | 27,609 |

Client times include the response body. Connections renew every ten requests. These results cover one disposable kind node on a shared runner.
