import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path

import pytest
import yaml

from scripts import kind_pitr as drill
from scripts import pitr_report
from scripts import postgres_backup as db
from scripts import postgres_pitr as wal


@pytest.mark.parametrize("at, replay", [(1, 1), (3, 1), (2, 0), (2, 3)])
def test_reject_incorrect_recovery_window(at, replay):
    def instant(second):
        return f"2026-01-01T00:00:0{second}+00:00"

    with pytest.raises(RuntimeError):
        drill.check_boundary(
            {"committed_at": instant(1)}, instant(at), {"committed_at": instant(3)}, instant(replay)
        )


@pytest.mark.parametrize(
    "change",
    [
        {"samples": [[1, 12]]},
        {"releases": [{"id": 9}]},
        {"schema": {"indexes": []}},
        {"system_id": "different"},
        {"sequence": {"last_value": 6, "is_called": True}},
    ],
)
def test_reject_content_mismatches_even_with_same_counts(change):
    expected = {
        "system_id": "1",
        "server_version": "16",
        "schema": {},
        "releases": [{"id": 7}],
        "samples": [[1, 10]],
        "sequence": {"last_value": 7, "is_called": True},
    }
    with pytest.raises(RuntimeError):
        drill.check_state(expected, expected | change)


def test_refuse_missing_post_backup_wal(monkeypatch):
    initial = "0" * 24
    monkeypatch.setattr(db, "pg", lambda *_: initial.encode())
    with pytest.raises(RuntimeError, match="post-backup"):
        wal.archive_evidence({"start_segment": initial}, {"last_archived_wal": "1" * 24}, 1024)


def test_no_promotion_on_bad_replay(monkeypatch):
    called = []
    monkeypatch.setattr(wal, "start_replay", lambda t: called.append("start"))
    monkeypatch.setattr(
        wal, "wait_for_replay", lambda **kwargs: {"last_replay_at": "2026-01-01T00:00:03+00:00"}
    )
    monkeypatch.setattr(wal, "clone_sql", lambda s: called.append("promote"))
    monkeypatch.setattr(wal, "stop_replay", lambda: called.append("stop"))
    report = {
        "target_utc": "2026-01-01T00:00:02+00:00",
        "timeline": [],
        "included": {"committed_at": "2026-01-01T00:00:01+00:00"},
        "excluded": {"committed_at": "2026-01-01T00:00:03+00:00"},
    }
    with pytest.raises(RuntimeError, match="outside"):
        drill.replay(report, {})
    assert called == ["start", "stop"]


def test_partial_report_and_artifact_allowlist(monkeypatch, tmp_path):
    monkeypatch.setattr(pitr_report, "OUTPUT", tmp_path)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    report = dict(run_id="100", attempt="1", sha="test", passed=False, timeline=[])
    with pytest.raises(RuntimeError), drill.stage(report, "Replay"):
        raise RuntimeError("private SQL failure detail")
    pitr_report.save(report)
    assert not json.loads((tmp_path / "pitr.json").read_text())["passed"]
    summary = (tmp_path / "summary").read_text(encoding="utf-8")
    assert "Stopped during Replay" in summary and "private SQL" not in summary
    steps = yaml.safe_load(Path(".github/actions/kind/action.yml").read_text())["runs"]["steps"]
    files = next(
        s["with"]["path"] for s in steps if s.get("with", {}).get("name") == "kind-postgres-pitr"
    )
    assert set(files.split()) == {
        "reports/runs/pitr/" + name for name in ("pitr.md", "pitr.json", "timeline.csv")
    }


@pytest.fixture
def offline_primary(monkeypatch):
    if not os.getenv("TEST_DATABASE_URL"):
        pytest.skip("Use the Docker integration suite")
    # The test never opens TEST_DATABASE_URL. All physical files stay in this container.
    args = yaml.safe_load(Path("helm/clouddeploy/ci.yaml").read_text())["ciPostgresArgs"]
    container = subprocess.check_output(
        [
            "docker",
            "run",
            "--rm",
            "--detach",
            "--network",
            "none",
            "--user",
            "70:70",
            "--tmpfs",
            "/var/lib/postgresql/data:rw,uid=70,gid=70",
            "-e",
            "PGDATA=/var/lib/postgresql/data/pgdata",
            "-e",
            "POSTGRES_USER=clouddeploy",
            "-e",
            "POSTGRES_PASSWORD",
            "postgres:16-alpine",
            *args,
        ],
        env=os.environ | {"POSTGRES_PASSWORD": secrets.token_hex(32)},
        text=True,
    ).strip()
    assert re.fullmatch("[0-9a-f]{64}", container)

    def offline(*command, data=None):
        return subprocess.run(
            ["docker", "exec", "-i", container, *command],
            input=data,
            capture_output=True,
            check=True,
            timeout=45,
        ).stdout

    try:
        for _ in range(60):
            try:
                offline("pg_isready", "-h", "127.0.0.1", "-U", "clouddeploy")
                break
            except subprocess.CalledProcessError:
                time.sleep(0.5)
        else:
            raise TimeoutError("Disposable PostgreSQL did not start")
        monkeypatch.setattr(db, "pg", offline)
        db.sql(Path("app/schema.sql").read_text())
        db.sql("INSERT INTO samples VALUES (60, 100, 1, 0.000123)")
        yield
    finally:
        subprocess.run(["docker", "stop", "--timeout", "3", container], check=True, timeout=25)


@pytest.mark.integration
def test_real_wal_replay(offline_primary):
    status = wal.primary()
    backup = wal.base_backup()
    db.sql("""INSERT INTO releases (service,version,environment,status)
              VALUES ('postgres-drill','keep','development','success');
              INSERT INTO samples VALUES (61, 80, 0, 0.00005)""")
    target, expected = wal.target_snapshot()
    db.sql("""INSERT INTO releases (service,version,environment,status)
              VALUES ('postgres-drill','late','development','success');
              DELETE FROM samples""")
    keep, late = wal.commit_times(1, 2)
    report = dict(
        run_id="100",
        attempt="1",
        sha="test",
        passed=False,
        timeline=[],
        primary=status,
        base=backup,
        target_utc=target,
        included=keep,
        excluded=late,
        archive=wal.archive_markers(),
        expected=db.describe(expected),
    )
    drill.replay(report, expected)
    assert report["paused"]["paused"] and report["promoted"]["timeline"] > status["timeline"]
    assert len(report["segments"]) >= 2 and report["copy_write"]["count"] == 2
    assert report["recovered"]["samples"]["count"] == 2
    live = db.capture()
    assert not live["samples"] and live["releases"][0]["version"] == "late"
    report.update(passed=True, final=db.describe(live)["releases"])
    assert "Release 1 was present and release 2 was absent" in pitr_report.markdown(report)
