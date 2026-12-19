"""Incident checks must distinguish Kubernetes recovery from unrelated activity."""

import json
import subprocess
from copy import deepcopy
from unittest.mock import Mock

import pytest
import yaml

from scripts import incident_report
from scripts import kind_incidents as drills
from scripts.alert_receiver import receipts


def state():
    return {
        "desired": 2,
        "available": 2,
        "pods": {
            name: {"uid": name, "ready": True, "container": "id-" + name, "restarts": 0}
            for name in ("a", "b")
        },
    }


def test_service_probe_uses_real_read_helper(monkeypatch):
    # Only replace the external process. Exercise both deployment helpers and JSON parsing.
    result = Mock(
        side_effect=[
            subprocess.CompletedProcess([], 0, '{"status":"ready","version":"sha"}'),
            subprocess.CompletedProcess([], 0, '[{"id":1}]'),
            subprocess.CalledProcessError(1, ["kubectl"]),
        ]
    )
    monkeypatch.setattr(subprocess, "run", result)
    assert drills.probe("sha", [{"id": 1}])
    assert [call.args[0][-1] for call in result.call_args_list] == [
        drills.PROXY + "/readyz",
        drills.PROXY + "/api/releases?limit=3",
    ]
    assert not drills.probe("sha", [{"id": 1}])


def test_accept_only_restart_in_original_pod():
    before = state()
    after = deepcopy(before)
    after["pods"]["a"].update(restarts=1, container="new")
    assert drills.recovered(drills.RESTART, "a", before, after)
    for bad in ({"restarts": 0}, {"container": "id-a"}, {"uid": "other"}, {"ready": False}):
        invalid = deepcopy(after)
        invalid["pods"]["a"].update(bad)
        assert not drills.recovered(drills.RESTART, "a", before, invalid)


def test_require_new_replica_and_same_survivor():
    before = state()
    after = state()
    after["pods"]["c"] = after["pods"].pop("a")
    assert not drills.recovered(drills.LOSS, "a", before, after)
    after["pods"]["c"].update(uid="other", container="id-c")
    assert drills.recovered(drills.LOSS, "a", before, after)
    after["available"] = 1
    assert not drills.recovered(drills.LOSS, "a", before, after)
    after["available"] = 2
    after["pods"]["b"]["restarts"] = 1
    assert not drills.recovered(drills.LOSS, "a", before, after)


