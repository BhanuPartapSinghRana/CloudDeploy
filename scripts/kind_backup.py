"""Rehearse logical backup and data recovery on the workflow-owned kind cluster only."""

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

from scripts import postgres_backup as db
from scripts.backup_report import save
from scripts.cloud import initialize
from scripts.deploy import forward, get, read, run
from scripts.kind_ci import NS, PROXY, K, require
from scripts.kind_incidents import guard, inventory, stable
from scripts.kind_monitoring import now
from scripts.kind_postgres import database_pod, storage
from scripts.postgres_data import HISTORY, canonical, commit_marker, snapshot

PRIOR = Path("reports/runs/postgres/incidents.json")
APP = "deployment/clouddeploy"


@contextmanager
def stage(report, name):
    event = {"phase": name, "started_at": now(), "passed": False}
    report["timeline"].append(event)
    start = time.monotonic()
    try:
        yield
        event["passed"] = True
    finally:
        event.update(seconds=round(time.monotonic() - start, 4), ended_at=now())
        print(report.get("drill", "Backup drill"), event, flush=True)


def verify_target(prior):
    guard()
    disk = storage()
    require(
        disk == prior["storage"] and database_pod(disk["owner"]) == prior["incidents"][-1]["after"],
        "Database pod, owner or persistent storage changed",
    )


def preflight(report):
    guard()
    prior = json.loads(PRIOR.read_text())
    require(
        prior["passed"]
        and prior["run_id"] == report["run_id"]
        and prior["sha"] == report["sha"]
        and len(prior["incidents"]) == 2
        and all(c["passed"] for c in prior["incidents"]),
        "A passing PostgreSQL incident report from this job is required",
    )
    verify_target(prior)
    api = inventory(report["sha"])
    require(stable(api) and api == prior["api_baseline"], "Expected the two verified API pods")
    return prior


def paused():
    # Include terminating pods. Their shutdown hooks can still write dashboard samples.
    replicas = read(*K, "get", APP, "-o", "jsonpath={.spec.replicas}")
    pods = read(*K, "get", "pods", "-l", "app.kubernetes.io/instance=clouddeploy", "-o", "name")
    return replicas == "0" and not pods


def pause():
    run(*K, "scale", APP, "--current-replicas=2", "--replicas=0")
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if paused():
            return
        time.sleep(1)
    raise TimeoutError("API writers are still active")


def resume(sha):
    guard()
    run(*K, "scale", APP, "--current-replicas=0", "--replicas=2")
    run("kubectl", "-n", NS, "rollout", "status", APP, "--timeout=90s")
    require(stable(inventory(sha)), "Two API replicas did not return")


def simulate_loss(prior, source, trial, archive, metadata, marker):
    # Never allow a corrupt archive, failed rehearsal, active writers or changed
    # source to reach the one destructive operation in this workflow.
    verify_target(prior)
    db.check_archive(archive, metadata)
    db.require_match(source, trial)
    require(paused(), "Writers resumed before the loss simulation")
    db.require_match(source, db.capture())
    db.sql(db.loss_statement(source, marker))


def exercise(report):
    marker = f"backup-{report['run_id']}-{report['attempt']}"
    with stage(report, "Preflight and marker"):
        prior = preflight(report)
        token = initialize()["RELEASE_TOKEN"]
        with forward(NS) as base:
            rows, initial = snapshot(base)
            require(initial == prior["final_data"], "Journal differs from the preceding drill")
            rows, before = commit_marker(base, token, marker, rows)
        report.update(initial=initial, before_write=before)
    with stage(report, "Pause API writers"):
        verify_target(prior)
        maintenance = time.monotonic()
        pause()
    with stage(report, "Capture baseline"):
        source = db.capture()
        require(
            source["releases"] == rows
            and source["system_id"] == initial["database_id"]
            and source["samples"],
            "Expected the current database, journal and dashboard samples",
        )
        report["source"] = db.describe(source)
    with stage(report, "Create backup"):
        archive, metadata = db.backup()
        report["archive"] = metadata
    with stage(report, "Rehearse full restore"):
        verify_target(prior)
        trial = db.trial_restore(archive, metadata)
        report["trial"] = db.describe(trial)
        db.require_match(source, trial)
    with stage(report, "Commit simulated loss"):
        simulate_loss(prior, source, trial, archive, metadata, marker)
    loss = time.monotonic()
    with stage(report, "Verify empty tables"):
        damaged = db.capture()
        report["empty"] = db.describe(damaged)
        db.require_empty(source, damaged)
    with stage(report, "Restore application data"):
        verify_target(prior)
        require(paused(), "Writers active during restore")
        db.restore(archive, metadata, trial=False)
    with stage(report, "Compare restored database"):
        restored = db.capture()
        report["restored"] = db.describe(restored)
        db.require_match(source, restored)
        report["loss_to_verified_s"] = round(time.monotonic() - loss, 4)
    with stage(report, "Resume API replicas"):
        resume(report["sha"])
    with stage(report, "Verify Service reads"):
        ready = json.loads(read(*K, "get", "--raw", PROXY + "/readyz"))
        live = json.loads(read(*K, "get", "--raw", PROXY + "/healthz"))
        require(
            ready == {"status": "ready", "environment": "development", "version": report["sha"]}
            and live == {"status": "ok", "version": report["sha"]},
            "API probes differ",
        )
        require(
            canonical(json.loads(read(*K, "get", "--raw", PROXY + HISTORY))) == rows,
            "Service journal differs after recovery",
        )
        report.update(
            ready=ready,
            live=live,
            available=2,
            maintenance_s=round(time.monotonic() - maintenance, 4),
            loss_to_service_s=round(time.monotonic() - loss, 4),
        )
    with stage(report, "Commit and read new release"):
        with forward(NS) as base:
            final, after = commit_marker(base, token, marker + "-restored", rows)
            require(
                after["marker_id"] == source["sequence"]["last_value"] + 1,
                "Sequence did not advance from its backed-up value",
            )
            require(canonical(get(base + HISTORY)) == final, "Read after write failed")
        verify_target(prior)
        report["after_write"] = after
    report["passed"] = True


def main():
    report = {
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
