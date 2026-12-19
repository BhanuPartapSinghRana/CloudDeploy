"""Recover a separate, socket-only PostgreSQL instance to a measured UTC time."""

import json
import os
import time
from pathlib import Path

from scripts import postgres_backup as db
from scripts import postgres_pitr as wal
from scripts.cloud import initialize
from scripts.deploy import forward, read
from scripts.kind_backup import PRIOR, stage, verify_target
from scripts.kind_ci import NS, PROXY, K, require
from scripts.kind_incidents import guard, inventory, stable
from scripts.pitr_report import save
from scripts.postgres_data import HISTORY, canonical, commit_marker, snapshot

LOGICAL_REPORT = Path("reports/runs/backup/recovery.json")


def preflight(report):
    guard()
    incidents = json.loads(PRIOR.read_text())
    logical = json.loads(LOGICAL_REPORT.read_text())
    for prior in (incidents, logical):
        require(
            prior["passed"]
            and prior["run_id"] == report["run_id"]
            and prior["sha"] == report["sha"],
            "Expected successful reports from this run",
        )
    require(logical["attempt"] == report["attempt"], "Mismatched logical restore attempt")
    verify_target(incidents)
    require(stable(inventory(report["sha"])), "Expected two ready API replicas")
    status = wal.primary()
    with forward(NS) as base:
        rows, initial = snapshot(base)
    require(
        status["system_id"] == initial["database_id"]
        and all(logical["after_write"][key] == value for key, value in initial.items()),
        "Primary changed since logical recovery",
    )
    report.update(primary=status, initial=initial)
    return incidents, rows


def check_boundary(keep, target, late, replay=None):
    first, at, last = map(wal.timestamp, (keep["committed_at"], target, late["committed_at"]))
    require(first < at < last, "Target must be strictly between two confirmed commits")
    if replay is not None:
        require(
            first <= wal.timestamp(replay) <= at, "Replay stopped outside the requested interval"
        )


def check_state(expected, actual):
    for key in ("system_id", "server_version", "schema", "releases", "samples"):
        require(expected[key] == actual[key], f"Point-in-time recovery mismatch in {key}")
    # A physical replay may advance the sequence past cached values. Never rewind it.
    seq = actual["sequence"]
    require(
        seq["is_called"]
        and seq["last_value"] >= expected["sequence"]["last_value"] >= actual["releases"][0]["id"],
        "Recovered sequence risks a duplicate ID",
    )


def write_markers(report, rows):
    prefix = f"pitr-{report['run_id']}-{report['attempt']}"
    token = initialize()["RELEASE_TOKEN"]
    with forward(NS) as base:
        kept, first = commit_marker(base, token, prefix + "-keep", rows)
        target, expected = wal.target_snapshot()
        require(
            expected["releases"] == kept
            and expected["samples"]
            and expected["system_id"] == report["primary"]["system_id"],
            "Target snapshot does not match the API journal",
        )
        latest, second = commit_marker(base, token, prefix + "-late", kept)
    keep, late = wal.commit_times(first["marker_id"], second["marker_id"])
    check_boundary(keep, target, late)
    report.update(
        included=keep,
        target_utc=target,
        excluded=late,
        expected=db.describe(expected),
        live_after_commits={"count": second["count"], "sha256": second["sha256"]},
    )
    return expected, latest


def replay(report, expected):
    with stage(report, "Start isolated recovery"):
        start = time.monotonic()
        wal.start_replay(report["target_utc"])
    try:
        with stage(report, "Confirm target pause and WAL reads"):
            paused = report["paused"] = wal.wait_for_replay(paused=True)
            check_boundary(
                report["included"],
                report["target_utc"],
                report["excluded"],
                paused["last_replay_at"],
            )
            report["segments"] = wal.archive_evidence(
                report["base"], report["archive"], report["primary"]["segment_bytes"]
            )
            require(
                paused["timeline"] == report["primary"]["timeline"], "Unexpected source timeline"
            )
        with stage(report, "Compare target contents"):
            restored = wal.clone_state()
            report["recovered"] = db.describe(restored)
            check_state(expected, restored)
            report["verified_s"] = round(time.monotonic() - start, 4)
        with stage(report, "Promote and verify a write"):
            wal.clone_sql("SELECT pg_wal_replay_resume()")
            promoted = report["promoted"] = wal.wait_for_replay(paused=False)
            require(promoted["timeline"] > paused["timeline"], "No new recovery timeline")
            db.require_match(restored, wal.clone_state())
            report["copy_write"] = wal.prove_write(restored)
            report["writable_s"] = round(time.monotonic() - start, 4)
    finally:
        with stage(report, "Stop recovery copy"):
            wal.stop_replay()


def exercise(report):
    with stage(report, "Verify cluster and primary"):
        incidents, rows = preflight(report)
    with stage(report, "Take and verify physical backup"):
        report["base"] = wal.base_backup()
    with stage(report, "Commit markers around UTC target"):
        expected, latest = write_markers(report, rows)
    with stage(report, "Switch WAL and verify archive"):
        report["archive"] = wal.archive_markers()
        verify_target(incidents)
    replay(report, expected)
    with stage(report, "Verify original Service and journal"):
        verify_target(incidents)
        require(
            wal.primary() == report["primary"] and stable(inventory(report["sha"])),
            "Original database or API changed",
        )
        ready = json.loads(read(*K, "get", "--raw", PROXY + "/readyz"))
        require(
            ready["status"] == "ready" and ready["version"] == report["sha"],
            "Original Service not ready",
        )
        require(
            canonical(json.loads(read(*K, "get", "--raw", PROXY + HISTORY))) == latest,
            "Original Service journal changed",
        )
        with forward(NS) as base:
            current, final = snapshot(base)
        require(current == latest, "Recovery copy write affected the primary")
        report.update(final=final, ready=ready)
    report["passed"] = True


def main():
    report = {
        "drill": "PITR",
        "run_id": os.environ["GITHUB_RUN_ID"],
        "attempt": os.environ["GITHUB_RUN_ATTEMPT"],
        "sha": os.environ["GITHUB_SHA"],
        "passed": False,
        "timeline": [],
    }
    try:
        exercise(report)
    except Exception as exc:
        report["failure"] = type(exc).__name__
        raise
    finally:
        save(report)


if __name__ == "__main__":
    main()