def test_reject_wrong_cluster_uid(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("KIND_CLUSTER_UID", "owned")
    monkeypatch.setattr(drills, "guard_hosted_kind", lambda: None)
    monkeypatch.setattr(drills, "read", lambda *_: "different")
    run = Mock()
    monkeypatch.setattr(drills, "run", run)
    with pytest.raises(RuntimeError, match="outside"):
        drills.inject({"alert": drills.LOSS, "target": "a", "before": state()}, "sha")
    run.assert_not_called()


def test_refuse_if_pod_already_changed(monkeypatch):
    monkeypatch.setattr(drills, "guard", lambda: None)
    new = state()
    new["pods"]["a"]["uid"] = "unexpected"
    monkeypatch.setattr(drills, "inventory", lambda sha: new)
    run = Mock()
    monkeypatch.setattr(drills, "run", run)
    with pytest.raises(RuntimeError, match="identities"):
        drills.inject({"alert": drills.RESTART, "target": "a", "before": state()}, "sha")
    run.assert_not_called()


def test_only_cap_the_disposable_hpa_after_scale_in(monkeypatch):
    guard = Mock()
    lag = '{"status":{"currentReplicas":3,"desiredReplicas":2}}'
    stable = '{"status":{"currentReplicas":2,"desiredReplicas":2}}'
    read = Mock(side_effect=[lag, stable, '{"spec":{"minReplicas":2,"maxReplicas":2}}'])
    sleep = Mock()
    monkeypatch.setattr(drills.time, "sleep", sleep)
    monkeypatch.setattr(drills, "guard", guard)
    monkeypatch.setattr(drills, "read", read)
    assert drills.isolate_capacity() == {"prior_max": 4, "min": 2, "max": 2}
    guard.assert_called_once()
    sleep.assert_called_once_with(3)
    assert [c.args[len(drills.K)] for c in read.call_args_list] == ["get", "get", "patch"]
    args = read.call_args.args
    assert args[: len(drills.K) + 4] == (*drills.K, "patch", "hpa", "clouddeploy", "--type=json")
    patch = json.loads(args[args.index("-p") + 1])
    assert all(op["op"] == "test" for op in patch[:-1])
    conditions = {op["path"]: op["value"] for op in patch[:-1]}
    assert conditions["/spec/scaleTargetRef/name"] == "clouddeploy"
    assert conditions["/spec/scaleTargetRef/kind"] == "Deployment"
    assert conditions["/status/currentReplicas"] == conditions["/status/desiredReplicas"] == 2
    assert conditions["/spec/minReplicas"] == 2 and conditions["/spec/maxReplicas"] == 4
    assert patch[-1] == {"op": "replace", "path": "/spec/maxReplicas", "value": 2}
    read.side_effect = [stable, '{"spec":{"minReplicas":2,"maxReplicas":4}}']
    with pytest.raises(RuntimeError, match="isolate"):
        drills.isolate_capacity()


def test_never_patch_an_unsettled_hpa(monkeypatch):
    read = Mock(return_value='{"status":{"currentReplicas":2,"desiredReplicas":4}}')
    monkeypatch.setattr(drills, "guard", lambda: None)
    monkeypatch.setattr(drills, "read", read)
    monkeypatch.setattr(drills.time, "monotonic", Mock(side_effect=[0, 1, 61]))
    monkeypatch.setattr(drills.time, "sleep", Mock())
    with pytest.raises(TimeoutError, match="HPA"):
        drills.isolate_capacity()
    read.assert_called_once_with(*drills.K, "get", "hpa", "clouddeploy", "-o", "json")


def test_install_scoped_rules(monkeypatch):
    run = Mock()
    monkeypatch.setattr(drills, "run", run)
    a, b = "clouddeploy-abc-001", "clouddeploy-abc-002"
    drills.install_rules(a, b)
    doc = yaml.safe_load(run.call_args.kwargs["input"])
    restart, loss = doc["spec"]["groups"][0]["rules"]
    assert restart["alert"] == drills.RESTART and a in restart["expr"] and b not in restart["expr"]
    assert loss["alert"] == drills.LOSS and b in loss["expr"] and a not in loss["expr"]
    with pytest.raises(RuntimeError):
        drills.install_rules(a, a)


def observed():
    event = dict(alert=drills.RESTART, pod="a", fingerprint="fp", starts_at="2026-01-01T01:00:08Z")
    return dict(
        alert=drills.RESTART,
        target="a",
        injected_at="2026-01-01T01:00:00Z",
        timeline=[
            dict(
                at="2026-01-01T01:00:10Z",
                elapsed_s=10,
                ready=2,
                available=2,
                service_ok=True,
                prometheus="firing",
                alertmanager=["fp"],
            )
        ],
        passed=False,
        deliveries=[
            dict(event, status="firing", at="2026-01-01T01:00:10Z"),
            dict(event, status="resolved", at="2026-01-01T01:01:08Z"),
        ],
    )


@pytest.mark.parametrize(
    "change",
    [
        {"alert": drills.LOSS},
        {"fingerprint": "other"},
        {"pod": "b"},
        {"starts_at": "2026-01-01T01:00:07Z"},
        {"at": "2026-01-01T00:00:00Z"},
    ],
)
def test_reject_unrelated_or_stale_notifications(change):
    incident = observed()
    assert len(drills.receipt_pair(incident)) == 2
    incident["deliveries"][1].update(change)
    assert not drills.receipt_pair(incident)


def test_receipts_alone_do_not_prove_firing():
    incident = observed()
    incident["timeline"][0]["prometheus"] = "inactive"
    assert not drills.receipt_pair(incident)
    incident["timeline"][0].update(prometheus="firing", alertmanager=[])
    assert not drills.receipt_pair(incident)


def test_stopped_baseline_never_reports_a_fault_as_sent():
    incident = {"alert": drills.RESTART, "target": "a", "timeline": []}
    text = "\n".join(incident_report.describe(incident))
    assert "before any fault was requested" in text and "SIGTERM" not in text


def test_receiver_and_partial_report(tmp_path, monkeypatch):
    event = {
        "labels": {"alertname": drills.LOSS, "pod": "b", "scope": "kind-ci"},
        "status": "firing",
        "startsAt": "2026-01-01T01:00:08Z",
        "fingerprint": "fp",
    }
    (delivery,) = receipts({"receiver": "ci", "alerts": [event]})
    assert delivery["pod"] == "b" and delivery["alert"] == drills.LOSS
    monkeypatch.setattr(incident_report, "OUTPUT", tmp_path)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    incident_report.save({"passed": False, "run_id": "1", "sha": "test", "incidents": [observed()]})
    assert "failed or incomplete" in (tmp_path / "incidents.md").read_text(encoding="utf-8")
    assert len((tmp_path / "timeline.csv").read_text().splitlines()) == 2
