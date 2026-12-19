# CloudDeploy validation report

## Point-in-time recovery

[Run 50488123118](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50488123118) passed on 19 December 2026 for [3e483b8](https://github.com/BhanuPartapSinghRana/CloudDeploy/commit/3e483b85b7b4ecb11edad656efd6603b477ca6a0). **The recovered copy included release 42 and excluded release 43, which committed 15.147 ms after the target.** All 10 releases and 72 dashboard samples matched the target snapshot, along with the schema fingerprint.

[Recovery report](pitr-50488123118/pitr.md) · [Commit times, WAL evidence and data fingerprints](pitr-50488123118/pitr.json) · [10 phase timings](pitr-50488123118/timeline.csv) · [Verification guide](../docs/DEMO.md#point-in-time-recovery)

| Event | UTC | Outcome |
| --- | --- | --- |
| Release 42 committed | 12:52:26.307841 | Present on the source and recovered copy |
| Recovery target | 12:52:26.587850 | PostgreSQL paused at WAL position `0/4002110` |
| Release 43 committed | 12:52:26.602997 | Present only on the original timeline |

![PostgreSQL point-in-time recovery boundary, data checks and phase durations](pitr-50488123118/timeline.svg)

**Archive evidence.** PostgreSQL 16.16 produced a 31,285,552-byte physical backup with no bundled WAL. Creating and verifying it took 2.8033 s. The backup ended at WAL position `0/3000100`, before either marker existed. The recovery copy fetched two 16 MiB segments from the archive and advanced past that position. Its last replayed transaction had the exact commit time of release 42. The archiver reported zero failures.

**Independent histories.** PostgreSQL paused on timeline 1 for the comparison. The data and schema matched. The sequence value advanced from 42 to 74 during physical recovery. The verifier left that gap in place. After promotion to timeline 2 the copy accepted release 75 and preserved the ten recovered releases. The source retained its original eleven releases, including 43. Its journal digest stayed unchanged through the copy's write and shutdown.

**Timing and scope.** From the start of copying the verified base, target verification took **2.8950 s** and a verified write on the promoted copy took **3.9990 s**. These overlapping intervals include command transport and checks. The Service stayed on the source. Both instances used the same ephemeral kind pod and the archive shared the source volume. This drill measured neither application failover nor recovery from loss of that volume.

**Validation and cleanup.** All 97 unit tests, six integration tests and ten PITR phases passed. The [job log](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50488123118/job/155784911790) confirms the kind cluster was gone at 12:52:40 UTC. Both AWS jobs were skipped. The artifact contains only the Markdown, JSON and CSV reports.

## Backup and restore

[Run 50483491569](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50483491569) passed on 19 December 2026 for [d5c4efe](https://github.com/BhanuPartapSinghRana/CloudDeploy/commit/d5c4efe3c3b6709bebc389aedfb3727e573663c0). **All 8 releases and 74 dashboard samples were recovered** after both tables were emptied and the release sequence was reset. Both API replicas returned and an authenticated write received the next ID.

[Recovery report](backup-50483491569/recovery.md) · [Checkpoint fingerprints and write evidence](backup-50483491569/recovery.json) · [12 phase timings](backup-50483491569/timeline.csv) · [Demo and verification commands](../docs/DEMO.md#backup-and-restore)

| Measured interval | Elapsed |
| --- | ---: |
| Create a 4,979-byte PostgreSQL archive | 0.1999 s |
| Rehearse a full restore into an empty database and compare it | 1.1762 s |
| Restore data into the original schema, including target checks | 0.4947 s |
| Confirmed loss to verified database contents | 0.8221 s |
| Confirmed loss to verified API reads through the Kubernetes Service | 7.5220 s |
| API pause request to verified Service reads, including backup and rehearsal | 16.6982 s |

![PostgreSQL backup, committed data loss, restored rows and elapsed time by phase](backup-50483491569/timeline.svg)

**Integrity checks.** The seven releases from the preceding incident checks matched the initial journal. A marker with ID 40 became the eighth release before backup. A full restore to a clean database matched the source before the workflow committed the loss. A new connection then found zero rows in each table and a reset sequence. The in-place restore reproduced every row, the schema fingerprint and the original sequence state. After both health probes passed, the API accepted release 41. SQL and FastAPI agreed on all nine releases.

**Timing and scope.** The intervals overlap. Stopping writers and bringing the replicas back took most of the maintenance interval. The times include command transport and checks on one PostgreSQL 16.16 instance with paused writers. They cannot predict production downtime. The runner held the archive in memory and discarded it after the drill. This logical restore covered neither off-site storage nor volume loss. The [point-in-time test](#point-in-time-recovery) uses a separate physical backup.

**Validation and cleanup.** All 85 unit tests and five integration tests passed. The [job log](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50483491569/job/155770721017) confirms removal of the kind cluster at 12:02:42 UTC. AWS publishing and deployment were skipped.

## PostgreSQL recovery

[Run 50480581391](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50480581391) passed on 19 December 2026 for [15ad467](https://github.com/BhanuPartapSinghRana/CloudDeploy/commit/15ad467051017a8b7d39fb92c0de8b30554b98fa). **Both faults recovered automatically and every committed release survived.** The API process remained live while database-backed requests briefly returned HTTP 503.

[Incident report](postgres-50480581391/incidents.md) · [Journal digests, identities and alert receipts](postgres-50480581391/incidents.json) · [78 probe samples](postgres-50480581391/timeline.csv) · [Demo guide](../docs/DEMO.md#postgresql-recovery)

| PostgreSQL fault | Recovery verified | Prometheus first seen firing | Firing received | Resolution received | Rows preserved |
| --- | ---: | ---: | ---: | ---: | ---: |
| Immediate shutdown | 3.95 s | 21.10 s | 21.57 s | 61.57 s | 4/4 |
| StatefulSet pod deletion | 2.06 s | 19.23 s | 19.14 s | 59.15 s | 6/6 |

![PostgreSQL recovery, HTTP probe results and alert delivery times on temporary kind](postgres-50480581391/timeline.svg)

**Impact.** Each drill sampled one API pod 39 times. All liveness checks returned HTTP 200. The first readiness check and journal read in each drill returned HTTP 503. Both endpoints passed on the next sample at 3.73 s after shutdown and 1.86 s after pod deletion. The remaining probes succeeded. These times include request processing and cannot establish exact downtime.

**Automatic recovery.** The kubelet restarted PostgreSQL once in the same pod after the immediate shutdown. PostgreSQL logged automatic recovery. The StatefulSet later replaced the deleted pod under its original name with a different UID. Both faults advanced the server start time while preserving the StatefulSet, claim UID, volume name and database system identifier. The verifier issued no repair command.

**Data integrity.** The three original releases matched the earlier rollout evidence. The job committed one marker before and one after each fault. All fields matched through SQL and FastAPI, and both before-and-after digest pairs were identical. The first new write after the crash received ID 37 after ID 4. PostgreSQL [sequences can skip values after a crash](https://www.postgresql.org/docs/16/functions-sequence.html). The verifier compared the actual records and confirmed exactly seven final rows, including markers 4, 37, 38 and 39.

**Alert delivery.** Prometheus evaluated two CI rules using a 60-second lookback. The in-cluster receiver recorded a firing and resolved notification with matching fingerprints and start times for each incident. Webhook timestamps and Prometheus polling are independent. The second firing notification arrived 0.09 s before the verifier first sampled the firing state. Both rules returned to inactive. No external notification was sent.

**Scope and cleanup.** This was one PostgreSQL 16 instance on intact storage. The job did not exercise backup restoration, lost volumes or multi-node failover. All 73 unit and four integration tests passed. The [job log](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50480581391/job/155761824886) confirms cluster deletion at 11:29:10 UTC. Both AWS jobs were skipped.

## Application failure drills

[Run 50478264037](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50478264037) passed on 19 December 2026 for [0762831](https://github.com/BhanuPartapSinghRana/CloudDeploy/commit/07628316a8b72c5aea8b5c472d0d9987732aac67). **Kubernetes repaired both faults automatically.** Prometheus detected each incident and Alertmanager delivered a firing and a resolved notification to the in-cluster webhook. The process restart caused one observed connection refusal.

[Incident report](incidents-50478264037/incidents.md) · [Pod identities, queries and receipts](incidents-50478264037/incidents.json) · [All 73 samples](incidents-50478264037/timeline.csv) · [HPA before the drills](incidents-50478264037/autoscaling.csv)

| Fault | Two available again | Prometheus first seen firing | Firing received | Resolution received | Service checks passed |
| --- | ---: | ---: | ---: | ---: | ---: |
| API process stopped with SIGTERM | 8.89 s | 18.99 s | 19.71 s | 59.71 s | 36/37 |
| A different API pod deleted | 7.11 s | 17.20 s | 17.78 s | 57.78 s | 36/36 |

![Automatic recovery and internal alert delivery for process termination and pod loss](incidents-50478264037/timeline.svg)

**Impact.** The first Service probe hit a connection refusal 0.33 s after SIGTERM. The next sample passed at 2.06 s with one replica ready. The remaining samples succeeded. These observations cannot establish the exact duration of the interruption or exclude failures between samples.

**Recovery.** Times start when each fault was requested. The kubelet restarted the original container once, retaining the pod UID and assigning a new container ID. The ReplicaSet replaced the deleted pod with a new name and UID. Each recovery time marks the first sample with the expected identity change, the other replica unchanged, both replicas available and a successful readiness check and database read. Final probes returned the expected commit and the latest three PostgreSQL release records matched the baseline.

**Alert timing.** The CI rules use a 60-second lookback. Both alerts fired after the workload had recovered. Each firing and resolved pair shared its own fingerprint and start time. The verifier also observed both Prometheus rules return to inactive and both alerts clear in Alertmanager. No external notifications were sent.

**Scope.** The run passed 65 unit tests and three PostgreSQL integration tests. Before injection, the autoscaler went from two to four available replicas under load and back to two. Only then did the job cap the temporary HPA at two to isolate automatic repair. The [job log](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50478264037/job/155754781465) records the failed probe and confirms deletion of the single-node kind cluster at 11:03:12 UTC. Both AWS jobs were skipped.

### What earlier attempts revealed

- [Run 50474516158](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50474516158) stopped before fault injection. The Service probe passed an unsupported keyword to the command helper. Its partial summary incorrectly described a planned signal as sent. The corrected verifier tests the real helper and distinguishes a stopped baseline from a requested fault.
- [Run 50475764304](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50475764304) observed a restart after 9.20 s and Prometheus firing after 12.62 s. A CPU-driven scale-out brought the deployment to four available replicas at 30.13 s. The [job events](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50475764304/job/155746917969) show that scale-in then removed the restarted pod. The verifier could no longer confirm its identity and stopped before the second drill. The [partial report](incidents-50475764304/incidents.md), [JSON](incidents-50475764304/incidents.json) and [sample timeline](incidents-50475764304/timeline.csv) record the incomplete test. This led to the temporary HPA cap after the load test.
- [Run 50477140562](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50477140562) stopped before injection because scale-in was still being reconciled. The Deployment had two available replicas while the HPA reported three current and two desired. The conditional patch failed safely. The verifier now waits up to 60 seconds for the HPA counts to agree before attempting the patch.

## Monitoring during load

[Run 50471914068](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50471914068) passed on 19 December 2026 for [932e852](https://github.com/BhanuPartapSinghRana/CloudDeploy/commit/932e8526c5c6fc73c48a15731c4a3ef11e3363e7). Twelve concurrent clients made **79,476 successful reads with zero errors** over 90.008 seconds. Prometheus 3.8.1 discovered the additional replicas, Grafana 12.3.0 returned data for all six panels, and Alertmanager 0.30.0 delivered both notifications to the in-cluster receiver.

[Monitoring summary](monitoring-50471914068/monitoring.md) · [PromQL and webhook evidence](monitoring-50471914068/monitoring.json) · [Monitoring samples](monitoring-50471914068/signals.csv) · [Client report](monitoring-50471914068/performance.md) · [Load data](monitoring-50471914068/performance.json) · [HPA samples](monitoring-50471914068/autoscaling.csv)

![Prometheus release read rate, server p95 latency and webhook receipt times](monitoring-50471914068/timeline.svg)

| Elapsed from client start | Observation |
| --- | --- |
| 23.72 s | First sampled pending state for `CloudDeployCILoad`. |
| 32.54 s | The local webhook received a firing notification. Prometheus and Alertmanager both reported the alert active in the next sample. |
| 34.05 s | The verifier finished querying all six provisioned Grafana panels through the Prometheus data source. |
| 54.10 s | Prometheus reported four healthy API targets and four available replicas. The two added pods served 25,006 reads during the run. |
| 90.01 s | Load ended. The client averaged 882.99 requests/s with p95 of 45.74 ms. |
| 132.54 s | A resolved notification arrived with matching fingerprint `7edf04e0769f2a13` and incident start. The next sample showed both systems clear. |
| 154.13 s | The deployment was back to two ready and available replicas. |

During load, Prometheus recorded 18 observations. API CPU peaked at 1.069 cores across pods and working memory reached 194 MiB. All five service rules and the separate CI rule evaluated successfully. Only the traffic-driven CI rule fired. The first three observations had insufficient history for rate and histogram calculations. The remaining 15 showed a peak 45-second rate of 1,036.63 reads/s and peak estimated server p95 of 70.99 ms. The client measures complete requests over the entire run.

The [first monitoring attempt](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50470963020) failed because its latency query filtered on a method label absent from the histogram. The corrected query filters by namespace and route. An integration test now matches the selectors against the real API exposition. The rerun passed 49 unit tests and three PostgreSQL integration tests. The [job log](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50471914068/job/155735006362) confirms cluster deletion at 09:50:06 UTC. Both AWS jobs were skipped. This is a single-node CI measurement with an internal receiver. External paging and EKS were outside the test.

## Kind load and autoscaling

[GitHub Actions run 50469520009](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50469520009) passed on 19 December 2026 for [ea64a55](https://github.com/BhanuPartapSinghRana/CloudDeploy/commit/ea64a553fd4daf83cfb8e8957b35c76ff9c98cf2). A separate load pod sent 12 concurrent streams of PostgreSQL-backed `GET /api/releases` requests through the Kubernetes Service. The HPA increased ready capacity from **two to four pods** and returned it to two after the load stopped.

[Generated report](kind-50469520009/performance.md) · [Raw performance data](kind-50469520009/performance.json) · [HPA samples](kind-50469520009/autoscaling.csv)

| Duration | HTTP 200 | Errors | Requests/s | Mean | p50 | p95 | p99 | Max |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 90.018 s | 63,115 | 0 | 701.14 | 17.10 ms | 13.03 ms | 49.71 ms | 73.96 ms | 168.26 ms |

![Ready and desired pods alongside HPA CPU utilization during the load test and recovery](kind-50469520009/scaling.svg)

| Observed time | Evidence |
| --- | --- |
| Before load | Enabling the HPA briefly left one ready replica. The client waited through six samples without CPU metrics and two consecutive samples at 5% CPU with two available pods. |
| +24.87 s | HPA desired four replicas at 318% CPU utilization. A Kubernetes rescale event identified CPU above target. |
| +29.22 s and +33.58 s | Four replicas were first observed ready, then available. The two new pods handled 11,570 and 12,199 successful reads, together 37.66% of all requests. |
| +145.49 s | Two ready replicas were observed again, about 55.47 seconds after load ended. The next sample confirmed two available at 5% CPU. Database readiness returned the tested SHA. |

Times are relative to the client start and reflect polling. CPU peaked at 888% of the 40 millicore request per API pod, approximately 355 millicores on average. The target was 50%. The CI chart uses a 30-second scale-down stabilization window. The CSV includes the initial metrics warm-up.

The nine ten-second windows sum to the client count. Changes in the four application counters independently total 63,115 successful reads. Each client renewed its connection after ten requests. Latency includes reading the response body and uses nearest-rank percentiles. PostgreSQL, the API, the client and Kubernetes shared one hosted runner. These measurements describe this workload and cannot establish EKS capacity.

All 35 unit tests and two PostgreSQL integration tests passed. The [image job](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50469520009/job/155727497629) took 7 minutes 6 seconds including the rolling update, automatic rollback, load test and cleanup. The log confirmed no remaining kind clusters at 09:22:35 UTC. Both AWS jobs were skipped.

The [first attempt](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50468912753) stopped before load when a new HPA returned null metrics. Cleanup succeeded. The corrected verifier waits for live data and has a regression test covering that state.

## Local test conditions

The local tests ran on 19 December 2026 on Windows with Docker Desktop Linux containers, Python 3.12, PostgreSQL 16 Alpine and a single kind 0.31 node running Kubernetes 1.35.0. The host had 8 GB RAM and Docker reported approximately 3.68 GiB. These results describe this machine and these workloads. They do not establish capacity or SLOs for EKS.

## Concurrent reads of GET /api/releases

| Measurement | [Compose](compose.json) | [kind](kind-load.json) |
| --- | ---: | ---: |
| Concurrent clients | 10 | 12 |
| Elapsed seconds | 30.031 | 100.297 |
| Completed requests | 6,124 | 3,062 |
| HTTP 200 | 6,124 | 3,062 |
| Other responses or exceptions | 0 | 0 |
| Requests per second | 203.92 | 30.53 |
| Mean client latency | 48.99 ms | 392.74 ms |
| p50 | 41.15 ms | 342.00 ms |
| p95 | 96.76 ms | 665.00 ms |
| p99 | 128.90 ms | 1,795.45 ms |
| Maximum | 234.75 ms | 3,833.69 ms |

Each thread makes sequential reads over a reusable HTTP connection without think time. Client timing includes receiving the body. Percentiles are nearest-rank observations. The Compose run used the loopback published port. The kind run used a temporary kubectl tunnel to one pod while monitoring images were being pulled. Different concurrency, database contents, contention and transport paths prevent a direct platform comparison. Both reports were generated by the load script. The dashboard averages server-side timing separately.

The [final Compose check](compose-final.json) used eight clients for 20 seconds on port 8088 after the kind node was stopped. All 5,214 reads succeeded. Client p95 was 58.44 ms. The README screenshot includes the separate release write, which accounts for the additional request.

## HPA and releases

- [HPA samples](autoscaling.json) show three ready replicas at the start, four requested at 07:54:48 UTC and four ready by 07:55:17 UTC. CPU utilization peaked at 363% **of the 40 millicore request**. The HPA target was 50%, with one to four replicas. The run began while a previous restart was settling.
- [Helm history](history.json) includes the unplanned revision 2 timeout during concurrent provider checks and the first monitoring install. The control plane lost lease renewals and some readiness probes failed under severe local memory pressure. After the monitoring workloads were paused, revision 3 restored revision 1. The recovered API returned the local version.
- [Rolling samples](rolling.json) cover the successful revision 4 update. The old image and the demo image overlapped. All 23 observations had at least two ready pods. The new image was a labeled release build. There was no continuous availability measurement during this upgrade.
- Revision 5 intentionally used a nonexistent readiness path. Helm timed out with atomic mode enabled. Revision 6 automatically restored revision 4. The [recovery response and release journal](recovery.json) confirm readiness and the expected version. The controller recorded 57.906 seconds from the start of the failed upgrade through recovery verification. History was captured immediately after recovery, before subsequent monitoring configuration.

## Component checks

| Check | Observed result |
| --- | --- |
| Docker | Multi-stage build and pip check passed. API ran as UID and GID 10001 with read-only root. |
| Python | 16 passing tests, including real PostgreSQL integration, invalid tokens, pagination, failed readiness and controller recovery paths. Starlette emitted one warning about future removal of its httpx test client integration. |
| Frontend | Headless Chrome checks passed at 1440 × 980 and 390 × 844. The checks covered live health, the time selector, theme, navigation, dialog and page overflow. |
| Kubernetes | Helm 3.19.3 lint and render passed for three overlays. Kubernetes accepted server-side dry runs for all three with test Ingress values and ServiceMonitor disabled before CRD installation. The development overlay then ran on kind. |
| Monitoring | [Live queries](monitoring.json) confirmed the app target, available replicas, node CPU, API memory, request counter and five healthy rule evaluations. Grafana 12.3.0 reported a healthy database. A separate authenticated read returned all six dashboard panels with the registered Prometheus UID. Alertmanager was ready. |
| Infrastructure | Terraform 1.14.8 with AWS provider 6.75.0 passed formatting, validation and three mocked plan tests for the default topology, HA and unrestricted endpoint rejection. |
| Workflow | actionlint 1.7.9 passed with the repository's custom runner label. The first GitHub Actions run also passed. |

## GitHub Actions verification

### Temporary Kubernetes cluster

[Run 50467860172](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50467860172) passed on 19 December 2026 for [f712df6](https://github.com/BhanuPartapSinghRana/CloudDeploy/commit/f712df6e4e7061247816680fcd306c5a95e0fbfa). The validation job took 60 seconds. All 21 unit tests and two PostgreSQL integration tests passed. The image job took 189 seconds including Compose, kind creation, two upgrades, verification and deletion. The [Compose smoke test](github-actions-50467860172.json) returned HTTP 200 for 8,988 of 8,988 requests across three clients in 8.002 seconds.

The [kind verification artifact](kind-50467860172.json) captures a two-replica development release, a rolling update to the tested commit and a deliberately broken readiness probe. The baseline used the same application source with a different image label and tag. The rejected release reused the tested image under a new tag.

| Phase | Service readiness checks | Ready pods per sample | Observations |
| --- | ---: | ---: | --- |
| Rolling update | 13 passed | 2–3 | Eight samples contained both versions ready. Nine responses identified the baseline and four identified the new SHA. |
| Failed upgrade and rollback | 51 passed | 2 | All 51 responses identified the good SHA. The rejected pod appeared unready in 46 samples. |

The rejected pod's readiness probe returned HTTP 404. Revision 3 timed out and Helm automatically restored revision 2 as revision 4. Both replicas were available, `/healthz` returned `ok`, `/readyz` returned `ready` with the tested SHA, and PostgreSQL recorded the rejected tag as `rolled_back` after 52,897 ms. These samples cannot exclude interruptions between requests.

The [image job log](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50467860172/job/155722258653) confirmed deletion of the control-plane node and no remaining kind clusters at 09:00:53 UTC. `AWS_ENABLED` stayed `false`. GitHub skipped the AWS image upload, publisher and EKS deployment.

### Initial Compose pipeline

On 19 December 2026, [run 50466655671](https://github.com/BhanuPartapSinghRana/CloudDeploy/actions/runs/50466655671) ran on the push of [d179183](https://github.com/BhanuPartapSinghRana/CloudDeploy/commit/d1791838aa9defaa802120a3262b7a0821c30366) to main. Both CI jobs succeeded on GitHub-hosted Linux runners. The repository variable `AWS_ENABLED` was explicitly set to `false`.

| Job | Result | Evidence |
| --- | --- | --- |
| validate | Passed in 50 s | JUnit reported 14 unit tests and 2 PostgreSQL tests with no failures, errors or skips. Lint, Helm and mocked Terraform checks passed. |
| image | Passed in 63 s | Docker Compose started the production image as UID 10001. The readiness response matched the full commit SHA. Cleanup passed. |
| publish and deploy | Skipped | No tested-image upload, OIDC exchange, ECR publish or EKS deployment. |

The [remote smoke report](github-actions-50466655671.json) covers three concurrent clients for 8.004 seconds. All 7,610 reads returned HTTP 200. Client p95 was 4.33 ms. This short check exercises the runner's loopback connection to Compose. It cannot establish production capacity.

GitHub reported a Node.js 20 deprecation warning for `actions/upload-artifact@v4`, `azure/setup-helm@v4` and `hashicorp/setup-terraform@v3`. The runner used Node.js 24 successfully.

## Scope

The first full monitoring install timed out. The smaller local settings disable the bundled default rule collection and default Grafana dashboards. The second installation succeeded. During monitoring setup the demo workload was temporarily limited to one replica. The final Helm upgrade restored the one-to-four HPA bounds. Run heavyweight checks sequentially on a memory-constrained host.

AWS resources were never provisioned. Terraform used provider schema validation and mocked plans. A real OIDC trust exchange, ECR push, private AWS runner, RDS bootstrap, live EKS rollout, external ingress and notification delivery remain untested. The [demo guide](../docs/DEMO.md) gives commands to generate a fresh set of reports under the ignored runs directory.
