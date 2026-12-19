"""Bounded, one-replica-at-a-time failure drills for the runner's disposable kind cluster."""

import json
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

from scripts.deploy import forward, get, read, run
from scripts.incident_report import save
from scripts.kind_ci import NS, PROXY, K, checkpoint, guard_hosted_kind, require
from scripts.kind_monitoring import NAMESPACE, deliveries, now, query

RESTART = "CloudDeployCIProcessRestart"
LOSS = "CloudDeployCIPodLoss"
POD = re.compile(r"clouddeploy-[a-z0-9]+-[a-z0-9]+")
STOP = """import os, signal
cmd = open('/proc/1/cmdline', 'rb').read().split(bytes([0]))
if b'app.main:app' not in cmd or not any(b'uvicorn' in arg for arg in cmd):
    raise SystemExit('Unexpected API process')
os.kill(1, signal.SIGTERM)
"""


def guard():
    guard_hosted_kind()
    uid = os.environ.get("KIND_CLUSTER_UID")
    require(
        os.getenv("GITHUB_ACTIONS") == "true"
        and uid
        and read("kubectl", "get", "namespace", "kube-system", "-o", "jsonpath={.metadata.uid}")
        == uid
        and read("kubectl", "get", "nodes", "-o", "name") == "node/clouddeploy-control-plane",
        "Refusing to inject faults outside the cluster created by this job",
    )


def controller(obj, kind):
    return next(
        ref
        for ref in obj["metadata"]["ownerReferences"]
        if ref.get("controller") and ref["kind"] == kind
    )


def inventory(sha):
    data = json.loads(
        read(
            *K,
            "get",
            "deployment,replicaset,pod",
            "-l",
            "app.kubernetes.io/instance=clouddeploy",
            "-o",
            "json",
        )
    )["items"]
    (deployment,) = [
        o for o in data if o["kind"] == "Deployment" and o["metadata"]["name"] == "clouddeploy"
    ]
    owners = {
        o["metadata"]["uid"]
        for o in data
        if o["kind"] == "ReplicaSet"
        and controller(o, "Deployment")["uid"] == deployment["metadata"]["uid"]
    }
    pods = {}
    for pod in data:
        meta = pod["metadata"]
        if pod["kind"] != "Pod" or meta.get("deletionTimestamp"):
            continue
        name = meta["name"]
        (api,) = pod["spec"]["containers"]
        require(
            POD.fullmatch(name)
            and controller(pod, "ReplicaSet")["uid"] in owners
            and api["name"] == "api"
            and api["image"] == "clouddeploy:" + sha
            and not pod["spec"].get("hostPID")
            and not pod["spec"].get("shareProcessNamespace"),
            "Unexpected workload identity",
        )
        status = next(
            (s for s in pod["status"].get("containerStatuses", []) if s["name"] == "api"), {}
        )
        pods[name] = {
            "uid": meta["uid"],
            "ready": status.get("ready", False),
            "restarts": status.get("restartCount", 0),
            "container": status.get("containerID", "").split("://")[-1],
        }
    return {
        "desired": deployment["spec"]["replicas"],
        "available": deployment["status"].get("availableReplicas", 0),
        "pods": pods,
    }


def stable(state):
    pods = state["pods"]
    return state["desired"] == state["available"] == len(pods) == 2 and all(
        p["ready"] and p["container"] for p in pods.values()
    )


def isolate_capacity():
    # A fresh container can briefly exceed the load test's small CPU target. An HPA
    # scale-in may then remove the very pod whose restart we need to verify.
    guard()
    # The HPA can report the count from its previous reconciliation even when
    # the Deployment and pods are already back at the baseline.
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        hpa = json.loads(read(*K, "get", "hpa", "clouddeploy", "-o", "json"))
        status = hpa.get("status", {})
        current, desired = status.get("currentReplicas"), status.get("desiredReplicas")
        if current == desired == 2:
            break
        print("Waiting for HPA status to settle", current, desired, flush=True)
        time.sleep(3)
    else:
        raise TimeoutError("HPA did not confirm two current and desired replicas")
    expected = {
        "/spec/scaleTargetRef/apiVersion": "apps/v1",
        "/spec/scaleTargetRef/kind": "Deployment",
        "/spec/scaleTargetRef/name": "clouddeploy",
        "/spec/minReplicas": 2,
        "/spec/maxReplicas": 4,
        "/status/currentReplicas": 2,
        "/status/desiredReplicas": 2,
    }
    patch = [{"op": "test", "path": key, "value": value} for key, value in expected.items()]
    patch.append({"op": "replace", "path": "/spec/maxReplicas", "value": 2})
    updated = json.loads(
        read(
            *K, "patch", "hpa", "clouddeploy", "--type=json", "-p", json.dumps(patch), "-o", "json"
        )
    )
    spec = updated["spec"]
    require(spec["minReplicas"] == spec["maxReplicas"] == 2, "Unable to isolate incident capacity")
    print("Held the CI autoscaler at its two-replica baseline after the load test", flush=True)
    return {
        "prior_max": expected["/spec/maxReplicas"],
        "min": spec["minReplicas"],
        "max": spec["maxReplicas"],
    }


