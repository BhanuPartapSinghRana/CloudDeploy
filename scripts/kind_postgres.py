"""Two sequential faults against the hosted job's disposable PostgreSQL StatefulSet."""

import json
import os
import time
from pathlib import Path
from urllib.error import HTTPError, URLError

from scripts.cloud import initialize
from scripts.deploy import forward, get, read, run
from scripts.kind_ci import NS, PROXY, K, require
from scripts.kind_incidents import (
    alert_sample,
    controller,
    guard,
    inventory,
    receipt_pair,
    rules,
    stable,
)
from scripts.kind_monitoring import NAMESPACE, deliveries, now, query
from scripts.postgres_data import (
    HISTORY,
    POD,
    canonical,
    commit_marker,
    snapshot,
    verify_recovery,
)
from scripts.postgres_report import save

GROUP = "clouddeploy-postgres-incidents"
CRASH = "CloudDeployCIPostgresRestart"
LOSS = "CloudDeployCIPostgresPodLoss"
DB = "clouddeploy-db"
CLAIM = "data-" + POD
DATA = "/var/lib/postgresql/data"


def storage():
    sts = json.loads(read(*K, "get", "statefulset", DB, "-o", "json"))
    pvc = json.loads(read(*K, "get", "pvc", CLAIM, "-o", "json"))
    require(
        sts["spec"]["replicas"] == sts["status"].get("readyReplicas") == 1
        and sts["spec"]["serviceName"] == DB
        and sts["metadata"]["annotations"].get("meta.helm.sh/release-name") == "clouddeploy"
        and pvc["status"]["phase"] == "Bound"
        and not pvc["metadata"].get("deletionTimestamp"),
        "Expected one healthy Helm PostgreSQL instance and a bound data claim",
    )
    return {
        "owner": sts["metadata"]["uid"],
        "claim": pvc["metadata"]["uid"],
        "volume": pvc["spec"]["volumeName"],
    }


def database_pod(owner):
    raw = read(*K, "get", "pod", POD, "--ignore-not-found", "-o", "json")
    if not raw:
        return None
    obj = json.loads(raw)
    spec, meta = obj["spec"], obj["metadata"]
    (container,) = spec["containers"]
    require(
        meta["name"] == POD
        and meta["namespace"] == NS
        and controller(obj, "StatefulSet")["uid"] == owner
        and container["name"] == "postgres"
        and container["image"] == "postgres:16-alpine"
        and spec["securityContext"].get("runAsNonRoot") is True
        and not spec.get("hostPID")
        and not spec.get("shareProcessNamespace")
        and any(m["name"] == "data" and m["mountPath"] == DATA for m in container["volumeMounts"])
        and any(
            v["name"] == "data" and v.get("persistentVolumeClaim", {}).get("claimName") == CLAIM
            for v in spec["volumes"]
        ),
        "Unexpected PostgreSQL target or storage",
    )
    status = next(
        (s for s in obj["status"].get("containerStatuses", []) if s["name"] == "postgres"), {}
    )
    return {
        "uid": meta["uid"],
        "container": status.get("containerID", "").split("://")[-1],
        "restarts": status.get("restartCount", 0),
        "ready": bool(status.get("ready") and not meta.get("deletionTimestamp")),
    }


def repaired(alert, old, new):
    if not new or not new["ready"] or not new["container"] or new["container"] == old["container"]:
        return False
    if alert == CRASH:
        return new["uid"] == old["uid"] and new["restarts"] == old["restarts"] + 1
    return alert == LOSS and new["uid"] != old["uid"] and new["restarts"] == 0


def inject(case, disk):
    guard()
    require(
        storage() == disk and database_pod(disk["owner"]) == case["before"],
        "PostgreSQL target changed before injection",
    )
    if case["alert"] == CRASH:
        command = [
            "exec",
            POD,
            "-c",
            "postgres",
            "--",
            "pg_ctl",
            "stop",
            "-D",
            DATA + "/pgdata",
            "-m",
            "immediate",
            "-W",
        ]
    elif case["alert"] == LOSS:
        command = ["delete", "pod", POD, "--wait=false"]
    else:
        raise ValueError("Unexpected PostgreSQL drill")
    print("Injecting", case["alert"], "on", POD, flush=True)
    case["injected_at"] = now()
    start = time.monotonic()
    run(*K, *command)
    return start


def preflight(prom, am, case):
    alert, uid = case["alert"], case["before"]["uid"]
    selector = f'namespace="{NS}",pod="{POD}",uid="{uid}"'
    metric = (
        "kube_pod_container_status_restarts_total{" + selector + ',container="postgres"}'
        if alert == CRASH
        else "kube_pod_info{" + selector + "}"
    )
    current = rules(prom, GROUP)
    require(set(current) == {CRASH, LOSS}, "PostgreSQL alert rules not loaded")
    case["query"] = current[alert]["query"]
    require(
        query(prom, f"count_over_time({metric}[60s]) >= 2") and query(prom, metric),
        "Missing live PostgreSQL samples for the selected pod UID",
    )
    require(
        alert_sample(prom, am, alert, POD, group=GROUP, uid=uid)
        == {"prometheus": "inactive", "alertmanager": []},
        "PostgreSQL alert was active before the fault",
    )


def http(base, path):
    try:
        return 200, get(base + path, timeout=4)
    except HTTPError as error:
        return error.code, None
    except (URLError, TimeoutError, ConnectionError):
        return 0, None


