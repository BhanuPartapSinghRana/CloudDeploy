"""Check load-window correlation, data completeness and notification lifecycle."""

import json
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from scripts.alert_receiver import CI_ALERTS, receipts
from scripts.kind_monitoring import ALERT, finite, verify
from scripts.monitoring_report import save


def stamp(seconds):
    return (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)).isoformat()


@pytest.fixture()
def report():
    health = {ALERT: "ok", "CloudDeployUnavailable": "ok"}
    sample = dict(
        rule_health=health,
        rule_state="firing",
        alertmanager_active=True,
        rps=100,
        up=4,
        available=4,
        hpa_desired=4,
        p95_ms=12,
        cpu_cores=1,
        memory_mib=210,
        node_cpu_series=24,
        errors_per_s=0,
        other_firing=[],
    )
    return dict(
        passed=True,
        sha="test",
        baseline={"rule_health": health},
        load=dict(started_at=stamp(0), duration_s=90, requests=9000, errors=0, users=12),
        samples=[dict(sample, at=stamp(t)) for t in range(10, 80, 10)]
        + [dict(sample, at=stamp(150), rule_state="inactive", alertmanager_active=False)],
        panels=[dict(title="Metric", series=1)] * 6,
        panels_at=stamp(45),
        deliveries=[
            dict(status="firing", at=stamp(30), fingerprint="incident", starts_at=stamp(20)),
            dict(status="resolved", at=stamp(135), fingerprint="incident", starts_at=stamp(20)),
        ],
    )


def test_evidence_is_portable_and_scoped(report, tmp_path, monkeypatch):
    verify(report)
    monkeypatch.setattr("scripts.monitoring_report.OUTPUT", tmp_path)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    save(report)
    assert (
        json.loads((tmp_path / "monitoring.json").read_text())["samples"][-1]["phase"] == "cooldown"
    )
    assert len((tmp_path / "signals.csv").read_text().splitlines()) == 9
    assert "7 observations" in (tmp_path / "monitoring.md").read_text(encoding="utf-8")
    assert finite("NaN") is None


@pytest.mark.parametrize(
    "changes",
    [
        {"up": 2},
        {"alertmanager_active": False},
        {"rule_state": "pending"},
        {"rule_health": {}},
        {"cpu_cores": None},
        {"errors_per_s": 1},
        {"other_firing": ["Unexpected"]},
    ],
)
def test_reject_incomplete_or_unhealthy_samples(report, changes):
    for item in report["samples"][:-1]:
        item.update(changes)
    with pytest.raises(RuntimeError):
        verify(report)


def test_reject_stale_dashboard(report):
    report["panels_at"] = stamp(105)
    with pytest.raises(RuntimeError, match="Grafana"):
        verify(report)


@pytest.mark.parametrize(
    "changes", [{"fingerprint": "other"}, {"starts_at": stamp(21)}, {"at": stamp(60)}]
)
def test_only_accept_matching_resolution_after_load(report, changes):
    report["deliveries"][1].update(changes)
    with pytest.raises(RuntimeError, match="receipts"):
        verify(report)


def test_webhook_records_only_ci_receipts():
    event = {
        "labels": {"alertname": ALERT, "scope": "kind-ci"},
        "startsAt": stamp(5),
        "fingerprint": "same",
        "status": "firing",
        "annotations": {"summary": "Not for the report"},
    }
    assert receipts({"receiver": "other", "alerts": [event]}) == []
    result = receipts(
        {"receiver": "ci", "alerts": [event, event | {"labels": {"alertname": "Other"}}]}
    )
    assert len(result) == 1 and set(result[0]) == {
        "at",
        "status",
        "fingerprint",
        "starts_at",
        "alert",
        "pod",
    }


def test_ci_alert_route_is_internal_and_isolated():
    from pathlib import Path

    config = yaml.safe_load(Path("monitoring/ci.yaml").read_text())["alertmanager"]["config"]
    rule = yaml.safe_load(Path("ci/load-alert.yaml").read_text())["spec"]["groups"][0]["rules"][0]
    assert rule["alert"] == ALERT and "clouddeploy_http_requests_total" in rule["expr"]
    assert config["route"]["receiver"] == "null"
    (route,) = config["route"]["routes"]
    assert route["receiver"] == "ci"
    scope, names = route["matchers"]
    assert scope == 'scope="kind-ci"'
    assert names == 'alertname=~"' + "|".join(sorted(CI_ALERTS)) + '"'
    assert config["receivers"][1]["webhook_configs"] == [
        {
            "url": "http://ci-alert-receiver.monitoring.svc.cluster.local:8080/alerts",
            "send_resolved": True,
        }
    ]
