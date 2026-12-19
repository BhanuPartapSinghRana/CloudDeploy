"""Helm delivery with readiness/version/DB checks and recovery of the last good revision."""

import argparse
import json
import os
import re
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.request import Request, urlopen

NAME = "clouddeploy"
CHART = "helm/clouddeploy"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


def read(*args):
    return run(*args, stdout=subprocess.PIPE).stdout.strip()


@contextmanager
def forward(ns, service="svc/clouddeploy", remote=80):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen(
        ["kubectl", "-n", ns, "port-forward", service, f"{port}:{remote}", "--address=127.0.0.1"],
        stdout=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if proc.poll() is not None:
                raise RuntimeError("Port forward terminated")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                    break
            except OSError:
                time.sleep(0.2)
        else:
            raise TimeoutError("Port forward timeout")
        yield f"http://127.0.0.1:{port}"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def get(url, timeout=6):
    with urlopen(url, timeout=timeout) as r:
        return json.load(r)


def verify(ns, tag):
    run("kubectl", "-n", ns, "rollout", "status", "deployment/clouddeploy", "--timeout=120s")
    for attempt in range(4):
        with forward(ns) as base:
            ready = get(base + "/readyz")
            if (
                ready["version"] == tag
                and ready["status"] == "ready"
                and isinstance(get(base + "/api/releases"), list)
            ):
                print("Verified", ready, flush=True)
                return ready
        time.sleep(3)
    raise RuntimeError("Unexpected running version")


def event(ns, tag, status, start):
    token = os.environ.get("RELEASE_TOKEN")
    if not token:
        return
    with forward(ns) as url:
        payload = {
            "service": NAME,
            "version": tag,
            "status": status,
            "duration_ms": int((time.monotonic() - start) * 1000),
        }
        req = Request(
            url + "/api/releases",
            json.dumps(payload).encode(),
            {"Content-Type": "application/json", "Authorization": "Bearer " + token},
        )
        with urlopen(req, timeout=6) as r:
            if r.status != 201:
                raise RuntimeError("Release journal write failed")


def deploy(env, repo, tag, *, broken=False, local=False):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", tag) or tag == "latest":
        raise ValueError("Choose a versioned tag")
    ns = NAME + "-" + env
    if local or broken:
        if (
            read("kubectl", "config", "current-context") != "kind-clouddeploy"
            or env != "development"
        ):
            raise RuntimeError("Demo requires kind-clouddeploy")
    elif not repo.endswith("/clouddeploy/api") or not os.environ.get("RELEASE_TOKEN"):
        raise ValueError("Set RELEASE_TOKEN and use the configured ECR repository")
    helm = ["helm", "-n", ns]
    old = json.loads(read(*helm, "list", "--deployed", "--filter", "^clouddeploy$", "-o", "json"))
    revision = old[0]["revision"] if old else None
    previous = (
        json.loads(read(*helm, "get", "values", NAME, "-o", "json"))["image"]["tag"]
        if old
        else None
    )
    args = [
        *helm,
        "upgrade",
        "--install",
        NAME,
        CHART,
        "-f",
        f"{CHART}/{env}.yaml",
        "--atomic",
        "--wait",
        "--timeout",
        "50s" if broken else "6m",
        "--history-max",
        "12",
        "--set-string",
        "image.repository=" + repo,
        "--set-string",
        "image.tag=" + tag,
    ]
    if not local:
        args += ["--set", "localDatabase=false,monitoring=true"]
    elif read(
        "kubectl",
        "get",
        "crd",
        "servicemonitors.monitoring.coreos.com",
        "--ignore-not-found",
        "-o",
        "name",
    ):
        args += ["--set", "monitoring=true"]
    if broken:
        args += ["--set", "readinessPath=/intentionally-unready"]
    if extra := os.getenv("HELM_VALUES"):
        if not Path(extra).is_file():
            raise ValueError("HELM_VALUES file missing")
        args += ["-f", extra]
    start = time.monotonic()
    upgraded = False
    try:
        run(*args)
        upgraded = True
        verify(ns, tag)
    except Exception:
        # Helm --atomic already restores failed upgrades. Also recover failed HTTP verification.
        if upgraded:
            if revision:
                run(*helm, "rollback", NAME, str(revision), "--wait", "--timeout", "6m")
            else:
                run(*helm, "uninstall", NAME, "--wait")
        if previous:
            verify(ns, previous)
            event(ns, tag, "rolled_back", start)
        raise
    event(ns, tag, "success", start)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("environment", choices=["development", "staging", "production"])
    p.add_argument("repository")
    p.add_argument("tag")
    a = p.parse_args()
    deploy(a.environment, a.repository, a.tag)
