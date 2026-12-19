"""Publish selected PostgreSQL evidence only. No connection strings or row contents."""

import csv
import json
import os
from datetime import datetime
from pathlib import Path

OUTPUT = Path("reports/runs/postgres")
FIELDS = [
    "alert",
    "at",
    "elapsed_s",
    "pod_uid",
    "db_ready",
    "restarts",
    "live_http",
    "ready_http",
    "journal_http",
    "prometheus",
    "alertmanager",
]


def describe(case):
    restart = case["alert"].endswith("Restart")
    title = "Immediate PostgreSQL shutdown" if restart else "StatefulSet pod deletion"
    lines = [f"### {title}", "", f"Rule `{case['alert']}` · Target `{case['target']}`", ""]
    if "injected_at" not in case:
        return lines + ["Preflight stopped before the fault was requested.", ""]
    samples = case["timeline"]
    start = datetime.fromisoformat(case["injected_at"])
    lines += [f"Fault requested at {start.isoformat()}.", ""]
    if samples:
        lines += ["| Probe | HTTP 200 | HTTP 503 | Other |", "| --- | ---: | ---: | ---: |"]
        for name, key in [
            ("Liveness", "live_http"),
            ("Readiness", "ready_http"),
            ("Release journal", "journal_http"),
        ]:
            codes = [s[key] for s in samples]
            other = len(codes) - codes.count(200) - codes.count(503)
            lines.append(f"| {name} | {codes.count(200)} | {codes.count(503)} | {other} |")
        lines.append("")
    events = []
    for state in ("pending", "firing"):
        first = next((s for s in samples if s["prometheus"] == state), None)
        if first:
            events.append((first["elapsed_s"], f"Prometheus first observed {state}"))
    if "recovered_s" in case:
        events.append(
            (case["recovered_s"], "Verified database recovery, storage and committed rows")
        )
        old, new = case["before"], case["after"]
        lines += [
            f"Pod UID `{old['uid']}` → `{new['uid']}`. Container restarts {old['restarts']} → {new['restarts']}.",
            "",
        ]
        if restart:
            lines += ["PostgreSQL logged automatic recovery on startup.", ""]
    for receipt in case["deliveries"]:
        elapsed = (datetime.fromisoformat(receipt["at"]) - start).total_seconds()
        events.append(
            (
                elapsed,
                f"Internal webhook received **{receipt['status']}** · `{receipt['fingerprint']}`",
            )
        )
    if events:
        lines += ["| Elapsed | Observation |", "| ---: | --- |"]
        lines += [f"| {seconds:.2f} s | {event} |" for seconds, event in sorted(events)]
        lines.append("")
    if "before_data" in case:
        lines += ["| Journal | Rows | SHA-256 of canonical rows |", "| --- | ---: | --- |"]
        for label, key in [
            ("Before fault", "before_data"),
            ("After recovery", "recovered_data"),
            ("After new write", "write_data"),
        ]:
            if key in case:
                item = case[key]
                lines.append(f"| {label} | {item['count']} | `{item['sha256']}` |")
        lines.append("")
    if case["passed"]:
        lines += [
            "The original PVC and database system identifier matched. The alert cleared, both API pods were healthy, and the Service returned the full journal including the new write.",
            "",
        ]
    return lines


def save(report):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "incidents.json").write_text(json.dumps(report, indent=2) + "\n")
    state = "passed" if report["passed"] else "failed or incomplete"
    lines = [
        f"## CloudDeploy PostgreSQL incidents · {state}",
        "",
        f"Run `{report['run_id']}` · commit `{report['sha']}`",
        "",
        "The drills ran sequentially on one disposable kind database. Elapsed time starts at each fault request. Probes used one API pod. Recovery requires a ready PostgreSQL container, the expected Kubernetes identity change, a restarted postmaster, the original volume and matching SQL and API reads.",
        "",
    ]
    if "failure" in report:
        lines += [f"Verification stopped. Reason — {report['failure']}", ""]
    with (OUTPUT / "timeline.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        for case in report["incidents"]:
            lines.extend(describe(case))
            for row in case["timeline"]:
                writer.writerow(
                    row | {"alert": case["alert"], "alertmanager": ",".join(row["alertmanager"])}
                )
    lines += [
        "A failed probe is a point observation. Sampling cannot measure exact downtime. The journal comparison covers every committed release field and excludes changing dashboard counters. Alerts use a 60-second lookback and only reach the in-cluster receiver.",
        "",
    ]
    body = "\n".join(lines)
    (OUTPUT / "incidents.md").write_text(body, encoding="utf-8")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        stream.write(body)
