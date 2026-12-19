# Install and run locally

Use the repository root. Python commands work on Linux and Windows PowerShell. The integrated path uses Docker with Linux containers, Compose v2 or newer, Python 3.12 and Git. The cluster demo also needs kind 0.31, kubectl 1.35 or 1.36 and Helm 3.19. Terraform 1.14 is needed only for infrastructure validation. Node is used for the JavaScript syntax check. Allow extra memory for Grafana and Prometheus, preferably 6 GiB or more for Docker. The builds and first launch require internet access.

## Compose

```sh
python -m venv .venv
# Linux
source .venv/bin/activate
# PowerShell instead
# .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python scripts/cloud.py up
python scripts/cloud.py test
```

On this Windows workspace you can use the already validated tools with the following session-local setting.

```powershell
$env:Path = "$PWD\.venv\Scripts;$PWD\.tools;" + $env:Path
```

Open [the dashboard](http://127.0.0.1:8080), [OpenAPI UI](http://127.0.0.1:8080/docs) or [readiness](http://127.0.0.1:8080/readyz). The first run generates random hex credentials in the ignored `.env`. Use the value of `RELEASE_TOKEN` in the Record release dialog. Do not paste the token into a shell command, URL, issue or screenshot. Use the actual service, version and outcome of an observed run. The UI never saves the token.

Set `APP_PORT` or `PG_PORT` in `.env` to change the defaults of 8080 and 55432. Keep the generated password while retaining the PostgreSQL volume. The host ports are loopback only. To edit live, start the database, set the URL and run the development server. This Linux example assumes a generated local file and the activated virtual environment.

```sh
python scripts/cloud.py init
docker compose up -d --wait db
set -a
. ./.env
set +a
export DATABASE_URL="postgresql://clouddeploy:$POSTGRES_PASSWORD@127.0.0.1:${PG_PORT:-55432}/clouddeploy"
uvicorn app.main:app --reload --port 8082
```

### Optional browser acceptance test

Install Playwright into a separate environment or alongside the development dependencies, install Chromium and run against Compose. Use `--channel chrome` for an installed Google Chrome. The script checks navigation, real health, time range, modal, theme, JavaScript errors and viewport overflow. Screenshots go under ignored `reports/runs/`.

```sh
python -m pip install playwright
python -m playwright install chromium
python scripts/browser_test.py
```

## Kubernetes without AWS

```sh
python scripts/check_chart.py
python scripts/kind_demo.py up
python scripts/kind_demo.py serve
```

Open [the kind deployment](http://127.0.0.1:8081). Keep the forward running in a dedicated terminal. The command creates an isolated `clouddeploy` kind cluster and uses only `.local/kubeconfig`. The local Metrics Server fixture relaxes kubelet certificate verification exclusively inside kind. The StatefulSet pulls PostgreSQL from Docker Hub. Kubernetes may need a few minutes for first pulls and volume provisioning.

For interactive inspection in another terminal, use `export KUBECONFIG="$PWD/.local/kubeconfig"` on Linux or `$env:KUBECONFIG="$PWD\.local\kubeconfig"` in PowerShell. The Python kind and monitoring entry points select this path automatically.

```sh
kubectl -n clouddeploy-development get deploy,svc,pod,hpa,pvc
kubectl -n clouddeploy-development top pods
helm history clouddeploy -n clouddeploy-development
```

## Stop and clean up

Stop port-forwards with Ctrl+C. `python scripts/cloud.py down` retains Compose data. `python scripts/kind_demo.py stop` stops the single kind node to free memory. Use `python scripts/kind_demo.py resume` before reconnecting to a stopped node. Allow monitoring a few minutes to restart. The kind cluster is disposable and some runtime data can be lost across restarts.

`python scripts/cloud.py purge` removes the project containers, network and volume. `python scripts/kind_demo.py delete` destroys the dedicated cluster, monitoring stack and kind database. These deletion commands are destructive. The two databases are independent. See the cleanup section in the deployment guide for AWS. The [full local cleanup command](DEMO.md#cleanup) also removes generated credentials and demo image tags. The virtual environment, downloaded tools and test evidence are retained.
