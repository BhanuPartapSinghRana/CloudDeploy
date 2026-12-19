"""Write a portable summary and the underlying kind monitoring evidence."""

import csv
import json
import os
from datetime import datetime
from pathlib import Path

OUTPUT = Path("reports/runs/monitoring")


def summary(report):
    state = "passed" if report["passed"] else "incomplete or failed"
    lines = [f"## CloudDeploy monitoring · {state}", "", f"Commit `{report['sha']}`", ""]
    if versions := report.get("versions"):
        lines += [
            f"Prometheus {versions['prometheus']} · Grafana {versions['grafana']} · Alertmanager {versions['alertmanager']}",
            "",
        ]
    if load := report.get("load"):
        lines += [
            f"{load['users']} clients sent {load['requests']:,} release reads in {load['duration_s']} s with {load['errors']} errors.",
            "",
        ]
    rows = [s for s in report["samples"] if s.get("phase") == "load"]
    if rows:
        lines += [
            f"### Prometheus during load · {len(rows)} observations",
            "",
            "| Metric | Peak | Valid samples |",
            "| --- | ---: | ---: |",
        ]
        for key, title in [
            ("rps", "Release reads/s"),
            ("p95_ms", "Server p95, ms"),
            ("errors_per_s", "API 5xx/s"),
            ("cpu_cores", "API CPU, cores"),
            ("memory_mib", "API working set, MiB"),
            ("up", "Healthy API targets"),
            ("available", "Available replicas"),
            ("hpa_desired", "Desired replicas"),
        ]:
            values = [s[key] for s in rows if s[key] is not None]
            peak = f"{max(values):.3f}" if values else "–"
            lines.append(f"| {title} | {peak} | {len(values)} |")
        lines += [
            "",
            "Rates and server p95 use 45-second windows. CPU and memory sum the API pods. The histogram estimates server latency. Client latency is measured separately in the performance report.",
            "",
        ]
    if panels := report.get("panels"):
        lines += [
            "### Grafana dashboard",
            "",
            f"Queried through Grafana at {report['panels_at']}.",
            "",
            "| Panel | Data series |",
            "| --- | ---: |",
        ]
        for panel in panels:
            lines.append(f"| {panel['title']} | {panel['series']} |")
    if baseline := report.get("baseline"):
        lines += ["", "### Alert verification", "", "Rule health at baseline", ""]
        for rule, health in sorted(baseline["rule_health"].items()):
            lines.append(f"- `{rule}` — {health}")
        lines += [
            "",
            "The CI-only rule evaluates every five seconds and fires after the successful release read rate exceeds 10/s for ten seconds. Only the local test receiver gets notifications.",
            "",
        ]
        for item in report.get("deliveries", []):
            lines.append(
                f"- **{item['status']}** at {item['at']} · fingerprint `{item['fingerprint']}`"
            )
    return "\n".join(lines) + "\n"


def save(report):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if load := report.get("load"):
        start = datetime.fromisoformat(load["started_at"])
        for sample in report["samples"]:
            seconds = (datetime.fromisoformat(sample["at"]) - start).total_seconds()
            sample["elapsed_s"] = round(seconds, 3)
            sample["phase"] = (
                "baseline"
                if seconds < 0
                else ("load" if seconds <= load["duration_s"] else "cooldown")
            )
    (OUTPUT / "monitoring.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    if rows := report["samples"]:
        fields = [field for field in rows[0] if field not in ("rule_health", "other_firing")]
        with (OUTPUT / "signals.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(
                stream, fieldnames=fields, extrasaction="ignore", lineterminator="\n"
            )
            writer.writeheader()
            writer.writerows(rows)
    markdown = summary(report)
    (OUTPUT / "monitoring.md").write_text(markdown, encoding="utf-8")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        stream.write(markdown)
