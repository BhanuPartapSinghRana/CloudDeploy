import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from scripts import kind_incidents, postgres_data, postgres_report
from scripts import kind_postgres as pg
from scripts.alert_receiver import CI_ALERTS

OLD = {"uid": "original", "container": "first", "ready": True, "restarts": 0}
NEW = {"uid": "replacement", "container": "second", "ready": True, "restarts": 0}


def test_kubelet_and_statefulset_must_be_distinguished():
    restart = OLD | {"container": "restarted", "restarts": 1}
    assert pg.repaired(pg.CRASH, OLD, restart)
    assert pg.repaired(pg.LOSS, OLD, NEW)
    assert not pg.repaired(pg.CRASH, OLD, NEW)
    assert not pg.repaired(pg.LOSS, OLD, restart)
    assert not pg.repaired(pg.CRASH, OLD, restart | {"restarts": 2})
    for bad in (None, OLD, NEW | {"ready": False}, NEW | {"container": "first"}):
        assert not pg.repaired(pg.LOSS, OLD, bad)


@pytest.mark.parametrize("mismatch", ["cluster", "disk", "pod"])
def test_refuse_wrong_target(monkeypatch, mismatch):
    run = Mock()
    disk = {"owner": "db", "claim": "disk", "volume": "vol"}
    monkeypatch.setattr(
        pg, "guard", Mock(side_effect=RuntimeError("cluster") if mismatch == "cluster" else None)
    )
    monkeypatch.setattr(
        pg, "storage", lambda: disk if mismatch != "disk" else disk | {"claim": "other"}
    )
    monkeypatch.setattr(pg, "database_pod", lambda owner: OLD if mismatch != "pod" else NEW)
    monkeypatch.setattr(pg, "run", run)
    case = {"alert": pg.LOSS, "before": OLD}
    with pytest.raises(RuntimeError):
        pg.inject(case, disk)
    assert "injected_at" not in case
    run.assert_not_called()


def test_only_fixed_database_target_and_no_manual_repair(monkeypatch):
    run = Mock()
    disk = {"owner": "db"}
    monkeypatch.setattr(pg, "guard", Mock())
    monkeypatch.setattr(pg, "storage", lambda: disk)
    monkeypatch.setattr(pg, "database_pod", lambda owner: OLD)
    monkeypatch.setattr(pg, "run", run)
    pg.inject({"before": OLD, "alert": pg.CRASH}, disk)
    run.assert_called_once_with(
        *pg.K,
        "exec",
        "clouddeploy-db-0",
        "-c",
        "postgres",
        "--",
        "pg_ctl",
        "stop",
        "-D",
        "/var/lib/postgresql/data/pgdata",
        "-m",
        "immediate",
        "-W",
    )
    run.reset_mock()
    pg.inject({"before": OLD, "alert": pg.LOSS}, disk)
    run.assert_called_once_with(*pg.K, "delete", "pod", "clouddeploy-db-0", "--wait=false")


def test_compare_every_field_and_postmaster():
    row = {"id": 1, "created_at": "2026-01-01T02:00:00+02:00", "status": "success"}
    canonical = postgres_data.canonical([row])
    assert canonical == postgres_data.canonical([row | {"created_at": "2026-01-01T00:00:00Z"}])
    with pytest.raises(RuntimeError, match="Duplicate"):
        postgres_data.canonical([row, row])
    before = postgres_data.fingerprint(canonical) | {
        "database_id": "a",
        "started_at": "2026-01-01T01:00:00Z",
    }
    after = before | {"started_at": "2026-01-01T01:01:00Z"}
    postgres_data.verify_recovery(before, after)
    for bad in [
        before,
        after | {"database_id": "b"},
        after | {"count": 0},
        after | postgres_data.fingerprint([canonical[0] | {"status": "failed"}]),
    ]:
        with pytest.raises(RuntimeError):
            postgres_data.verify_recovery(before, bad)


def test_alerts_are_scoped_to_the_original_uid(monkeypatch):
    group = yaml.safe_load(Path("ci/postgres-alerts.yaml").read_text())["spec"]["groups"][0]
    assert group["name"] == pg.GROUP
    restart, loss = group["rules"]
    assert {restart["alert"], loss["alert"]} == {pg.CRASH, pg.LOSS} <= CI_ALERTS
    assert "increase(" in restart["expr"] and "unless on(namespace, pod, uid)" in loss["expr"]
    for rule in group["rules"]:
        assert pg.NS in rule["expr"] and pg.POD in rule["expr"]
        assert rule["labels"]["scope"] == "kind-ci"
    labels = {
        "namespace": pg.NS,
        "pod": pg.POD,
        "scope": "kind-ci",
        "alertname": pg.LOSS,
        "uid": "new",
    }
    monkeypatch.setattr(kind_incidents, "get", lambda url: [])
    monkeypatch.setattr(
        kind_incidents,
        "rules",
        lambda *args: {
            pg.LOSS: {
                "state": "firing",
                "health": "ok",
                "alerts": [{"labels": labels, "state": "firing"}],
            }
        },
    )
    with pytest.raises(RuntimeError, match="affected pod"):
        pg.alert_sample("prom", "am", pg.LOSS, pg.POD, group=pg.GROUP, uid="old")


def test_failed_report_does_not_claim_injection(tmp_path, monkeypatch):
    monkeypatch.setattr(postgres_report, "OUTPUT", tmp_path)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    report = {
        "run_id": "1",
        "sha": "sha",
        "passed": False,
        "failure": "preflight",
        "incidents": [{"target": pg.POD, "alert": pg.CRASH, "timeline": []}],
    }
    postgres_report.save(report)
    assert "before the fault was requested" in (tmp_path / "incidents.md").read_text(
        encoding="utf-8"
    )
    assert json.loads((tmp_path / "incidents.json").read_text()) == report
    assert len((tmp_path / "timeline.csv").read_text().splitlines()) == 1
