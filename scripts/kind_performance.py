"""Verify CPU-driven scaling and traffic on a disposable, hosted kind cluster."""

import csv
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path

from scripts.deploy import read, run
from scripts.kind_ci import NS, PROXY, K, guard_hosted_kind, require
from scripts.load import KIND_URL

OUTPUT = Path("reports/runs/performance")
CLIENT = "clouddeploy-load"


def resource(kind, name="clouddeploy"):
    return json.loads(read(*K, "get", kind, name, "-o", "json"))


def cpu_percent(status):
    # The HPA API can explicitly return null until the first metrics scrape.
    for metric in status.get("currentMetrics") or []:
        cpu = metric.get("resource") or {}
        if cpu.get("name") == "cpu":
            return (cpu.get("current") or {}).get("averageUtilization")
    return None


def observe(report, phase):
    hpa = resource("hpa").get("status") or {}
    deployment = resource("deployment")
    status = deployment["status"]
    sample = {
        "at": datetime.now(UTC).isoformat(),
        "phase": phase,
        "cpu_percent": cpu_percent(hpa),
        "desired": hpa.get("desiredReplicas"),
        "replicas": deployment["spec"]["replicas"],
        "ready": status.get("readyReplicas", 0),
        "available": status.get("availableReplicas", 0),
        "active": any(
            c["type"] == "ScalingActive" and c["status"] == "True"
            for c in hpa.get("conditions") or []
        ),
    }
    report["samples"].append(sample)
    print(sample, flush=True)
    return sample


def idle(sample, config):
    return (
        sample["active"]
        and sample["cpu_percent"] is not None
        and sample["cpu_percent"] <= config["target"]
        and all(sample[k] == config["min"] for k in ("desired", "replicas", "ready", "available"))
    )


def await_idle(report, phase):
    deadline = time.monotonic() + 150
    stable = 0
    while time.monotonic() < deadline:
        sample = observe(report, phase)
        stable = stable + 1 if idle(sample, report["hpa"]) else 0
        if stable >= 2:
            return
        time.sleep(5)
    raise TimeoutError(f"HPA did not settle during {phase}")


def release_reads(metrics):
    for line in metrics.splitlines():
        if line.startswith("clouddeploy_http_requests_total{") and all(
            label in line for label in ('method="GET"', 'route="/api/releases"', 'status="200"')
        ):
            return int(float(line.split()[1]))
    return 0


def pod_counters():
    pods = json.loads(
        read(*K, "get", "pods", "-l", "app.kubernetes.io/name=clouddeploy", "-o", "json")
    )
    counts = {}
    for pod in pods["items"]:
        if pod["metadata"].get("deletionTimestamp") or not any(
            c["type"] == "Ready" and c["status"] == "True"
            for c in pod["status"].get("conditions", [])
        ):
            continue
        name = pod["metadata"]["name"]
        path = f"/api/v1/namespaces/{NS}/pods/{name}:8080/proxy/metrics"
        counts[name] = release_reads(read(*K, "get", "--raw", path))
    return counts


def exercise(report):
    run(*K, "create", "configmap", CLIENT, "--from-file=scripts/load.py")
    manifest = read(
        "kubectl",
        "set",
        "image",
        "--local",
        "-f",
        "ci/load-pod.yaml",
        "client=clouddeploy:" + report["sha"],
        "-o",
        "yaml",
    )
    run(*K, "create", "-f", "-", input=manifest)
    deadline = time.monotonic() + 155
    while time.monotonic() < deadline:
        state = resource("pod", CLIENT)["status"]["phase"]
        if state in {"Failed", "Succeeded"}:
            report["load"] = json.loads(read(*K, "logs", CLIENT))
            require(state == "Succeeded", "Load client failed. Check request errors.")
            return
        if state == "Running":
            observe(report, "load")
        time.sleep(4)
    raise TimeoutError("Load client did not finish")


def verify(report):
    config, samples, load = report["hpa"], report["samples"], report["load"]
    floor = config["min"]
    require(
        load["url"] == KIND_URL
        and load["requests"] > 0
        and load["errors"] == 0
        and load["status"].get("200") == load["requests"],
        "Missing or failed Service requests",
    )
    baseline = [s for s in samples if s["phase"] == "baseline"]
    require(
        len(baseline) >= 2 and all(idle(s, config) for s in baseline[-2:]), "Invalid CPU baseline"
    )
    pressure = False
    scaled = False
    for sample in samples:
        if sample["phase"] != "load":
            continue
        pressure |= (
            sample["active"]
            and (sample["cpu_percent"] or 0) > config["target"]
            and (sample["desired"] or 0) > floor
        )
        scaled |= pressure and sample["ready"] > floor and sample["available"] > floor
    require(scaled, "Missing CPU pressure, HPA scale-out decision or extra available replicas")
    require(samples[-1]["phase"] == "cooldown" and idle(samples[-1], config), "Missing scale-in")
    require(
        any(count for name, count in report["after"].items() if name not in report["before"]),
        "No successful release reads on new pods",
    )
    require(
        sum(report["after"].values()) - sum(report["before"].values()) == load["requests"],
        "Client and application request counts differ",
    )