def install_rules(process, loss):
    require(
        process != loss and all(POD.fullmatch(p) for p in (process, loss)), "Invalid drill targets"
    )
    doc = (
        Path("ci/incident-alerts.yaml")
        .read_text()
        .replace("__PROCESS_POD__", process)
        .replace("__LOSS_POD__", loss)
    )
    run("kubectl", "-n", NAMESPACE, "apply", "-f", "-", input=doc)


def rules(prom, group="clouddeploy-incidents"):
    groups = get(prom + "/api/v1/rules?type=alert")["data"]["groups"]
    return {r["name"]: r for g in groups if g["name"] == group for r in g["rules"]}


def wait_for_rules(prom, process, loss):
    deadline = time.monotonic() + 130
    while time.monotonic() < deadline:
        current = rules(prom)
        if set(current) == {RESTART, LOSS} and all(
            r["health"] == "ok" and r["state"] == "inactive" for r in current.values()
        ):
            # The restart counter needs a pre-fault sample, and the loss rule needs the original pod.
            ready = query(
                prom,
                f'count_over_time(kube_pod_container_status_restarts_total{{namespace="{NS}",container="api",pod="{process}"}}[60s]) >= 2',
            )
            present = query(prom, f'kube_pod_info{{namespace="{NS}",pod="{loss}"}}')
            if ready and present:
                return {name: r["query"] for name, r in current.items()}
        time.sleep(4)
    raise TimeoutError("Incident rules or pre-fault kube-state-metrics samples unavailable")


def inject(incident, sha):
    alert, target = incident["alert"], incident["target"]
    guard()
    state = inventory(sha)
    require(
        stable(state) and state["pods"] == incident["before"]["pods"] and target in state["pods"],
        "Replica identities or capacity changed before injection",
    )
    incident["injected_at"] = now()
    start = time.monotonic()
    if alert == RESTART:
        run(*K, "exec", target, "-c", "api", "--", "python", "-c", STOP)
    elif alert == LOSS:
        run(*K, "delete", "pod", target, "--wait=false")
    else:
        raise ValueError("Unknown fault")
    return start


def recovered(alert, target, before, state):
    if not stable(state):
        return False
    old, new = before["pods"], state["pods"]
    (survivor,) = set(old) - {target}
    if new.get(survivor) != old[survivor]:
        return False
    if alert == RESTART:
        return (
            target in new
            and new[target]["uid"] == old[target]["uid"]
            and new[target]["container"] != old[target]["container"]
            and new[target]["restarts"] == old[target]["restarts"] + 1
        )
    return (
        alert == LOSS
        and target not in new
        and old[target]["uid"] not in {p["uid"] for p in new.values()}
    )


def probe(sha, journal):
    try:
        ready = json.loads(read(*K, "get", "--raw", PROXY + "/readyz"))
        releases = json.loads(read(*K, "get", "--raw", PROXY + "/api/releases?limit=3"))
    except (subprocess.CalledProcessError, json.JSONDecodeError):
        return False
    return ready.get("status") == "ready" and ready.get("version") == sha and releases == journal


def alert_sample(prom, am, alert, target, *, group="clouddeploy-incidents", uid=None):
    rule = rules(prom, group)[alert]
    require(rule["health"] == "ok", "Incident rule evaluation failed")

    def matches(labels):
        return (
            labels.get("alertname") == alert
            and labels.get("scope") == "kind-ci"
            and labels.get("pod") == target
            and (uid is None or labels.get("uid") == uid)
            and labels.get("namespace") == NS
        )

    active = [
        a["fingerprint"]
        for a in get(am + "/api/v2/alerts")
        if matches(a["labels"]) and a["status"]["state"] == "active"
    ]
    if rule["state"] == "firing":
        require(
            any(matches(a["labels"]) and a["state"] == "firing" for a in rule["alerts"]),
            "Firing alert does not match affected pod",
        )
    return {"prometheus": rule["state"], "alertmanager": active}


