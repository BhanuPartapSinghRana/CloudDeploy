"""Publish only PITR measurements, identities and hashes. Never copy the data directory."""

import csv
import json
import os
from pathlib import Path

OUTPUT = Path("reports/runs/pitr")


def markdown(report):
    result = "passed" if report["passed"] else "failed or incomplete"
    lines = [
        f"## PostgreSQL point-in-time recovery · {result}",
        "",
        f"Run `{report['run_id']}` · attempt {report['attempt']} · commit `{report['sha']}`",
        "",
    ]
    if base := report.get("base"):
        lines += [
            f"Verified a {base['bytes']:,}-byte physical backup containing {base['files']:,} manifest entries and no bundled WAL.",
            "",
            f"Manifest SHA-256 `{base['manifest_sha256']}`",
            "",
        ]
    if "target_utc" in report:
        first, last = report["included"], report["excluded"]
        lines += [
            "| PostgreSQL event | Time in UTC |",
            "| --- | --- |",
            f"| Release {first['id']} committed | `{first['committed_at']}` |",
            f"| Recovery target | **`{report['target_utc']}`** |",
            f"| Release {last['id']} committed | `{last['committed_at']}` |",
            "",
        ]
    if report["passed"]:
        expected, actual = report["expected"], report["recovered"]
        lines += [
            f"PostgreSQL paused at LSN `{report['paused']['replay_lsn']}`. The last replayed transaction timestamp was `{report['paused']['last_replay_at']}`.",
            "",
            f"Release {first['id']} was present and release {last['id']} was absent. All release fields, dashboard samples and schema checks matched.",
            "",
            "| Data | Target | Recovered | SHA-256 of both |",
            "| --- | ---: | ---: | --- |",
        ]
        for key in ("releases", "samples"):
            lines.append(
                f"| {key} | {expected[key]['count']} | {actual[key]['count']} | `{actual[key]['sha256']}` |"
            )
        lines += [
            "",
            f"Schema SHA-256 `{actual['schema_sha256']}`",
            "",
            f"The release sequence was {expected['sequence']['last_value']} at the target and {actual['sequence']['last_value']} after replay. Physical recovery can skip unused sequence values.",
            "",
            f"Promotion advanced timeline {report['paused']['timeline']} to {report['promoted']['timeline']}. The isolated copy accepted release {report['copy_write']['id']}. The original Service remained on the source and returned its own {report['final']['count']} releases, including the later commit.",
            "",
            f"From the start of copying the base backup, verification took **{report['verified_s']:.4f} s** and the first verified write took **{report['writable_s']:.4f} s**.",
            "",
            "| Archived WAL read by PostgreSQL | Bytes | SHA-256 |",
            "| --- | ---: | --- |",
        ]
        for item in report["segments"]:
            lines.append(f"| `{item['name']}` | {item['bytes']:,} | `{item['sha256']}` |")
        lines.append("")
    else:
        failed = next((e["phase"] for e in report["timeline"] if not e["passed"]), "startup")
        lines += [f"Stopped during {failed} ({report.get('failure', 'incomplete')}).", ""]
    lines += ["| Phase | Elapsed | Result |", "| --- | ---: | --- |"]
    for event in report["timeline"]:
        status = "passed" if event["passed"] else "failed"
        lines.append(f"| {event['phase']} | {event['seconds']:.4f} s | {status} |")
    lines += [
        "",
        "The temporary kind pod hosted both servers. The copy accepted only local socket connections. The test did not redirect application traffic or measure production downtime. Physical files were excluded from the reports.",
        "",
    ]
    return "\n".join(lines)


def save(report):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "pitr.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    with (OUTPUT / "timeline.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=["phase", "started_at", "ended_at", "seconds", "passed"],
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(report["timeline"])
    body = markdown(report)
    (OUTPUT / "pitr.md").write_text(body, encoding="utf-8")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        summary.write(body)