def benchmark(report):
    spec = resource("hpa")["spec"]
    config = report["hpa"] = {
        "min": spec["minReplicas"],
        "max": spec["maxReplicas"],
        "target": spec["metrics"][0]["resource"]["target"]["averageUtilization"],
        "stabilization_s": spec["behavior"]["scaleDown"]["stabilizationWindowSeconds"],
        "cpu_request": resource("deployment")["spec"]["template"]["spec"]["containers"][0][
            "resources"
        ]["requests"]["cpu"],
    }
    require(
        spec["scaleTargetRef"]["name"] == "clouddeploy"
        and spec["metrics"][0]["resource"]["name"] == "cpu"
        and config["max"] > config["min"],
        "Expected CPU HPA targeting CloudDeploy",
    )
    await_idle(report, "baseline")
    report["before"] = pod_counters()
    require(len(report["before"]) == config["min"], "Baseline pods changed before the test")
    exercise(report)
    report["after"] = pod_counters()
    await_idle(report, "cooldown")
    events = json.loads(read(*K, "get", "events", "-o", "json"))["items"]
    report["rescale_events"] = [
        {
            "at": e.get("lastTimestamp") or e["metadata"]["creationTimestamp"],
            "message": e["message"],
        }
        for e in events
        if e["reason"] == "SuccessfulRescale" and e["involvedObject"]["name"] == "clouddeploy"
    ]
    ready = json.loads(read(*K, "get", "--raw", PROXY + "/readyz"))
    require(
        ready["version"] == report["sha"] and ready["status"] == "ready",
        "Wrong version after scale-in",
    )
    report["recovered"] = ready
    verify(report)


def summary(report):
    state = "passed" if report["passed"] else "incomplete or failed"
    lines = [f"## CloudDeploy kind performance · {state}", "", f"Commit `{report['sha']}`", ""]
    if load := report.get("load"):
        ms = load["latency_ms"]
        lines += [
            f"{load['users']} concurrent clients read `GET /api/releases` through the development Service for {load['duration_s']} s.",
            "",
            "| Requests | Errors | Requests/s | Mean ms | p50 ms | p95 ms | p99 ms | Max ms |",
            "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            f"| {load['requests']:,} | {load['errors']} | {load['requests_per_second']} | {ms['mean']} | {ms['p50']} | {ms['p95']} | {ms['p99']} | {ms['p100']} |",
            "",
            "### Load by request start time",
            "",
            "| Seconds | Requests | Errors | p95 ms |",
            "| ---: | ---: | ---: | ---: |",
        ]
        for window in load["intervals"]:
            start = window["start_s"]
            p95 = (window["latency_ms"] or {}).get("p95", "–")
            lines.append(
                f"| {start}–{start + 10} | {window['requests']:,} | {window['errors']} | {p95} |"
            )
    if samples := report["samples"]:
        cfg = report["hpa"]
        lines += [
            "",
            "### HPA observations",
            "",
            f"CPU target {cfg['target']}% of a {cfg['cpu_request']} request per pod. Range {cfg['min']}–{cfg['max']} replicas. Scale-down stabilization {cfg['stabilization_s']} s.",
            "",
            "| Phase | Samples | Peak CPU % | Peak desired | Ready range | Final ready |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for phase in ("baseline", "load", "cooldown"):
            rows = [s for s in samples if s["phase"] == phase]
            if rows:
                cpu = max(
                    (s["cpu_percent"] for s in rows if s["cpu_percent"] is not None), default="–"
                )
                desired = max((s["desired"] for s in rows if s["desired"] is not None), default="–")
                ready = [s["ready"] for s in rows]
                lines.append(
                    f"| {phase} | {len(rows)} | {cpu} | {desired} | {min(ready)}–{max(ready)} | {ready[-1]} |"
                )
    if "after" in report:
        lines += [
            "",
            "### Successful reads per API pod",
            "",
            "| Pod | Present at baseline | HTTP 200 |",
            "| --- | --- | ---: |",
        ]
        for pod, total in sorted(report["after"].items()):
            old = pod in report["before"]
            count = total - report["before"].get(pod, 0)
            lines.append(f"| `{pod}` | {'Yes' if old else 'No'} | {count:,} |")
    lines += [
        "",
        "Client times include the response body. Connections renew every ten requests. These results cover one disposable kind node on a shared runner.",
        "",
    ]
    return "\n".join(lines)


def main():
    guard_hosted_kind()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    report = {"sha": os.environ["GITHUB_SHA"], "passed": False, "samples": []}
    try:
        benchmark(report)
        report["passed"] = True
    finally:
        (OUTPUT / "performance.json").write_text(json.dumps(report, indent=2) + "\n")
        if rows := report["samples"]:
            with (OUTPUT / "autoscaling.csv").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
        markdown = summary(report)
        (OUTPUT / "performance.md").write_text(markdown, encoding="utf-8")
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
            stream.write(markdown)


if __name__ == "__main__":
    main()
