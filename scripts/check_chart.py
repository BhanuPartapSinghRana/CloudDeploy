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
    if env == "development":
        assert "args" not in docs["StatefulSet"]["spec"]["template"]["spec"]["containers"][0]
    assert ("PodDisruptionBudget" in docs) == (env != "development")
    assert "Secret" not in docs
    spec = docs["Deployment"]["spec"]
    assert spec["strategy"]["rollingUpdate"]["maxUnavailable"] == 0
    assert "replicas" not in spec
    assert (
        docs["HorizontalPodAutoscaler"]["spec"]["behavior"]["scaleDown"][
            "stabilizationWindowSeconds"
        ]
        == 120
    )
    template = spec["template"]["spec"]
    assert template["securityContext"]["runAsNonRoot"]
    assert template["containers"][0]["readinessProbe"]["httpGet"]["path"] == "/readyz"
for scaling in ("false", "true"):
    rendered = subprocess.check_output(
        [
            "helm",
            "template",
            "clouddeploy",
            chart,
            "-f",
            f"{chart}/development.yaml",
            "-f",
            f"{chart}/ci.yaml",
            "--set",
            f"autoscaling.enabled={scaling}",
        ],
        text=True,
    )
    docs = {d["kind"]: d for d in yaml.safe_load_all(rendered) if d}
    args = docs["StatefulSet"]["spec"]["template"]["spec"]["containers"][0]["args"]
    assert "archive_mode=on" in args and "track_commit_timestamp=on" in args
    assert any(arg.startswith("archive_command=") and "wal-archive" in arg for arg in args)
    spec = docs["Deployment"]["spec"]
    if scaling == "true":
        hpa = docs["HorizontalPodAutoscaler"]["spec"]
        assert "replicas" not in spec
        assert (hpa["minReplicas"], hpa["maxReplicas"]) == (2, 4)
        assert hpa["metrics"][0]["resource"]["target"]["averageUtilization"] == 50
        assert hpa["behavior"]["scaleDown"]["stabilizationWindowSeconds"] == 30
    else:
        assert "HorizontalPodAutoscaler" not in docs and spec["replicas"] == 2
assert len(json.loads(Path("monitoring/dashboard.json").read_text())["panels"]) == 6
assert (
    len(yaml.safe_load(Path("monitoring/alerts.yaml").read_text())["spec"]["groups"][0]["rules"])
    == 5
)
print("Chart, dashboard and alert contracts passed.")
