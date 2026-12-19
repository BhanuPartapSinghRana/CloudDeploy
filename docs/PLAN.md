# CloudDeploy implementation plan

| Phase | Scope | Exit check |
| --- | --- | --- |
| 1 • Foundation | Initialize main, isolate dependencies and local state, define release/telemetry contracts | Clean secret exclusions, tool inventory |
| 2 • Workload | Single-origin dashboard, authenticated release writes, database and probes, low-cardinality Prometheus metrics | Unit tests, real PostgreSQL round trips, desktop and mobile checks |
| 3 • Packaging | Pinned runtime, unprivileged final stage, Compose volume and health dependencies | Build, inspect UID, check health and exercise concurrent traffic |
| 4 • Kubernetes | Helm overlays, rolling strategy, PDB, HPA, Services, optional Ingress and local persistent Postgres | Lint and render all environments, run kind, observe scale-out and revision recovery |
| 5 • Delivery | Terraform networking, EKS, EC2, ECR, IAM and logging, GitHub Actions tests and gated OIDC delivery | Format, provider validation, workflow checks, inspect plan only with authorized AWS access |
| 6 • Operations | Prometheus stack, recording and alert rules, dashboards, evidence, diagrams and runbooks | Verify rendered monitoring resources and real queries where available, document limits and cleanup |

The release journal records observed deployment outcomes. It cannot control Kubernetes. Cluster mutations belong to the deployment script and its scoped credentials. Local execution uses an isolated kind context. Cloud execution requires deliberate configuration and approval. A rendered manifest, a real rollout and a production observation are separate levels of evidence.
