## CloudDeploy PostgreSQL incidents · passed

Run `50480581391` · commit `15ad467051017a8b7d39fb92c0de8b30554b98fa`

The drills ran sequentially on one disposable kind database. Elapsed time starts at each fault request. Probes used one API pod. Recovery requires a ready PostgreSQL container, the expected Kubernetes identity change, a restarted postmaster, the original volume and matching SQL and API reads.

### Immediate PostgreSQL shutdown

Rule `CloudDeployCIPostgresRestart` · Target `clouddeploy-db-0`

Fault requested at 2026-12-19T11:27:06.517834+00:00.

| Probe | HTTP 200 | HTTP 503 | Other |
| --- | ---: | ---: | ---: |
| Liveness | 39 | 0 | 0 |
| Readiness | 38 | 1 | 0 |
| Release journal | 38 | 1 | 0 |

Pod UID `4873d9cf-13c5-4c33-a487-fc0c38e15e9a` → `4873d9cf-13c5-4c33-a487-fc0c38e15e9a`. Container restarts 0 → 1.

PostgreSQL logged automatic recovery on startup.

| Elapsed | Observation |
| ---: | --- |
| 3.95 s | Verified database recovery, storage and committed rows |
| 16.42 s | Prometheus first observed pending |
| 21.10 s | Prometheus first observed firing |
| 21.57 s | Internal webhook received **firing** · `511f3724bf267ee5` |
| 61.57 s | Internal webhook received **resolved** · `511f3724bf267ee5` |

| Journal | Rows | SHA-256 of canonical rows |
| --- | ---: | --- |
| Before fault | 4 | `efd295d4a39ea2ddd2d8b0a34925fff5f632d64f5dfadea2995bd0febdc411f9` |
| After recovery | 4 | `efd295d4a39ea2ddd2d8b0a34925fff5f632d64f5dfadea2995bd0febdc411f9` |
| After new write | 5 | `bdc36c854059e839078980336a38ca9c653ac19fde4329330885b44d03f9e699` |

The original PVC and database system identifier matched. The alert cleared, both API pods were healthy, and the Service returned the full journal including the new write.

### StatefulSet pod deletion

Rule `CloudDeployCIPostgresPodLoss` · Target `clouddeploy-db-0`

Fault requested at 2026-12-19T11:28:08.943675+00:00.

| Probe | HTTP 200 | HTTP 503 | Other |
| --- | ---: | ---: | ---: |
| Liveness | 39 | 0 | 0 |
| Readiness | 38 | 1 | 0 |
| Release journal | 38 | 1 | 0 |

Pod UID `4873d9cf-13c5-4c33-a487-fc0c38e15e9a` → `7176375d-43ea-4180-9a85-0705ad8b54b0`. Container restarts 1 → 0.

| Elapsed | Observation |
| ---: | --- |
| 2.06 s | Verified database recovery, storage and committed rows |
| 14.54 s | Prometheus first observed pending |
| 19.14 s | Internal webhook received **firing** · `3eef6c3143917940` |
| 19.23 s | Prometheus first observed firing |
| 59.15 s | Internal webhook received **resolved** · `3eef6c3143917940` |

| Journal | Rows | SHA-256 of canonical rows |
| --- | ---: | --- |
| Before fault | 6 | `9686aebe2d303a6943647b07bd7154b0b09ef8da62beb5d2890be03977f22420` |
| After recovery | 6 | `9686aebe2d303a6943647b07bd7154b0b09ef8da62beb5d2890be03977f22420` |
| After new write | 7 | `23e4031001c3bc7a3037f72f75bcc01b9005a2d437d854dfb98db151a427d810` |

The original PVC and database system identifier matched. The alert cleared, both API pods were healthy, and the Service returned the full journal including the new write.

A failed probe is a point observation. Sampling cannot measure exact downtime. The journal comparison covers every committed release field and excludes changing dashboard counters. Alerts use a 60-second lookback and only reach the in-cluster receiver.
