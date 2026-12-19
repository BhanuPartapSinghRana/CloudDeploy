# Interview preparation

Lead with a measured demonstration. Open the [validation report](../reports/README.md) and distinguish local evidence, simulated AWS plans and any later live deployment.

**What is the application?** A release journal. GitHub Actions runs the deployment and the app records the outcome. That separation avoids giving the web service a Kubernetes service account with deployment privileges.

**How do you promote a release?** A SHA identifies a tested build. The publisher pushes to immutable ECR once. A protected environment grants a separate deploy role for its namespace. A repeat dispatch reuses an existing tag. For stricter provenance add verified signatures and deploy by digest.

**Why separate startup, readiness and liveness?** Startup covers boot and initial schema work. Readiness checks the database before routing requests. Liveness checks the server loop. A downstream outage should not force every process into a restart loop.

**What happens when a new version fails?** A rolling update admits one surge pod with zero allowed unavailable replicas. Helm waits and rolls back on a failed upgrade. The deployment script independently checks the tag and a database read, then explicitly restores the last revision if that second check fails. A first install has no previous revision. Database changes require a separate compatibility strategy.

**How can you prove Kubernetes repaired the API automatically?** Use the [incident evidence](../reports/README.md#application-failure-drills). After process termination, the original pod kept its UID, the container ID changed and its restart counter rose by one. After pod deletion, the ReplicaSet created a new pod with a different UID. Each drill required two available replicas, an unchanged survivor and a successful database read. The verifier waited for Kubernetes to repair the workload without issuing a restart or scaling command.

**How do you prove database recovery?** Show the [PostgreSQL report](../reports/README.md#postgresql-recovery). In the first drill a new container starts in the same pod and PostgreSQL logs crash recovery. In the second, the StatefulSet reuses the name with a new UID. Both must keep the original volume and database identifier. A marker committed before each fault must survive an exact SQL and API comparison. A second write must succeed after recovery.

**How do you know the backup was usable?** Show the [restore evidence](../reports/README.md#backup-and-restore). CI restored the archive to a new database and checked both tables before simulating loss. It verified both tables were empty after a committed transaction, recovered their contents and checked the next release ID through a new API write. The digests catch changes that row counts alone miss.

**How do you prove point-in-time recovery used WAL?** Show the [PITR evidence](../reports/README.md#point-in-time-recovery). The physical backup excluded WAL and finished before either marker existed. The isolated server logged each successful archive read. Recovering the first marker required replay beyond the base backup. Excluding the second marker proved replay stopped before the later commit. Both table contents also matched the independent target snapshot.

**Why recover on another timeline?** The copy starts with the same database identity and history. At the target the verifier checks it while paused, then allows it to accept writes on a new timeline. The Service continues to use the source. A final comparison proves the copy's test write did not reach that journal. A production cutover would also need writer fencing, a traffic switch, independent durable archives and a rollback plan.

**What does the recovery time mean?** The interval from committed loss to verified data omits the earlier backup and rehearsal. Restoring API service also requires two available replicas, healthy probes and a successful release read. The full maintenance interval includes all those steps. A recovery time objective is a business target. A recovery point objective describes tolerable data loss. A small test with paused writers cannot establish either production target.

**Why can a notification arrive after recovery?** Prometheus examines the preceding minute for evidence of a restart or a lost pod. It evaluates the rule every five seconds and requires the condition to persist for five seconds. Alertmanager also groups notifications. Compare the first healthy sample with the firing and resolved webhook timestamps to explain the difference between repair time and alert delivery time.

**Why did the HPA scale?** It compares usage to requested CPU. Approximate desired replicas are the ceiling of current replicas times observed utilization divided by target utilization. Missing metrics, pod readiness, tolerance, stabilization and configured bounds affect the actual decision. Show the time series, including the original count. An HPA cannot create worker nodes.

**How can you explain different latency numbers?** Server timing, Compose loopback, port-forwarding through the Kubernetes API and a real load balancer have different transport overhead. Client percentiles use sorted request durations. Prometheus estimates quantiles from cumulative buckets. Never average per-pod percentiles.

**Where are the security boundaries?** GitHub OIDC roles have exact audience and repository subject restrictions. The publisher can push to one repository. Environment deployment credentials are scoped to namespace resources. Kubernetes Secrets require protected RBAC. The RDS administrator credential is managed by AWS and used briefly during bootstrap.

**What would you change for a production review?** Test restore and failover with real workload data. Separate accounts, rotate database logins, enforce authenticated private ingress and network policy, verify TLS identities, pin reviewed action commits and image digests, add persistent monitoring and a paging route. Set SLOs from service needs and measurements. Evaluate node autoscaling and per-environment pool budgets.

**What did you actually validate?** Cite the recorded commands, run conditions, counts and limitations. Explain any resource pressure during local tests and how you isolated it. Do not present rendered manifests as live AWS deployment evidence.