def observe(base, prom, am, case, disk, sha, rows, start):
    pod = database_pod(disk["owner"])
    live_code, live = http(base, "/healthz")
    ready_code, ready = http(base, "/readyz")
    read_code, journal = http(base, HISTORY)
    sample = {
        "at": now(),
        "elapsed_s": round(time.monotonic() - start, 3),
        "pod_uid": pod["uid"] if pod else None,
        "db_ready": bool(pod and pod["ready"]),
        "restarts": pod["restarts"] if pod else None,
        "live_http": live_code,
        "ready_http": ready_code,
        "journal_http": read_code,
        **alert_sample(prom, am, case["alert"], POD, group=GROUP, uid=case["before"]["uid"]),
    }
    timeline = case["timeline"]
    if not timeline or any(
        timeline[-1][key] != sample[key]
        for key in ("db_ready", "prometheus", "ready_http", "journal_http")
    ):
        print(sample, flush=True)
    timeline.append(sample)
    require(live == {"status": "ok", "version": sha}, "API liveness failed during database fault")
    require(ready_code in (200, 503) and read_code in (200, 503), "Unexpected API response")
    if ready_code == 200:
        require(ready["status"] == "ready" and ready["version"] == sha, "Wrong API version")
    if read_code == 200:
        require(canonical(journal) == rows, "Data mismatch on a successful journal read")
    return (
        pod
        if (ready_code == read_code == 200 and repaired(case["alert"], case["before"], pod))
        else None
    )


def check_repair(base, case, disk, rows, pod, start):
    recovered_rows, after = snapshot(base)
    case.update(after=pod, recovered_data=after)
    verify_recovery(case["before_data"], after)
    require(recovered_rows == rows, "Committed rows differ after PostgreSQL recovery")
    case["storage_after"] = storage()
    require(case["storage_after"] == disk, "StatefulSet, PVC or volume changed")
    if case["alert"] == CRASH:
        logs = read(*K, "logs", POD, "-c", "postgres", "--tail=100")
        case["automatic_recovery_log"] = "automatic recovery in progress" in logs
        require(case["automatic_recovery_log"], "PostgreSQL did not log automatic recovery")
    case["recovered_s"] = round(time.monotonic() - start, 3)
    print("Verified PostgreSQL recovery and data integrity", case["recovered_s"], "s", flush=True)


def exercise(report, case, base, prom, am, token, previous):
    sha, disk = report["sha"], report["storage"]
    case["before"] = database_pod(disk["owner"])
    require(
        case["before"] and case["before"]["ready"] and case["before"]["container"],
        "Expected a ready PostgreSQL pod",
    )
    require(inventory(sha) == report["api_baseline"], "API baseline changed")
    preflight(prom, am, case)
    prefix = f"pg-{report['run_id']}-{len(report['incidents'])}"
    rows, case["before_data"] = commit_marker(base, token, prefix + "-before", previous)
    start = inject(case, disk)
    while time.monotonic() - start < 150:
        pod = observe(base, prom, am, case, disk, sha, rows, start)
        if pod and "recovered_s" not in case:
            check_repair(base, case, disk, rows, pod, start)
        timeline = case["timeline"]
        last = timeline[-1]
        if (
            last["prometheus"] == "inactive"
            and not last["alertmanager"]
            and any(s["prometheus"] == "firing" for s in timeline)
        ):
            case["deliveries"] = [
                e for e in deliveries() if e["alert"] == case["alert"] and e["pod"] == POD
            ]
            pair = receipt_pair(case)
            if pair and pod and pod == case["after"] and inventory(sha) == report["api_baseline"]:
                case["deliveries"] = pair
                result, case["write_data"] = commit_marker(base, token, prefix + "-after", rows)
                require(
                    canonical(json.loads(read(*K, "get", "--raw", PROXY + HISTORY))) == result,
                    "Recovered Service could not read all committed rows",
                )
                case["passed"] = True
                return result
        time.sleep(1.5)
    raise TimeoutError("Missing PostgreSQL recovery, API readiness or alert delivery evidence")


def main():
    guard()
    sha = os.environ["GITHUB_SHA"]
    run_id = os.environ["GITHUB_RUN_ID"]
    report = {"run_id": run_id, "sha": sha, "passed": False, "incidents": []}
    try:
        prior = json.loads(Path("reports/runs/incidents/incidents.json").read_text())
        require(
            prior["passed"] and prior["sha"] == sha and prior["run_id"] == run_id,
            "Current job must pass the API drills first",
        )
        api = report["api_baseline"] = inventory(sha)
        require(stable(api), "Expected two stable API pods")
        report["storage"] = storage()
        token = initialize()["RELEASE_TOKEN"]
        # A pinned API pod remains observable even when readiness removes Service endpoints.
        with (
            forward(NS, "pod/" + sorted(api["pods"])[0], 8080) as base,
            forward(NAMESPACE, "svc/observability-kube-prometh-prometheus", 9090) as prom,
            forward(NAMESPACE, "svc/observability-kube-prometh-alertmanager", 9093) as am,
        ):
            previous, report["initial_data"] = snapshot(base)
            for name in (CRASH, LOSS):
                case = {
                    "alert": name,
                    "target": POD,
                    "passed": False,
                    "timeline": [],
                    "deliveries": [],
                }
                report["incidents"].append(case)
                previous = exercise(report, case, base, prom, am, token, previous)
            final, report["final_data"] = snapshot(base)
            require(
                final == previous and len(final) == report["initial_data"]["count"] + 4,
                "Final journal verification failed",
            )
        report["passed"] = True
    except Exception as exc:
        report["failure"] = str(exc) if type(exc) is RuntimeError else type(exc).__name__
        raise
    finally:
        save(report)


if __name__ == "__main__":
    main()
