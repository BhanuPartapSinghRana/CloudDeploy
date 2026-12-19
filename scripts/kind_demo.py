"""Create and operate a private local kind context. No cloud credentials required."""

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from urllib.request import urlopen

from cloud import ROOT, initialize
from deploy import deploy, forward, get, read, run, verify
from load import load

NS = "clouddeploy-development"
K = ["kubectl", "-n", NS]
STATE = ROOT / ".local"
STATE.mkdir(exist_ok=True)
os.environ["KUBECONFIG"] = str(STATE / "kubeconfig")
REPORT = ROOT / "reports" / "runs"
METRICS_URL = (
    "https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.8.0/components.yaml"
)
METRICS_HASH = "ff64d1a13b9ac3b0635f0dd985815fb44c23eed4706c04e5db1daadf6bc0a83b"


def guard():
    if read("kubectl", "config", "current-context") != "kind-clouddeploy":
        raise RuntimeError("Expected the project's kind cluster")


def apply(doc):
    run("kubectl", "apply", "-f", "-", input=json.dumps(doc))


def power(start):
    guard()
    node = "clouddeploy-control-plane"
    cluster = read(
        "docker", "inspect", "--format", '{{index .Config.Labels "io.x-k8s.kind.cluster"}}', node
    )
    if cluster != "clouddeploy":
        raise RuntimeError("Unexpected kind node")
    run("docker", "start" if start else "stop", node)
    if start:
        for _ in range(60):
            if (
                subprocess.run(
                    ["kubectl", "get", "--raw=/readyz"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                ).returncode
                == 0
            ):
                break
            time.sleep(3)
        else:
            raise TimeoutError("Kubernetes API did not recover")
        run(*K, "rollout", "status", "deploy/clouddeploy", "--timeout=240s")


def setup():
    if "clouddeploy" not in read("kind", "get", "clusters").splitlines():
        run(
            "kind",
            "create",
            "cluster",
            "--name",
            "clouddeploy",
            "--image",
            "kindest/node:v1.35.0",
            "--wait",
            "180s",
        )
    install_metrics()
    run("docker", "build", "--provenance=false", "-t", "clouddeploy:local", ".")
    run("kind", "load", "docker-image", "clouddeploy:local", "--name", "clouddeploy")
    install()


def install_metrics():
    guard()
    if not read(
        "kubectl",
        "-n",
        "kube-system",
        "get",
        "deployment",
        "metrics-server",
        "--ignore-not-found",
        "-o",
        "name",
    ):
        with urlopen(METRICS_URL, timeout=40) as response:
            manifest = response.read()
        if hashlib.sha256(manifest).hexdigest() != METRICS_HASH:
            raise RuntimeError("Metrics server checksum mismatch")
        run(
            "kubectl",
            "apply",
            "-f",
            "-",
            input=manifest.decode().replace(
                "- --kubelet-preferred-address-types",
                "- --kubelet-insecure-tls\n        - --kubelet-preferred-address-types",
            ),
        )
    run(
        "kubectl",
        "-n",
        "kube-system",
        "rollout",
        "status",
        "deploy/metrics-server",
        "--timeout=180s",
    )


def install():
    guard()
    apply({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NS}})
    existing = read(*K, "get", "deploy", "clouddeploy", "--ignore-not-found", "-o", "name")
    path = STATE / "db-password"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    password = path.read_text().strip()
    for name, values in [
        ("clouddeploy-postgres", {"password": password}),
        (
            "clouddeploy-runtime",
            {
                "DATABASE_URL": f"postgresql://clouddeploy:{password}@clouddeploy-db:5432/clouddeploy",
                "RELEASE_TOKEN": os.environ["RELEASE_TOKEN"],
            },
        ),
    ]:
        run(
            "kubectl",
            "apply",
            "--server-side",
            "-f",
            "-",
            input=json.dumps(
                {
                    "apiVersion": "v1",
                    "kind": "Secret",
                    "metadata": {"name": name, "namespace": NS},
                    "stringData": values,
                }
            ),
        )
    deploy("development", "clouddeploy", "local", local=True)
    if existing:
        run(*K, "rollout", "restart", "deployment/clouddeploy")
        verify(NS, "local")


