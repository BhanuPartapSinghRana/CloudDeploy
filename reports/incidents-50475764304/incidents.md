## CloudDeploy incident drills · failed or incomplete

Run `50475764304` · commit `75d41963c1cfe049ee1526005eb0a591cad67cbe`

Times start at the fault request. Recovery is the first observation of the expected container or pod identity, two available replicas and a successful Service check. The CI alert rules use a 60-second lookback. A notification can arrive after recovery.

### API process termination

Requested SIGTERM for the API process. The kubelet must restart the container in the original pod.

Target `clouddeploy-7845d45cf-2mbrj` · `CloudDeployCIProcessRestart`

Injection requested at 2026-12-19T10:33:27.373633+00:00. The minimum ready count was 1. 73 of 73 sampled readiness and database checks succeeded.

Pod UID stayed `48874a48-69b5-4216-abef-11fb4564d148`. The restart count changed from 0 to 1. The container ID changed.

| Elapsed | Evidence |
| ---: | --- |
| 7.49 s | Prometheus first observed pending |
| 9.20 s | Two available replicas and a successful Service check |
| 12.62 s | Prometheus first observed firing |

Samples cannot rule out brief interruptions between checks. The drills use a disposable kind cluster with internal notifications only.
