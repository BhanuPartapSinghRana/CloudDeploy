# CloudDeploy

A release dashboard and delivery pipeline for a FastAPI workload on Kubernetes. Build, test and package one application, roll it out through Helm, record each deployment in PostgreSQL and inspect the resulting traffic in Prometheus and Grafana.

[Run locally](docs/INSTALL.md) · [Architecture](docs/ARCHITECTURE.md) · [AWS deployment](docs/DEPLOYMENT.md) · [Demo](docs/DEMO.md) · [Measured results](reports/README.md)

![CloudDeploy dashboard during a local load test](docs/dashboard.png)

## Start with Docker

Requirements are Docker with Linux containers, Compose and Python 3.12. The application and database run in containers. No AWS account is needed.

```sh
git clone https://github.com/BhanuPartapSinghRana/CloudDeploy.git
cd CloudDeploy
python scripts/cloud.py up
```

Open [CloudDeploy](http://127.0.0.1:8080) and [API docs](http://127.0.0.1:8080/docs). The setup creates credentials in a private local `.env`, waits for readiness and writes the verified Compose outcome to the journal. Run `python scripts/load.py` to generate traffic. Use `python scripts/cloud.py down` to stop containers while keeping data.

## Local Kubernetes lab

With kind, kubectl and Helm 3 installed, run these commands in order. Let the autoscaler settle between load tests. On a small machine stop Compose first, and run the rollout demo before starting monitoring.

```sh
python scripts/kind_demo.py up
python scripts/kind_demo.py scale
python scripts/kind_demo.py rollout
python scripts/monitor.py install
python scripts/monitor.py check
python scripts/kind_demo.py serve
```

Use [port 8081](http://127.0.0.1:8081) for the Kubernetes UI. The demo forces a failed readiness probe after a successful rolling release, checks the rollback and writes JSON evidence to `reports/runs/`. The [demo guide](docs/DEMO.md) explains how to interpret the results and access Grafana.

## From commit to cluster

```mermaid
flowchart LR
  git[GitHub] --> ci[Lint + unit + PostgreSQL]
  ci --> validate[Helm + Terraform checks]
  validate --> build[Docker + smoke load]
  build --> kind[Temporary kind cluster]
  kind --> verify[Rolling update + health + forced rollback]
  verify --> observe[Prometheus + Grafana + Alertmanager]
  observe --> load[Service load + HPA + webhook checks]
  load --> faults[Process termination + pod loss]
  faults --> heal[Check automatic recovery + alert delivery]
  heal --> db[PostgreSQL crash + pod replacement]
  db --> integrity[Verify alerts and committed data]
  integrity --> backup[Back up and rehearse a full restore]
  backup --> restore[Simulate data loss and verify restored data]
  restore --> pitr[Replay archived WAL to a UTC target on a copy]
  pitr --> metrics[Performance, monitoring and recovery reports]
  pitr -->|main, opt-in| ecr[Immutable SHA in ECR]
  ecr -->|OIDC + environment gates| eks[Helm on EKS]
  eks --> check{Live checks}
  check -->|OK| log[(Release journal)]
  check -->|Failed| undo[Rollback and verify]
  eks --> prom[Prometheus] --> graf[Grafana]
```

Pull requests, main pushes and manual runs deploy the smoke-tested SHA to a temporary kind cluster on the image runner. The [kind test](docs/DEMO.md#github-actions) checks two ready replicas, version overlap, Service responses and automatic recovery from a bad readiness probe. Download `kind-verification` from the run for the observations and Helm history.

The same cluster then serves 12 concurrent clients for 90 seconds. CI checks CPU-driven scale-out, successful reads on new pods and scale-in after traffic stops. The **kind-performance** artifact includes a [performance report](reports/README.md#kind-load-and-autoscaling), JSON measurements and a CSV of HPA samples.

The **kind-monitoring** artifact records [live monitoring checks](reports/README.md#monitoring-during-load). Prometheus must discover additional API targets, all six Grafana panel queries must return data during traffic, and Alertmanager must deliver firing and resolved notifications for a CI-only load rule. The receiver runs inside kind. No external notification service is involved.

After scale-in, the [incident drills](docs/DEMO.md#incident-drills) terminate one API process and remove a different API pod, one at a time. Kubernetes restores each replica. The **kind-incidents** artifact records [recovery times and alert deliveries](reports/README.md#application-failure-drills), pod identities and Service checks.

The [PostgreSQL drills](docs/DEMO.md#postgresql-recovery) stop the server abruptly and then delete its pod after recovery. CI checks that the original volume survives, every committed release matches through SQL and FastAPI, and new writes succeed. The **kind-postgres-incidents** artifact contains [database recovery times, integrity checks and alert receipts](reports/README.md#postgresql-recovery).

The [logical backup drill](docs/DEMO.md#backup-and-restore) pauses API writes, creates a PostgreSQL archive and tests a full restore in an empty database. Only after a successful comparison does it clear both application tables, confirm the loss and recover them from the archive. The **kind-postgres-recovery** artifact provides [measured recovery times and integrity checks](reports/README.md#backup-and-restore). The archive stays in runner memory.

The [point-in-time recovery drill](docs/DEMO.md#point-in-time-recovery) takes a physical backup, records a UTC target between two API writes and replays archived write-ahead log (WAL) segments on an isolated copy. CI checks that the earlier write survived and the later write stayed on the source. The **kind-postgres-pitr** artifact records [the recovery boundary, data comparisons and timings](reports/README.md#point-in-time-recovery).

AWS releases require a successful kind test, the AWS opt-in and configured trust relationships. Development runs automatically when enabled. Staging and production use manual dispatch on main with GitHub environment protection. See [pipeline and Kubernetes diagrams](docs/ARCHITECTURE.md).

### Engineering decisions

- One non-root multi-stage image serves the UI and REST API. Probes distinguish startup, process health and database readiness.
- PostgreSQL pools are bounded per pod. Parameterized writes require a bearer token. The release journal cannot mutate Kubernetes.
- The Helm chart separates development, staging and production values. It supports existing Secrets, optional TLS Ingress, CPU-based scaling, disruption budgets and rolling updates.
- Terraform defines a two-AZ VPC, private EKS, EC2 managed workers, ECR, OIDC roles, CloudWatch control-plane logs and private RDS PostgreSQL. AWS provisioning is manual and billable.
- Monitoring combines app histograms and counters with kubelet, node and workload metrics. Alerts are available locally. External paging requires an approved receiver.

## Repository map

| Path | Purpose |
| --- | --- |
| [app](app) | FastAPI, PostgreSQL schema, responsive dashboard |
| [tests](tests) | API, validation and delivery-controller tests |
| [GitHub Actions](.github/workflows/clouddeploy.yml) | CI, tested image artifact, optional ECR publishing and EKS deployment |
| [kind action](.github/actions/kind/action.yml) | Temporary cluster, delivery checks, load, scaling, observability, incident drills and teardown |
| [helm/clouddeploy](helm/clouddeploy) | Chart and environment overlays |
| [infra](infra) | Terraform, provider lock and isolated plan tests |
| [monitoring](monitoring) | Stack configuration, dashboard, five service alerts and CI overrides |
| [ci](ci) | Load pod, CI-only Prometheus rules and internal webhook receiver |
| [scripts](scripts) | Cross-platform Python lifecycle, load and verification commands |
| [reports](reports) | Local and GitHub Actions results, run conditions and limits |

## Validate changes

Activate a virtual environment and install `requirements-dev.txt`. See [installation](docs/INSTALL.md) for platform instructions. Terraform validation downloads the locked provider and uses mocked AWS resources.

```sh
python scripts/cloud.py test
python scripts/check_chart.py
python scripts/infrastructure.py validate
node --check app/web/dashboard.js
actionlint
```

## Operating guides

- [Implementation plan](docs/PLAN.md) and [design contracts](docs/ARCHITECTURE.md)
- [Installation](docs/INSTALL.md), [demonstration](docs/DEMO.md) and [troubleshooting](docs/TROUBLESHOOTING.md)
- [AWS deployment and teardown](docs/DEPLOYMENT.md) and [monthly cost assumptions](docs/COSTS.md)
- [Validation evidence](reports/README.md) and [interview preparation](docs/INTERVIEW.md)

Keep local credentials, kubeconfigs and state out of Git. Use `python scripts/cleanup.py --confirm clouddeploy` only when ready to delete both local databases and the dedicated demo cluster. It does not contact AWS.
