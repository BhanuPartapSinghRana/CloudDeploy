"""Black-box checks for a fresh two-replica kind install on a GitHub-hosted runner."""

import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from scripts.cloud import initialize
from scripts.deploy import deploy, forward, get, read

NS = "clouddeploy-development"
K = ["kubectl", "--request-timeout=8s", "-n", NS]
PROXY = f"/api/v1/namespaces/{NS}/services/http:clouddeploy:http/proxy"
REPORT = Path("reports/runs/kind")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def snapshot():
    pods = json.loads(
        read(*K, "get", "pods", "-l", "app.kubernetes.io/name=clouddeploy", "-o", "json")
    )
    ready, rejected = [], []
    for pod in pods["items"]:
        if pod["metadata"].get("deletionTimestamp"):
            continue
        api = pod["spec"]["containers"][0]
        tag = api["image"].split(":")[-1]
        if any(
            c["type"] == "Ready" and c["status"] == "True"
            for c in pod["status"].get("conditions", [])
        ):
            ready.append(tag)
        elif (
            tag.startswith("reject-")
            and api["readinessProbe"]["httpGet"]["path"] == "/intentionally-unready"
        ):
            rejected.append(pod["metadata"]["uid"])
    response = json.loads(read(*K, "get", "--raw", PROXY + "/readyz"))
    require(response["status"] == "ready", "Service readiness failed")
    return {
        "at": datetime.now(UTC).isoformat(),
        "ready": ready,
        "served": response["version"],
        "rejected": rejected,
    }


def check_samples(samples, sha, broken):
    allowed = {sha} if broken else {"local", sha}
    for sample in samples:
        require(len(sample["ready"]) >= 2, "Lost ready capacity")
        require(set(sample["ready"]) <= allowed, "Unexpected pod became ready")
        require(sample["served"] in allowed, "Service served an unexpected version")
    if not broken:
        require(any(set(s["ready"]) == allowed for s in samples), "Missing ready overlap")
    require(
        samples[-1]["ready"] == [sha, sha] and samples[-1]["served"] == sha, "Wrong final version"
    )


def exercise(samples, sha, *, broken=False):
    tag = "reject-" + sha if broken else sha
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(deploy, "development", "clouddeploy", tag, local=True, broken=broken)
        while not job.done():
            samples.append(snapshot())
            time.sleep(1)
        try:
            job.result()
        except subprocess.CalledProcessError as exc:
            if (
                not broken
                or list(exc.cmd[:4]) != ["helm", "-n", NS, "upgrade"]
                or "--atomic" not in exc.cmd
            ):
                raise
        else:
            require(not broken, "The invalid release unexpectedly succeeded")
    samples.append(snapshot())
    check_samples(samples, sha, broken)


def check_rollback(history, events, samples):
    uids = {uid for sample in samples for uid in sample["rejected"]}
    failures = [
        e["message"]
        for e in events
        if e["involvedObject"]["uid"] in uids
        and e["reason"] == "Unhealthy"
        and "Readiness probe failed" in e["message"]
        and "404" in e["message"]
    ]
    require(failures, "Missing HTTP 404 readiness event for the rejected pod")
    require(
        [(int(r["revision"]), r["status"]) for r in history]
        == [(1, "superseded"), (2, "superseded"), (3, "failed"), (4, "deployed")]
        and "deadline exceeded" in history[2]["description"]
        and history[3]["description"] == "Rollback to 2",
        "Helm did not time out and restore the known-good revision",
    )
    return failures[0]


def checkpoint(tag):
    dep = json.loads(read(*K, "get", "deployment", "clouddeploy", "-o", "json"))
    api = dep["spec"]["template"]["spec"]["containers"][0]
    require(
        api["image"] == "clouddeploy:" + tag
        and api["readinessProbe"]["httpGet"]["path"] == "/readyz"
        and dep["status"].get("availableReplicas") == 2
        and dep["status"].get("updatedReplicas") == 2,
        "Deployment image, probe or replica count differs from the expected state",
    )
    with forward(NS) as base:
        live, ready = get(base + "/healthz"), get(base + "/readyz")
        journal = get(base + "/api/releases?limit=3")
    require(live == {"status": "ok", "version": tag}, "Unexpected liveness response")
    require(
        ready == {"status": "ready", "version": tag, "environment": "development"},
        "Unexpected readiness response",
    )
    return {
        "image": api["image"],
        "available": 2,
        "healthz": live,
        "readyz": ready,
        "journal": journal,
    }


def guard_hosted_kind():
    require(
        os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
        and Path(os.environ["KUBECONFIG"]).resolve() == Path(".local/kubeconfig").resolve()
        and read("kubectl", "config", "current-context") == "kind-clouddeploy",
        "Expected a disposable kind cluster on the hosted runner",
    )


def main():
    guard_hosted_kind()
    sha = os.environ["GITHUB_SHA"]
    os.environ["RELEASE_TOKEN"] = initialize()["RELEASE_TOKEN"]
    REPORT.mkdir(parents=True, exist_ok=True)
    report = {"sha": sha, "passed": False, "rolling": [], "rollback": []}
    try:
        report["baseline"] = checkpoint("local")
        exercise(report["rolling"], sha)
        report["upgraded"] = checkpoint(sha)
        exercise(report["rollback"], sha, broken=True)
        report["history"] = json.loads(
            read("helm", "-n", NS, "history", "clouddeploy", "-o", "json")
        )
        events = json.loads(read(*K, "get", "events", "-o", "json"))["items"]
        report["failure"] = check_rollback(report["history"], events, report["rollback"])
        report["restored"] = checkpoint(sha)
        require(
            [(r["version"], r["status"]) for r in report["restored"]["journal"]]
            == [("reject-" + sha, "rolled_back"), (sha, "success"), ("local", "success")],
            "The PostgreSQL journal does not match the release sequence",
        )
        report["passed"] = True
    finally:
        (REPORT / "verification.json").write_text(json.dumps(report, indent=2) + "\n")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print(f"### kind verification passed for `{sha[:12]}`\n", file=summary)
        print("Liveness, database readiness and release journal checks passed.\n", file=summary)
        for phase in ("rolling", "rollback"):
            samples = report[phase]
            minimum = min(len(s["ready"]) for s in samples)
            print(
                f"- {phase.title()} — {len(samples)} service checks, minimum {minimum} ready pods",
                file=summary,
            )
        print(
            "- HTTP 404 on the injected probe. Helm restored revision 2 as revision 4.",
            file=summary,
        )


if __name__ == "__main__":
    main()
