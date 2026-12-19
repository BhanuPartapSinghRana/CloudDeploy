"""Validate rendered contracts without needing an active kubeconfig."""

import json
import subprocess
from pathlib import Path

import yaml

chart = "helm/clouddeploy"
for env in ("development", "staging", "production"):
    opts = [chart, "-f", f"{chart}/{env}.yaml"]
    subprocess.run(["helm", "lint", *opts], check=True)
    rendered = subprocess.check_output(
        [
            "helm",
            "template",
            "clouddeploy",
            *opts,
            "--set",
            "ingress.enabled=true,ingress.host=app.test,ingress.tlsSecret=site-tls,monitoring=true",
        ],
        text=True,
    )
    docs = {d["kind"]: d for d in yaml.safe_load_all(rendered) if d}
    assert {
        "ServiceMonitor",
        "Deployment",
        "ConfigMap",
        "Ingress",
        "HorizontalPodAutoscaler",
        "Service",
    } <= docs.keys()
    assert ("StatefulSet" in docs) == (env == "development")
    assert ("PodDisruptionBudget" in docs) == (env != "development")
    assert "Secret" not in docs
    spec = docs["Deployment"]["spec"]
    assert spec["strategy"]["rollingUpdate"]["maxUnavailable"] == 0
    assert "replicas" not in spec
    template = spec["template"]["spec"]
    assert template["securityContext"]["runAsNonRoot"]
    assert template["containers"][0]["readinessProbe"]["httpGet"]["path"] == "/readyz"
assert len(json.loads(Path("monitoring/dashboard.json").read_text())["panels"]) == 6
assert (
    len(yaml.safe_load(Path("monitoring/alerts.yaml").read_text())["spec"]["groups"][0]["rules"])
    == 5
)
print("Chart, dashboard and alert contracts passed.")
