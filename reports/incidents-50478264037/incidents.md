## CloudDeploy incident drills · passed

Run `50478264037` · commit `07628316a8b72c5aea8b5c472d0d9987732aac67`

Times start at the fault request. Recovery is the first observation of the expected container or pod identity, two available replicas and a successful Service check. The CI alert rules use a 60-second lookback. A notification can arrive after recovery.

After the scaling test returned to 2 replicas, the job capped the temporary HPA at 2 (previously 4). This isolates automatic repair from scaling decisions.

### API process termination

Requested SIGTERM for the API process. The kubelet must restart the container in the original pod.

Target `clouddeploy-6f78968464-265sr` · `CloudDeployCIProcessRestart`

Injection requested at 2026-12-19T11:01:04.334669+00:00. The minimum ready count was 1. 36 of 37 sampled readiness and database checks succeeded.

Pod UID stayed `d1505b53-ec0e-4d63-9329-68b868202e8f`. The restart count changed from 0 to 1. The container ID changed.

| Elapsed | Evidence |
| ---: | --- |
| 8.89 s | Two available replicas and a successful Service check |
| 13.93 s | Prometheus first observed pending |
| 18.99 s | Prometheus first observed firing |
| 19.71 s | Webhook received **firing** · `dcf0ef004b13e380` |
| 59.71 s | Webhook received **resolved** · `dcf0ef004b13e380` |
| 61.18 s | Alert cleared and resolution confirmed |

The final liveness and readiness responses matched the release SHA. The PostgreSQL release journal was unchanged.

### API pod loss

Requested normal deletion of one API pod. Its ReplicaSet must create a replacement.

Target `clouddeploy-6f78968464-c55k9` · `CloudDeployCIPodLoss`

Injection requested at 2026-12-19T11:02:06.254001+00:00. The minimum ready count was 1. 36 of 36 sampled readiness and database checks succeeded.

The ReplicaSet replaced the target with `clouddeploy-6f78968464-ms622` under a different UID.

| Elapsed | Evidence |
| ---: | --- |
| 7.11 s | Two available replicas and a successful Service check |
| 12.15 s | Prometheus first observed pending |
| 17.20 s | Prometheus first observed firing |
| 17.78 s | Webhook received **firing** · `534cd1a57c49e3fb` |
| 57.78 s | Webhook received **resolved** · `534cd1a57c49e3fb` |
| 59.22 s | Alert cleared and resolution confirmed |

The final liveness and readiness responses matched the release SHA. The PostgreSQL release journal was unchanged.

Samples cannot rule out brief interruptions between checks. The drills use a disposable kind cluster with internal notifications only.
