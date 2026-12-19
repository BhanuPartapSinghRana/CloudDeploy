"""Check that partial evidence cannot pass the kind verification step."""

import pytest

from scripts.kind_ci import check_rollback, check_samples


def sample(*ready, served="sha"):
    return {"ready": list(ready), "served": served, "rejected": ["bad-pod"]}


def test_observed_ready_overlap_and_recovery():
    stable = sample("sha", "sha")
    check_samples([sample("local", "sha", served="local"), stable], "sha", False)
    check_samples([stable], "sha", True)


@pytest.mark.parametrize(
    "samples, broken, message",
    [
        ([sample("sha", "sha")], False, "overlap"),
        ([sample("local", "sha")], False, "final version"),
        ([sample("sha")], True, "capacity"),
        ([sample("sha", "sha", "reject-sha")], True, "became ready"),
        ([sample("sha", "sha", served="reject-sha")], True, "Service served"),
    ],
)
def test_invalid_samples(samples, broken, message):
    with pytest.raises(RuntimeError, match=message):
        check_samples(samples, "sha", broken)


def test_only_accept_targeted_readiness_failure_and_correct_rollback():
    history = [
        {"revision": 1, "status": "superseded"},
        {"revision": 2, "status": "superseded"},
        {"revision": 3, "status": "failed", "description": "context deadline exceeded"},
        {"revision": 4, "status": "deployed", "description": "Rollback to 2"},
    ]
    event = {
        "reason": "Unhealthy",
        "involvedObject": {"uid": "bad-pod"},
        "message": "Readiness probe failed: HTTP probe failed with statuscode: 404",
    }
    samples = [sample("sha", "sha")]
    assert check_rollback(history, [event], samples) == event["message"]
    for invalid in (
        {"involvedObject": {"uid": "other"}},
        {"message": "Readiness probe failed: connection refused"},
    ):
        with pytest.raises(RuntimeError, match="readiness event"):
            check_rollback(history, [event | invalid], samples)
    history[-1]["description"] = "Rollback to 1"
    with pytest.raises(RuntimeError, match="restore"):
        check_rollback(history, [event], samples)
