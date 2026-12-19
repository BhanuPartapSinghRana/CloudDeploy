"""Save recovery measurements and fingerprints without exporting the database archive."""

import csv
import json
import os
from pathlib import Path

OUTPUT = Path("reports/runs/backup")
STATES = [
    ("source", "Source"),
    ("trial", "Full test restore"),
    ("empty", "After committed loss"),
    ("restored", "Restored application"),
]


def markdown(report):
    outcome = "passed" if report["passed"] else "failed or incomplete"
    lines = [
        f"## CloudDeploy PostgreSQL backup and restore · {outcome}",
        "",
        f"Run `{report['run_id']}` · attempt {report['attempt']} · commit `{report['sha']}`",
        "",
    ]
    if archive := report.get("archive"):
        lines += [
            f"Custom-format archive, {archive['bytes']:,} bytes. SHA-256 `{archive['sha256']}`.",
            "",
            "The runner held the archive in memory. Only measurements and fingerprints are retained.",
            "",
        ]
    if "source" in report:
        lines += [
            "| Checkpoint | Releases | Samples | Sequence value | Sequence called |",
            "| --- | ---: | ---: | ---: | --- |",
        ]
        for key, title in STATES:
            if key in report:
                state = report[key]
                seq = state["sequence"]
                lines.append(
                    f"| {title} | {state['releases']['count']} | {state['samples']['count']} | {seq['last_value']} | {seq['is_called']} |"
                )
        lines.append("")
    if report["passed"]:
        state = report["source"]
        post = report["after_write"]
        lines += [
            "The full restore to a clean database and the in-place data restore both matched the source. All release fields, sample values, column definitions, indexes, constraints and sequence state were compared before the API resumed.",
            "",
            f"- Release SHA-256 `{state['releases']['sha256']}`",
            f"- Sample SHA-256 `{state['samples']['sha256']}`",
            f"- Schema SHA-256 `{state['schema_sha256']}`",
            "",
            f"From the committed loss, database verification took **{report['loss_to_verified_s']:.3f} s** and Service verification took **{report['loss_to_service_s']:.3f} s**. The maintenance interval from the pause request through successful Service reads was **{report['maintenance_s']:.3f} s**.",
            "",
            f"Both API replicas returned. The Service served the original journal. An authenticated write created release {post['marker_id']} and SQL and FastAPI agreed on all {post['count']} rows.",
            "",
        ]
    elif report.get("failure"):
        lines += [
            f"Verification stopped during {report['timeline'][-1]['phase']} ({report['failure']}).",
            "",
        ]
    lines += ["| Phase | Elapsed | Result |", "| --- | ---: | --- |"]
    for event in report["timeline"]:
        result = "passed" if event["passed"] else "failed"
        lines.append(f"| {event['phase']} | {event['seconds']:.4f} s | {result} |")
    lines += [
        "",
        "This is an offline logical recovery drill in temporary kind. Timings include command transport and validation. They do not establish a production recovery objective.",
        "",
    ]
    return "\n".join(lines)


def save(report):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "recovery.json").write_text(json.dumps(report, indent=2) + "\n")
    with (OUTPUT / "timeline.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=["phase", "started_at", "ended_at", "seconds", "passed"],
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(report["timeline"])
    body = markdown(report)
    (OUTPUT / "recovery.md").write_text(body, encoding="utf-8")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        stream.write(body)
