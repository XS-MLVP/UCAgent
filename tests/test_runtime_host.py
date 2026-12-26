"""Host modes, real stage gates and persisted human-wait outcomes."""

import threading
import time

import pytest

from test_runtime_stage_control import build_runtime
from ucagent.runtime.control.commands import CommandSession
from ucagent.runtime.control.controller import ControlError
from ucagent.runtime.host import RuntimeHost
from ucagent.util.functions import load_ucagent_info


def make_host(tmp_path, *, global_service=None, **kwargs):
    """Attach the host to a real stage runtime without constructing a debugger."""
    runtime = build_runtime(tmp_path)
    if global_service is not None:
        runtime.agent.global_service = global_service
    runtime.agent.cfg.set_value("services.master", {"sync_workspace": {"on_exit": True}})
    host = RuntimeHost(runtime.agent, controller=runtime.control, operations=runtime.owner, **kwargs)
    from ucagent.launcher.launch import configure_services
    configure_services(host.services)
    return host, runtime


def wait_state(host, expected):
    """Observe asynchronous state with a bounded deadline and useful failure snapshot."""
    deadline = time.monotonic() + 3
    while host.snapshot()["execution"] != expected:
        assert time.monotonic() < deadline, host.snapshot()
        threading.Event().wait(0.01)


def test_waiting_human_persists_blocked_without_review_entry(tmp_path):
    """No input surface means a saved blocking reason and nonzero process outcome."""
    host, runtime = make_host(tmp_path, mode="once")
    host.start()
    accepted = host.registry.execute("continue", runtime.session).data
    assert host.operations.wait(accepted["id"], 2)["state"] == "succeeded"
    state = host.wait(3)
    assert state["instance"] == "closed", state
    assert state["task_outcome"] == "blocked" and state["exit_code"] == 2
    assert load_ucagent_info(str(tmp_path))["runtime"]["close_reason"] == "human_review_unavailable"
    with pytest.raises(ControlError):
        host.start()


def test_checker_stall_does_not_request_human_review(tmp_path):
    host, runtime = make_host(tmp_path, mode="once")
    runtime.agent.one_loop = lambda message=None: None
    runtime.agent._update_stalled_rounds = lambda revision, index: True
    host.start()
    op = host.registry.execute("continue", runtime.session).data
    result = host.operations.wait(op["id"], 2)["result"]
    assert result["reason"] == "paused" and result["stop_reason"] == "checker_stall"
    state = host.wait(3)
    assert state["close_reason"] == "checker_stall" and state["exit_code"] == 2
    assert not runtime.agent._need_human


def test_checker_stall_identity_survives_repeated_pause(tmp_path):
    host, runtime = make_host(tmp_path, mode="service")
    runtime.agent.one_loop = lambda message=None: None
    runtime.agent._update_stalled_rounds = lambda revision, index: True
    host.attach_control("test-control")
    host.start()
    try:
        op = host.registry.execute("continue", runtime.session).data
        host.operations.wait(op["id"], 2)
        wait_state(host, "paused")
        assert host.snapshot()["pause_operation_id"] == op["id"]
        state = host.pause()
        assert state["stop_reason"] == "checker_stall" and state["pause_operation_id"] == op["id"]
    finally:
        host.request_shutdown("test")
        host.wait(3)


@pytest.mark.parametrize("mode", ["console", "service"])
def test_review_entry_keeps_host_alive_and_domain_gates_still_apply(tmp_path, mode):
    """Human review does not equate to Complete, and premature Exit cannot close the host."""
    host, runtime = make_host(tmp_path, mode=mode)
    host.attach_control("test-control")
    host.start()
    try:
        accepted = host.registry.execute("continue", runtime.session).data
        host.operations.wait(accepted["id"], 2)
        wait_state(host, "waiting_human")
        assert host.snapshot()["instance"] == "ready"
        assert runtime.manager.exit()["exit"] is False
        snapshot = runtime.control.stage_state()
        runtime.control.review_stage(0, snapshot["control_revision"], True, "Reviewed evidence")
        assert not runtime.manager.stages[0].is_completed()
        assert runtime.manager.exit()["exit"] is False
    finally:
        host.request_shutdown()
        assert host.wait(3)["instance"] == "closed"


@pytest.mark.parametrize("mode,exit_on_completion,closes", [
    ("once", False, True), ("service", False, False), ("console", True, True)])
def test_completed_task_and_instance_lifetime_are_independent(tmp_path, mode, exit_on_completion, closes):
    """A completed mission stays available unless its explicit mode requests closure."""
    host, runtime = make_host(tmp_path, mode=mode, exit_on_completion=exit_on_completion)
    host.start()
    host.complete_mission()
    if closes:
        assert host.wait(3)["instance"] == "closed"
    else:
        assert host.snapshot()["instance"] == "ready"
        host.request_shutdown()
        assert host.wait(3)["instance"] == "closed"
    assert host.snapshot()["task_outcome"] == "completed"


