"""Exercise the release controller's failure paths without cloud credentials."""

from unittest.mock import Mock, call

import pytest

from scripts import deploy


@pytest.fixture
def controller(monkeypatch):
    commands = Mock()
    verification = Mock()
    record = Mock()
    monkeypatch.delenv("HELM_VALUES", raising=False)
    monkeypatch.setattr(deploy, "run", commands)
    monkeypatch.setattr(deploy, "verify", verification)
    monkeypatch.setattr(deploy, "event", record)
    return commands, verification, record


@pytest.mark.parametrize("tag", ["latest", "not a tag", "tag,autoscaling.enabled=false", ""])
def test_reject_bad_tag(tag, controller):
    with pytest.raises(ValueError):
        deploy.deploy("development", "clouddeploy", tag, local=True)
    controller[0].assert_not_called()


def test_no_injected_failure_outside_demo(monkeypatch, controller):
    monkeypatch.setattr(deploy, "read", lambda *_: "production")
    with pytest.raises(RuntimeError):
        deploy.deploy("production", "clouddeploy", "v2", broken=True)
    controller[0].assert_not_called()


def test_restore_revision_after_wrong_http_version(monkeypatch, controller):
    commands, verify, event = controller
    monkeypatch.setattr(
        deploy,
        "read",
        Mock(side_effect=["kind-clouddeploy", '[{"revision":"4"}]', '{"image":{"tag":"v1"}}', ""]),
    )
    verify.side_effect = [RuntimeError("wrong version"), None]
    with pytest.raises(RuntimeError, match="wrong version"):
        deploy.deploy("development", "clouddeploy", "v2", local=True)
    ns = "clouddeploy-development"
    assert "--atomic" in commands.call_args_list[0].args
    assert commands.call_args == call(
        "helm", "-n", ns, "rollback", "clouddeploy", "4", "--wait", "--timeout", "6m"
    )
    assert verify.call_args_list == [call(ns, "v2"), call(ns, "v1")]
    assert event.call_args.args[:3] == (ns, "v2", "rolled_back")


def test_first_install_verification_failure_removes_release(monkeypatch, controller):
    commands, verify, event = controller
    monkeypatch.setattr(deploy, "read", Mock(side_effect=["kind-clouddeploy", "[]", ""]))
    verify.side_effect = RuntimeError("failed readiness")
    with pytest.raises(RuntimeError):
        deploy.deploy("development", "clouddeploy", "v1", local=True)
    assert commands.call_args == call(
        "helm", "-n", "clouddeploy-development", "uninstall", "clouddeploy", "--wait"
    )
    event.assert_not_called()
