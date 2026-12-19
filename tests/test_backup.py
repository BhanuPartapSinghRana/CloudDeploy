import hashlib
import json
import os
import re
import secrets
import subprocess
import time
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from scripts import backup_report
from scripts import kind_backup as drill
from scripts import postgres_backup as db

MARKER = "backup-100-1"


def sample():
    return {
        "system_id": "300",
        "server_version": "16",
        "releases": [{"version": MARKER, "id": 4}],
        "samples": [[1, 10, 2, "00"]],
        "schema": {"columns": ["id"]},
        "sequence": {"last_value": 4, "is_called": True},
    }


@pytest.mark.parametrize("key", ["releases", "samples", "schema", "sequence", "system_id"])
def test_refuse_trial_mismatch_even_if_counts_agree(monkeypatch, key):
    src = sample()
    altered = deepcopy(src)
    altered[key] = {
        "releases": [{"version": MARKER, "id": 3}],
        "samples": [[1, 10, 2, "01"]],
        "schema": {"columns": ["changed"]},
        "sequence": {"last_value": 3, "is_called": True},
        "system_id": "another",
    }[key]
    execute = Mock()
    monkeypatch.setattr(db, "sql", execute)
    monkeypatch.setattr(drill, "verify_target", Mock())
    buf = b"abc"
    with pytest.raises(RuntimeError, match="Restore mismatch"):
        drill.simulate_loss(
            {}, src, altered, buf, {"bytes": 3, "sha256": hashlib.sha256(buf).hexdigest()}, MARKER
        )
    execute.assert_not_called()


@pytest.mark.parametrize("block", ["target", "archive", "writers", "drift", "marker"])
def test_loss_requires_all_guards(monkeypatch, block):
    src = sample()
    data = b"verified"
    info = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    execute = Mock()
    monkeypatch.setattr(db, "sql", execute)
    monkeypatch.setattr(
        drill,
        "verify_target",
        Mock(side_effect=RuntimeError("target") if block == "target" else None),
    )
    monkeypatch.setattr(drill, "paused", lambda: block != "writers")
    monkeypatch.setattr(db, "capture", lambda: src if block != "drift" else src | {"samples": []})
    with pytest.raises(RuntimeError):
        drill.simulate_loss(
            {},
            src,
            src,
            b"corrupted" if block == "archive" else data,
            info,
            "backup-5-1" if block == "marker" else MARKER,
        )
    execute.assert_not_called()


def test_custom_format_binary_transport(monkeypatch):
    payload = b"PGDMP\x00\r\n\xff"
    process = Mock(return_value=subprocess.CompletedProcess([], 0, payload, b""))
    monkeypatch.setattr(subprocess, "run", process)
    buf, info = db.backup()
    assert buf == payload and info["bytes"] == len(payload)
    db.restore(buf, info, trial=False)
    args = process.call_args.args[0]
    assert "-i" in args and "--single-transaction" in args and "--data-only" in args
    assert process.call_args.kwargs["input"] == payload
    with pytest.raises(RuntimeError, match="digest"):
        db.restore(buf[:-1], info, trial=False)
    assert process.call_count == 2


def test_report_and_workflow_omit_dump(tmp_path, monkeypatch):
    monkeypatch.setattr(backup_report, "OUTPUT", tmp_path)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    report = dict(run_id="1", attempt="1", sha="test", timeline=[], passed=False)
    with pytest.raises(RuntimeError), drill.stage(report, "Rehearsal"):
        raise RuntimeError("sensitive error detail")
    report["failure"] = "RuntimeError"
    backup_report.save(report)
    assert not json.loads((tmp_path / "recovery.json").read_text())["timeline"][0]["passed"]
    assert "sensitive error" not in (tmp_path / "summary").read_text(encoding="utf-8")
    steps = yaml.safe_load(Path(".github/actions/kind/action.yml").read_text())["runs"]["steps"]
    files = next(
        s["with"]["path"]
        for s in steps
        if s.get("with", {}).get("name") == "kind-postgres-recovery"
    )
    assert set(files.split()) == {
        "reports/runs/backup/" + f for f in ("recovery.md", "recovery.json", "timeline.csv")
    }


@pytest.mark.integration
def test_restore_real_archive_in_disposable_postgres(monkeypatch):
    # Run only alongside the project's explicit Docker integration suite. The
    # drill gets its own offline container and never connects to TEST_DATABASE_URL.
    if not os.getenv("TEST_DATABASE_URL"):
        pytest.skip("Use the Docker integration suite")
    container = subprocess.check_output(
        [
            "docker",
            "run",
            "--rm",
            "--detach",
            "--network",
            "none",
            "--tmpfs",
            "/var/lib/postgresql/data:rw",
            "-e",
            "POSTGRES_USER=clouddeploy",
            "-e",
            "POSTGRES_PASSWORD",
            "postgres:16-alpine",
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
            timeout=25,
        ).stdout

    try:
        for _ in range(60):
            try:
                offline("pg_isready", "-h", "127.0.0.1", "-U", "clouddeploy")
                break
            except subprocess.CalledProcessError:
                time.sleep(0.5)
        else:
            pytest.fail("Offline PostgreSQL did not start")
        monkeypatch.setattr(db, "pg", offline)
        db.sql(Path("app/schema.sql").read_text())
        db.sql("""INSERT INTO releases (service,version,environment,status)
                   VALUES ('postgres-drill','backup-100-1','development','success');
                   INSERT INTO samples VALUES (60,50,1,0.00123),(65,20,0,0.00007);""")
        source = db.capture()
        archive, info = db.backup()
        trial = db.trial_restore(archive, info)
        db.require_match(source, trial)
        with pytest.raises(subprocess.CalledProcessError):
            db.sql(db.loss_statement(source | {"system_id": "0"}, MARKER))
        db.require_match(source, db.capture())
        db.sql(db.loss_statement(source, MARKER))
        db.require_empty(source, db.capture())
        db.restore(archive, info, trial=False)
        db.require_match(source, db.capture())
        assert (
            db.sql("""INSERT INTO releases (service,version,environment,status)
                         VALUES ('postgres-drill','after','development','success')
                         RETURNING id""").strip()
            == b"2"
        )
    finally:
        subprocess.run(["docker", "stop", "--time", "3", container], check=True, timeout=25)
