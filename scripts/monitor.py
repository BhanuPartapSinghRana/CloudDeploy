"""Install observability on the demo cluster or an explicitly named EKS context."""

import argparse
import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

from cloud import ROOT
from deploy import forward, get, read, run

NS = "monitoring"
VERSION = "80.6.0"
REPO = "https://prometheus-community.github.io/helm-charts"
K = ["kubectl", "-n", NS]


def apply(doc):
    run(*K, "apply", "--server-side", "-f", "-", input=json.dumps(doc))


def install(local, *, ci=False):
    if ci and (not local or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted"):
        raise RuntimeError("CI monitoring requires hosted kind")
    run(
        "kubectl",
        "apply",
        "-f",
        "-",
        input=json.dumps({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NS}}),
    )
    if not read(*K, "get", "secret", "grafana-login", "--ignore-not-found", "-o", "name"):
        apply(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {"name": "grafana-login"},
                "stringData": {"admin-user": "admin", "admin-password": secrets.token_urlsafe(36)},
            }
        )
    chart = Path(f".tools/kube-prometheus-stack-{VERSION}.tgz")
    source = (
        [str(chart)]
        if chart.exists()
        else ["kube-prometheus-stack", "--repo", REPO, "--version", VERSION]
    )
    extra = ["-f", "monitoring/kind.yaml"] if local else []
    if ci:
        extra += ["-f", "monitoring/ci.yaml"]
    run(
        "helm",
        "upgrade",
        "--install",
        "observability",
        *source,
        "-n",
        NS,
        "-f",
        "monitoring/values.yaml",
        *extra,
        "--wait",
        "--timeout",
        "4m" if ci else "15m",
    )
    run(*K, "apply", "-f", "monitoring/alerts.yaml")
    if ci:
        run(*K, "create", "configmap", "ci-alert-receiver", "--from-file=scripts/alert_receiver.py")
        run(*K, "apply", "-f", "ci/alert-receiver.yaml")
        run(*K, "apply", "-f", "ci/load-alert.yaml")
        run(*K, "apply", "-f", "ci/postgres-alerts.yaml")
        run(*K, "wait", "--for=condition=Ready", "pod/ci-alert-receiver", "--timeout=45s")
    apply(
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": "clouddeploy-dashboard", "labels": {"grafana_dashboard": "1"}},
            "data": {"clouddeploy.json": Path("monitoring/dashboard.json").read_text()},
        }
    )
    if local:
        # Include the ServiceMonitor on the next deployment and discover an existing release.
        if read(
            "kubectl",
            "-n",
            "clouddeploy-development",
            "get",
            "svc",
            "clouddeploy",
            "--ignore-not-found",
            "-o",
            "name",
        ):
            run(
                "helm",
                "upgrade",
                "clouddeploy",
                "helm/clouddeploy",
                "-n",
                "clouddeploy-development",
                "--reuse-values",
                "--set",
                "monitoring=true",
                "--atomic",
                "--timeout",
                "5m",
            )


def check():
    with forward(NS, "svc/observability-grafana", 80) as base:
        health = get(base + "/api/health", timeout=30)
        if health["database"] != "ok":
            raise RuntimeError("Grafana health failure")
    with forward(NS, "svc/observability-kube-prometh-prometheus", 9090) as base:
        expressions = [
            'up{service="clouddeploy"}',
            'kube_deployment_status_replicas_available{deployment="clouddeploy"}',
            "count(node_cpu_seconds_total)",
            'count(container_memory_working_set_bytes{container="api"})',
            "sum(clouddeploy_http_requests_total)",
        ]
        for _ in range(20):
            data = {
                q: get(base + "/api/v1/query?" + urlencode({"query": q}), timeout=30)["data"][
                    "result"
                ]
                for q in expressions
            }
            groups = get(base + "/api/v1/rules", timeout=30)["data"]["groups"]
            rules = [r for g in groups if g["name"] == "clouddeploy" for r in g["rules"]]
            if (
                all(data.values())
                and all(float(p["value"][1]) > 0 for rows in data.values() for p in rows)
                and len(rules) == 5
                and all(r["health"] == "ok" for r in rules)
            ):
                print("Grafana, Prometheus, five alert rules and workload metrics healthy")
                path = Path("reports/runs/monitoring.json")
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_text(
                    json.dumps(
                        {
                            "grafana": health,
                            "metrics": data,
                            "rules": {r["name"]: r["health"] for r in rules},
                        },
                        indent=2,
                    )
                    + "\n"
                )
                return
            time.sleep(8)
        raise RuntimeError(f"Incomplete telemetry: {data}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["install", "check", "grafana", "prometheus", "remove"])
    target = p.add_mutually_exclusive_group()
    target.add_argument("--eks-context")
    target.add_argument("--ci", action="store_true", help="Install the isolated kind test profile")
    a = p.parse_args()
    if not a.eks_context:
        os.environ["KUBECONFIG"] = str(ROOT / ".local/kubeconfig")
    if read("kubectl", "config", "current-context") != (a.eks_context or "kind-clouddeploy"):
        raise RuntimeError("Unexpected context")
    if a.action == "install":
        install(not a.eks_context, ci=a.ci)
    elif a.action == "check":
        check()
    elif a.action == "remove":
        run("helm", "uninstall", "observability", "-n", NS, "--wait")
        run(
            *K,
            "delete",
            "prometheusrule/clouddeploy",
            "configmap/clouddeploy-dashboard",
            "secret/grafana-login",
            "--ignore-not-found",
        )
    else:
        svc = (
            "svc/observability-grafana"
            if a.action == "grafana"
            else "svc/observability-kube-prometh-prometheus"
        )
        run(*K, "port-forward", svc, "3000:80" if a.action == "grafana" else "9090:9090")
