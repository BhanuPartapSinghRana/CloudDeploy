## CloudDeploy kind performance · passed

Commit `ea64a553fd4daf83cfb8e8957b35c76ff9c98cf2`

12 concurrent clients read `GET /api/releases` through the development Service for 90.018 s.

| Requests | Errors | Requests/s | Mean ms | p50 ms | p95 ms | p99 ms | Max ms |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 63,115 | 0 | 701.14 | 17.1 | 13.03 | 49.71 | 73.96 | 168.26 |

### Load by request start time

| Seconds | Requests | Errors | p95 ms |
| ---: | ---: | ---: | ---: |
| 0–10 | 5,358 | 0 | 71.52 |
| 10–20 | 5,302 | 0 | 71.54 |
| 20–30 | 5,029 | 0 | 63.76 |
| 30–40 | 7,828 | 0 | 36.79 |
| 40–50 | 8,013 | 0 | 35.9 |
| 50–60 | 7,858 | 0 | 36.78 |
| 60–70 | 7,961 | 0 | 37.78 |
| 70–80 | 7,802 | 0 | 41.12 |
| 80–90 | 7,964 | 0 | 34.0 |

### HPA observations

CPU target 50% of a 40m request per pod. Range 2–4 replicas. Scale-down stabilization 30 s.

| Phase | Samples | Peak CPU % | Peak desired | Ready range | Final ready |
| --- | ---: | ---: | ---: | ---: | ---: |
| baseline | 8 | 5 | 2 | 1–2 | 2 |
| load | 21 | 888 | 4 | 2–4 | 4 |
| cooldown | 12 | 751 | 4 | 2–4 | 2 |

### Successful reads per API pod

| Pod | Present at baseline | HTTP 200 |
| --- | --- | ---: |
| `clouddeploy-7fdf8d6d57-9c299` | Yes | 19,827 |
| `clouddeploy-7fdf8d6d57-gk9fj` | Yes | 19,519 |
| `clouddeploy-7fdf8d6d57-jxxvh` | No | 11,570 |
| `clouddeploy-7fdf8d6d57-wr6hx` | No | 12,199 |

Client times include the response body. Connections renew every ten requests. These results cover one disposable kind node on a shared runner.