def save(name, data):
    REPORT.mkdir(parents=True, exist_ok=True)
    (REPORT / name).write_text(json.dumps(data, indent=2) + "\n")


def scale():
    guard()
    samples = []

    def observe():
        hpa = json.loads(read(*K, "get", "hpa", "clouddeploy", "-o", "json"))["status"]
        dep = json.loads(read(*K, "get", "deploy", "clouddeploy", "-o", "json"))["status"]
        sample = dict(
            at=datetime.now(UTC).isoformat(),
            ready=dep.get("readyReplicas", 0),
            desired=hpa.get("desiredReplicas"),
            metrics=hpa.get("currentMetrics"),
        )
        samples.append(sample)
        print(sample, flush=True)

    observe()
    if samples[0]["ready"] >= 4:
        raise RuntimeError("Already at maximum replicas. Wait for idle scale-down and retry.")
    # A port forward pins traffic to one pod, so this demonstrates the controller, not LB capacity.
    with forward(NS) as base, ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(load, base + "/api/releases", 12, 100, REPORT / "kind-load.json")
        while not task.done():
            time.sleep(8)
            observe()
        result = task.result()
    save("autoscaling.json", samples)
    if max(s["ready"] for s in samples) <= samples[0]["ready"] or result["errors"]:
        raise RuntimeError("Missing scale-out or request errors. Inspect reports/runs.")


def rollout():
    guard()
    stamp = str(int(time.time()))
    tag = "demo-" + stamp
    # Build a distinct OCI image for a metadata-only release.
    run(
        "docker",
        "build",
        "--provenance=false",
        "--label",
        "org.opencontainers.image.version=" + tag,
        "-t",
        "clouddeploy:" + tag,
        ".",
    )
    run("kind", "load", "docker-image", "clouddeploy:" + tag, "--name", "clouddeploy")
    observations = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(deploy, "development", "clouddeploy", tag, local=True)
        while not job.done():
            pods = json.loads(
                read(*K, "get", "pods", "-l", "app.kubernetes.io/name=clouddeploy", "-o", "json")
            )["items"]
            observations.append(
                {
                    "at": datetime.now(UTC).isoformat(),
                    "pods": [
                        {
                            "image": p["spec"]["containers"][0]["image"],
                            "ready": any(
                                c["type"] == "Ready" and c["status"] == "True"
                                for c in p["status"].get("conditions", [])
                            ),
                        }
                        for p in pods
                    ],
                }
            )
            time.sleep(2)
        job.result()
    save("rolling.json", observations)
    try:
        deploy("development", "clouddeploy", tag, local=True, broken=True)
    except subprocess.CalledProcessError:
        history = json.loads(read("helm", "history", "clouddeploy", "-n", NS, "-o", "json"))
        save("history.json", history)
        if history[-2]["status"] != "failed" or "Rollback" not in history[-1]["description"]:
            raise
        verify(NS, tag)
        with forward(NS) as base:
            save(
                "recovery.json",
                {"health": get(base + "/readyz"), "journal": get(base + "/api/releases?limit=3")},
            )
    else:
        raise RuntimeError("Expected failed readiness rollout")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument(
        "action",
        choices=[
            "up",
            "install",
            "metrics",
            "scale",
            "rollout",
            "serve",
            "delete",
            "stop",
            "resume",
        ],
    )
    a = p.parse_args()
    os.environ["RELEASE_TOKEN"] = initialize()["RELEASE_TOKEN"]
    if a.action == "up":
        setup()
    elif a.action == "install":
        install()
    elif a.action == "metrics":
        install_metrics()
    elif a.action in ("stop", "resume"):
        power(a.action == "resume")
    elif a.action == "scale":
        scale()
    elif a.action == "rollout":
        rollout()
    elif a.action == "serve":
        guard()
        run(*K, "port-forward", "svc/clouddeploy", "8081:80")
    elif a.action == "delete":
        guard()
        run("kind", "delete", "cluster", "--name", "clouddeploy")
