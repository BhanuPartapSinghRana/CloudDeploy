"""Reject missing CPU, readiness, traffic distribution or scale-in evidence."""

import pytest

from scripts import kind_performance
from scripts.kind_performance import cpu_percent, release_reads, verify
from scripts.load import KIND_URL, latency, load


@pytest.fixture()
def report():
    idle = dict(
        phase="baseline", active=True, cpu_percent=5, desired=2, replicas=2, ready=2, available=2
    )
    busy = idle | dict(phase="load", cpu_percent=180, desired=4, replicas=4)
    return {
        "hpa": {"min": 2, "max": 4, "target": 50},
        "samples": [
            dict(idle, cpu_percent=None, active=False),
            idle,
            idle,
            busy,
            busy | {"ready": 4, "available": 4},
            idle | {"phase": "cooldown"},
        ],
        "before": {"pod1": 5, "pod2": 0},
        "after": {"pod1": 35, "pod2": 30, "pod3": 20, "pod4": 20},
        "load": {"url": KIND_URL, "requests": 100, "status": {"200": 100}, "errors": 0},
    }


def test_wait_for_cpu_then_scale_both_ways(report):
    verify(report)


def test_unscraped_hpa_waits_for_live_data(monkeypatch):
    warmup = {"status": {"currentMetrics": None, "conditions": None}}
    active = {
        "status": {
            "conditions": [{"type": "ScalingActive", "status": "True"}],
            "desiredReplicas": 2,
            "currentMetrics": [{"resource": {"name": "cpu", "current": {"averageUtilization": 7}}}],
        }
    }
    deployments = {"spec": {"replicas": 2}, "status": {"readyReplicas": 2, "availableReplicas": 2}}
    readings = iter([warmup, active, active])
    monkeypatch.setattr(
        kind_performance, "resource", lambda k: next(readings) if k == "hpa" else deployments
    )
    monkeypatch.setattr(kind_performance.time, "sleep", lambda seconds: None)
    observed = {"hpa": {"min": 2, "target": 50}, "samples": []}
    kind_performance.await_idle(observed, "baseline")
    assert [s["cpu_percent"] for s in observed["samples"]] == [None, 7, 7]


@pytest.mark.parametrize(
    "key,value",
    [
        ("active", False),
        ("desired", 2),
        ("cpu_percent", None),
        ("cpu_percent", 50),
        ("available", 2),
        ("ready", 2),
    ],
)
def test_fail_without_real_scale_out(report, key, value):
    for sample in report["samples"]:
        if sample["phase"] == "load":
            sample[key] = value
    with pytest.raises(RuntimeError, match="scale-out"):
        verify(report)


def test_fail_without_scale_in(report):
    report["samples"][-1]["ready"] = 4
    with pytest.raises(RuntimeError, match="scale-in"):
        verify(report)


def test_fail_when_new_pods_serve_no_requests(report):
    report["after"] = {"pod1": 55, "pod2": 50, "pod3": 0, "pod4": 0}
    with pytest.raises(RuntimeError, match="new pods"):
        verify(report)


def test_fail_for_inconsistent_counters_and_request_errors(report):
    report["after"]["pod1"] -= 1
    with pytest.raises(RuntimeError, match="counts differ"):
        verify(report)
    report["load"]["errors"] = 1
    with pytest.raises(RuntimeError, match="failed Service requests"):
        verify(report)


def test_prometheus_and_hpa_metric_selection():
    assert (
        release_reads(
            'clouddeploy_http_requests_total{method="GET",route="/api/releases",status="503"} 18.0\n'
            'clouddeploy_http_requests_total{method="GET",route="/api/releases",status="200"} 1.5e+03\n'
        )
        == 1500
    )
    assert cpu_percent({}) is None
    assert (
        cpu_percent(
            {
                "currentMetrics": [
                    {"resource": {"name": "cpu", "current": {"averageUtilization": 113}}}
                ]
            }
        )
        == 113
    )


def test_latency_is_nearest_rank():
    assert latency(reversed(range(1, 101))) == {
        "mean": 50.5,
        "p50": 50,
        "p95": 95,
        "p99": 99,
        "p100": 100,
    }


def test_load_targets_are_limited(tmp_path):
    with pytest.raises(ValueError, match="loopback"):
        load(KIND_URL, 1, 1, tmp_path)
    with pytest.raises(ValueError, match="development Service"):
        load("http://example.org", 1, 1, tmp_path, kind_service=True)