def receipt_pair(incident):
    start = datetime.fromisoformat(incident["injected_at"])
    active = {
        fp
        for row in incident["timeline"]
        if row["prometheus"] == "firing"
        for fp in row["alertmanager"]
    }
    events = [
        e
        for e in incident["deliveries"]
        if e["alert"] == incident["alert"]
        and e["pod"] == incident["target"]
        and e["fingerprint"] in active
    ]
    for sent in events:
        for cleared in events:
            if (
                sent["status"] == "firing"
                and cleared["status"] == "resolved"
                and sent["fingerprint"] == cleared["fingerprint"]
                and sent["starts_at"] == cleared["starts_at"]
                and start
                <= datetime.fromisoformat(sent["starts_at"])
                <= datetime.fromisoformat(sent["at"])
                < datetime.fromisoformat(cleared["at"])
            ):
                return [sent, cleared]
    return []


def exercise(incident, prom, am, sha, journal):
    target, alert = incident["target"], incident["alert"]
    before = incident["before"] = inventory(sha)
    require(
        alert_sample(prom, am, alert, target) == {"prometheus": "inactive", "alertmanager": []},
        "Incident already active before injection",
    )
    require(probe(sha, journal), "Service not healthy at baseline")
    print("Injecting", alert, "on", target, flush=True)
    start = inject(incident, sha)
    while time.monotonic() - start < 125:
        state = inventory(sha)
        healthy = probe(sha, journal)
        row = {
            "at": now(),
            "elapsed_s": round(time.monotonic() - start, 3),
            "ready": sum(p["ready"] for p in state["pods"].values()),
            "available": state["available"],
            "service_ok": healthy,
            **alert_sample(prom, am, alert, target),
        }
        timeline = incident["timeline"]
        if not timeline or row["prometheus"] != timeline[-1]["prometheus"]:
            print(row, flush=True)
        timeline.append(row)
        require(row["ready"] >= 1, "Lost all ready API replicas")
        restored_now = healthy and recovered(alert, target, before, state)
        if restored_now and "recovered_s" not in incident:
            incident.update(recovered_s=row["elapsed_s"], after=state)
            print("Observed automatic recovery", row, flush=True)
        if (
            row["prometheus"] == "inactive"
            and not row["alertmanager"]
            and any(t["prometheus"] == "firing" for t in timeline)
        ):
            if not receipt_pair(incident):
                incident["deliveries"] = [
                    e for e in deliveries() if e["alert"] == alert and e["pod"] == target
                ]
            pair = receipt_pair(incident)
            if pair and restored_now:
                incident["deliveries"] = pair
                restored = checkpoint(sha)
                require(restored["journal"] == journal, "Release journal changed")
                incident["verified"] = {
                    "healthz": restored["healthz"],
                    "readyz": restored["readyz"],
                    "journal_unchanged": True,
                }
                incident["passed"] = True
                return
        time.sleep(1.5)
    raise TimeoutError(f"{alert} lacked verified recovery, firing or matching resolution")


def main():
    guard()
    sha = os.environ["GITHUB_SHA"]
    prior = json.loads(Path("reports/runs/monitoring/monitoring.json").read_text())
    require(prior["passed"] and prior["sha"] == sha, "Run the monitored load test first")
    report = {"sha": sha, "run_id": os.environ["GITHUB_RUN_ID"], "passed": False, "incidents": []}
    try:
        baseline = inventory(sha)
        require(stable(baseline), "Two healthy API replicas required")
        process, loss = sorted(baseline["pods"])
        journal = checkpoint(sha)["journal"]
        require(journal, "Expected existing release records")
        install_rules(process, loss)
        with (
            forward(NAMESPACE, "svc/observability-kube-prometh-prometheus", 9090) as prom,
            forward(NAMESPACE, "svc/observability-kube-prometh-alertmanager", 9093) as am,
        ):
            report["queries"] = wait_for_rules(prom, process, loss)
            report["incident_hpa"] = isolate_capacity()
            for alert, target in [(RESTART, process), (LOSS, loss)]:
                incident = {
                    "alert": alert,
                    "target": target,
                    "passed": False,
                    "timeline": [],
                    "deliveries": [],
                }
                report["incidents"].append(incident)
                exercise(incident, prom, am, sha, journal)
        report["passed"] = True
    except Exception as exc:
        report["failure"] = type(exc).__name__
        raise
    finally:
        save(report)


if __name__ == "__main__":
    main()
