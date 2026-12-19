"""Export incident evidence without secrets or unfiltered Kubernetes objects."""

import csv
import json
import os
from datetime import datetime
from pathlib import Path

OUTPUT = Path("reports/runs/incidents")


def describe(incident):
    restart = incident["alert"] == "CloudDeployCIProcessRestart"
    title = "API process termination" if restart else "API pod loss"
    if "injected_at" not in incident:
        action = "The baseline check stopped the drill before any fault was requested."
    elif restart:
        action = "Requested SIGTERM for the API process. The kubelet must restart the container in the original pod."
    else:
        action = (
            "Requested normal deletion of one API pod. Its ReplicaSet must create a replacement."
        )
    lines = [
        f"### {title}",
        "",
        action,
        "",
        f"Target `{incident['target']}` · `{incident['alert']}`",
        "",
    ]
    rows = incident["timeline"]
    if not rows:
        return lines + ["No samples were collected.", ""]
    start = datetime.fromisoformat(incident["injected_at"])
    failures = sum(not row["service_ok"] for row in rows)
    lines += [
        f"Injection requested at {start.isoformat()}. The minimum ready count was {min(t['ready'] for t in rows)}. "
        f"{len(rows) - failures} of {len(rows)} sampled readiness and database checks succeeded.",
        "",
    ]
    milestones = []
    if "recovered_s" in incident:
        prior = incident["before"]["pods"]
        current = incident["after"]["pods"]
        pod = incident["target"]
        if restart:
            lines += [
                f"Pod UID stayed `{current[pod]['uid']}`. The restart count changed from {prior[pod]['restarts']} to {current[pod]['restarts']}. The container ID changed.",
                "",
            ]
        else:
            (replacement,) = set(current) - set(prior)
            lines += [
                f"The ReplicaSet replaced the target with `{replacement}` under a different UID.",
                "",
            ]
        milestones.append(
            (incident["recovered_s"], "Two available replicas and a successful Service check")
        )
    for state in ("pending", "firing"):
        first = next((r for r in rows if r["prometheus"] == state), None)
        if first:
            milestones.append((first["elapsed_s"], f"Prometheus first observed {state}"))
    for event in incident["deliveries"]:
        delta = (datetime.fromisoformat(event["at"]) - start).total_seconds()
        milestones.append(
            (delta, f"Webhook received **{event['status']}** · `{event['fingerprint']}`")
        )
    if incident["passed"]:
        milestones.append((rows[-1]["elapsed_s"], "Alert cleared and resolution confirmed"))
    lines += ["| Elapsed | Evidence |", "| ---: | --- |"]
    lines.extend(f"| {seconds:.2f} s | {text} |" for seconds, text in sorted(milestones))
    if incident["passed"]:
        lines += [
            "",
            "The final liveness and readiness responses matched the release SHA. The PostgreSQL release journal was unchanged.",
        ]
    return lines + [""]


def save(report):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    state = "passed" if report["passed"] else "failed or incomplete"
    lines = [
        f"## CloudDeploy incident drills · {state}",
        "",
        f"Run `{report['run_id']}` · commit `{report['sha']}`",
        "",
        "Times start at the fault request. Recovery is the first observation of the expected container or pod identity, two available replicas and a successful Service check. The CI alert rules use a 60-second lookback. A notification can arrive after recovery.",
        "",
    ]
    if hpa := report.get("incident_hpa"):
        lines += [
            f"After the scaling test returned to {hpa['min']} replicas, the job capped the temporary HPA at {hpa['max']} (previously {hpa['prior_max']}). This isolates automatic repair from scaling decisions.",
            "",
        ]
    (OUTPUT / "incidents.json").write_text(json.dumps(report, indent=2) + "\n")
    fields = [
        "alert",
        "target",
        "at",
        "elapsed_s",
        "ready",
        "available",
        "service_ok",
        "prometheus",
        "alertmanager",
    ]
    with (OUTPUT / "timeline.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for incident in report["incidents"]:
            lines.extend(describe(incident))
            for row in incident["timeline"]:
                writer.writerow(
                    dict(
                        row,
                        alert=incident["alert"],
                        target=incident["target"],
                        alertmanager=",".join(row["alertmanager"]),
                    )
                )
    lines += [
        "Samples cannot rule out brief interruptions between checks. The drills use a disposable kind cluster with internal notifications only.",
        "",
    ]
    markdown = "\n".join(lines)
    (OUTPUT / "incidents.md").write_text(markdown, encoding="utf-8")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        stream.write(markdown)