def test_automatic_single_round_finishes_without_claiming_mission_complete(tmp_path):
    """One-round completion can end a process without passing unfinished stages."""
    host, runtime = make_host(tmp_path, mode="once")
    runtime.agent.one_loop = lambda message=None: None
    host.start()
    op = host.registry.execute("nr", CommandSession(tmp_path)).data
    host.operations.wait(op["id"], 2)
    assert host.wait(3)["instance"] == "closed"
    assert host.snapshot()["task_outcome"] is None


def test_single_round_human_wait_obeys_missing_control_policy(tmp_path):
    """Manual one-round execution also records a blocking human requirement explicitly."""
    host, runtime = make_host(tmp_path, mode="once")
    host.start()
    operation = host.registry.execute("nr", runtime.session).data
    assert host.operations.wait(operation["id"], 2)["result"]["reason"] == "waiting_human"
    assert host.wait(3)["exit_code"] == 2


def test_last_complete_stops_single_loop_and_revalidation_reopens_it(tmp_path, monkeypatch):
    """A live model returning after Complete cannot restart the mission clock."""
    host, r = make_host(tmp_path, mode="console")
    consumed = threading.Event()
    completed_since = host.operations.completed_since

    def delayed_completion(cursor, **kwargs):
        """Deliver the old loop result after reopening and observe the next supervisor pass."""
        if cursor:
            consumed.set()
        next_cursor, records = completed_since(cursor, **kwargs)
        if records and r.agent.is_exit():
            return cursor, []
        if records:
            host._wake.set()
        return next_cursor, records

    monkeypatch.setattr(host.operations, "completed_since", delayed_completion)
    host.start()
    finished = threading.Event()
    release = threading.Event()
    try:
        r.control.review_stage(0, r.manager.control_revision, True, "Approved")

        def run_stage():
            r.manager.set_current_stage_journal("Evidence checked")
            assert r.manager.complete(1)["complete"]
            r.agent.invoke_round += 1
            if r.manager.all_completed:
                finished.set()
                assert release.wait(3)

        r.agent.one_loop = run_stage
        op = host.registry.execute("continue", r.session).data
        assert finished.wait(3)
        assert host.snapshot()["execution"] == "completed"
        assert host.snapshot()["instance"] == "ready"
        assert r.manager.time_end is not None
        release.set()
        assert host.operations.wait(op["id"], 2)["result"] == {"reason": "completed", "invoke_round": 3}
        r.manager.invalidate_from(2)
        assert consumed.wait(3)
        assert r.manager.time_end is None and not r.agent.is_exit()
        assert host.snapshot()["task_outcome"] is None
        assert host.snapshot()["execution"] == "idle"
        run_stage()
        assert host.snapshot()["task_outcome"] == "completed"
    finally:
        release.set()
        host.request_shutdown()
        host.wait(3)


def test_interactive_completion_waits_for_explicit_shutdown_before_verification(tmp_path):
    host, _ = make_host(tmp_path, mode="service", workflow_owner_url="http://owner")
    host.start()
    assert not host.snapshot()["awaiting_finalization"]
    host.complete_mission()
    assert host.snapshot()["awaiting_finalization"] and host.snapshot()["instance"] == "ready"
    host.registry.execute("stop", CommandSession(tmp_path))
    assert host.wait(3)["instance"] == "closed"
    assert not host.snapshot()["awaiting_finalization"]


def test_reopening_a_stage_clears_the_pending_completion(tmp_path):
    """Changed evidence invalidates Exit until all reopened stages pass again."""
    host, runtime = make_host(tmp_path, mode="service", workflow_owner_url="http://owner")
    host.start()
    try:
        host.complete_mission()
        assert host.snapshot()["awaiting_finalization"]
        runtime.manager.invalidate_from(0)
        state = host.snapshot()
        assert not state["awaiting_finalization"] and state["task_outcome"] is None
        assert state["execution"] != "completed" and not runtime.agent._is_exit
        assert not runtime.manager.exit()["exit"]
    finally:
        host.request_shutdown()
        host.wait(3)


def test_supervisor_does_not_hold_host_lock_while_querying_cmd(tmp_path, monkeypatch):
    """A stalled CMD status read must leave snapshots available to Super persistence."""
    host, runtime = make_host(tmp_path, mode="service")
    entered, release, saved = threading.Event(), threading.Event(), threading.Event()
    original = host.services.status

    def status(name=None):
        if name == "cmd" and threading.current_thread() is host._thread:
            entered.set()
            release.wait(5)
        return original(name)

    monkeypatch.setattr(host.services, "status", status)
    host.start()
    try:
        host.registry.execute("continue", runtime.session)
        assert entered.wait(3)
        reader = threading.Thread(target=lambda: (host.snapshot(), saved.set()))
        reader.start()
        assert saved.wait(1)
    finally:
        release.set()
        host.request_shutdown()
        host.wait(5)
