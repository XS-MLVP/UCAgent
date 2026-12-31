# -*- coding: utf-8 -*-
"""Focused tests for turn-scoped ToolLedger telemetry and UCTool observation hooks."""

import asyncio
import json
from pathlib import Path
import threading
import time
from typing import ClassVar

from langchain_core.messages import ToolMessage
from pydantic import BaseModel, Field
import pytest

from ucagent.core.checkers.base import Checker
from ucagent.core.tools.ledger import (
    ToolLedger,
    classify_tool_outcome,
    measure_tool_args,
    measure_tool_result,
    resolve_tool_ledger_config,
    summarize_ledger,
)
from ucagent.core.tools.uctool import UCTool, to_mcp_tool


class EchoArgs(BaseModel):
    """Schema for simple echo-style test tools."""

    text: str = Field(default="hello", description="Text payload.")
    mode: str = Field(default="ok", description="Simulated execution mode.")
    delay: float = Field(default=0.0, description="Optional sleep duration in seconds.")


class SampleTool(UCTool):
    """Controllable UCTool covering normal, error, timeout, and nested paths."""

    name: str = "SampleTool"
    description: str = "Sample tool for ToolLedger tests."
    args_schema: ClassVar[type[BaseModel]] = EchoArgs
    child: UCTool | None = Field(default=None, exclude=True)

    def _run(self, text: str = "hello", mode: str = "ok", delay: float = 0.0):
        """Return deterministic payloads matching requested test modes."""
        if delay > 0:
            time.sleep(delay)
        if mode == "nest" and self.child is not None:
            return self.child.invoke({"text": text, "mode": "ok"})
        if mode == "err_prefix":
            return "[ERROR] something failed"
        if mode == "err_dict":
            return {"error": "bad input"}
        if mode == "err_success_false":
            return {"success": False, "detail": "nope"}
        if mode == "timeout_dict":
            return {"error": "Tool timed out after 5 seconds."}
        if mode == "force_exit":
            self.set_force_exit(True)
            return "stopped"
        if mode == "raise":
            raise RuntimeError("boom")
        if mode == "raise_timeout":
            raise TimeoutError("timed out")
        return f"echo:{text}"


class LockedPathArgs(BaseModel):
    """Schema for path-locked concurrency tests."""

    path: str = Field(description="Target path used as lock key.")
    value: int = Field(default=0, description="Caller sequence value.")


class LockedPathTool(UCTool):
    """Path-locked UCTool used to test concurrent ledger recording."""

    name: str = "LockedPathTool"
    description: str = "Locked tool for concurrency test."
    args_schema: ClassVar[type[BaseModel]] = LockedPathArgs
    call_lock_arguments: tuple[str, ...] = ("path",)

    def _run(self, path: str, value: int = 0):
        """Sleep briefly and return a deterministic value."""
        time.sleep(0.01)
        return {"path": path, "value": value}


def _read_jsonl(path):
    """Load all JSONL records from a ledger file."""
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_resolve_tool_ledger_config_validation():
    """Defaults are enabled and non-boolean values are rejected strictly."""
    assert resolve_tool_ledger_config(None) == (True, True)
    assert resolve_tool_ledger_config({}) == (True, True)
    assert resolve_tool_ledger_config(
        {"tool_ledger": {"enable": False, "record_args_sha": False}}
    ) == (False, False)
    with pytest.raises(ValueError, match="mapping"):
        resolve_tool_ledger_config({"tool_ledger": True})
    for bad in ("true", 1, None):
        with pytest.raises(ValueError, match="enable"):
            resolve_tool_ledger_config({"tool_ledger": {"enable": bad}})
        with pytest.raises(ValueError, match="record_args_sha"):
            resolve_tool_ledger_config({"tool_ledger": {"record_args_sha": bad}})


def test_measure_and_classify_helpers():
    """Argument hashing excludes ctx/raw text and outcome classification handles all forms."""
    args_len, args_sha = measure_tool_args(
        {"text": "TOP_SECRET", "ctx": object()}, record_args_sha=True
    )
    assert args_len > 0
    assert args_sha is not None and len(args_sha) == 16
    assert "TOP_SECRET" not in args_sha

    args_len_no_sha, no_sha = measure_tool_args(
        {"text": "abc"}, record_args_sha=False
    )
    assert args_len_no_sha == len('{"text":"abc"}')
    assert no_sha is None

    assert measure_tool_result("abcd") == 4
    assert measure_tool_result(ToolMessage(content="xyz", tool_call_id="1")) == 3
    assert classify_tool_outcome("ok") == "ok"
    assert classify_tool_outcome("[ERROR] bad") == "error"
    assert classify_tool_outcome("[ERROR] timed out") == "timeout"
    assert classify_tool_outcome({"error": "x"}) == "error"
    assert classify_tool_outcome({"success": False}) == "error"
    assert classify_tool_outcome({"error": "Call timed out"}) == "timeout"
    assert classify_tool_outcome(
        ToolMessage(content="err", tool_call_id="1", status="error")
    ) == "error"
    assert classify_tool_outcome("x", force_exit=True) == "timeout"
    assert classify_tool_outcome(error=RuntimeError("boom")) == "error"
    assert classify_tool_outcome(error=TimeoutError("late")) == "timeout"


def test_lazy_creation_and_sync_outcomes(tmp_path):
    """Ledger creates no file until first write and classifies all sync outcomes."""
    ledger = ToolLedger(tmp_path, "sess/1", owner="Agent", backend="stub")
    assert not ledger.path.exists()
    assert ledger.status_line() == "idle"

    tool = SampleTool().set_tool_ledger(ledger)
    turn_id = ledger.open_turn()
    assert tool.invoke({"text": "hi", "mode": "ok"}) == "echo:hi"
    assert tool.invoke({"text": "a", "mode": "err_prefix"}) == "[ERROR] something failed"
    assert tool.invoke({"text": "b", "mode": "err_dict"}) == {"error": "bad input"}
    assert tool.invoke({"text": "c", "mode": "err_success_false"}) == {
        "success": False,
        "detail": "nope",
    }
    assert tool.invoke({"text": "d", "mode": "timeout_dict"}) == {
        "error": "Tool timed out after 5 seconds."
    }
    assert tool.invoke({"text": "e", "mode": "force_exit"}) == "stopped"
    tool.reset_force_exit()
    with pytest.raises(RuntimeError, match="boom"):
        tool.invoke({"text": "f", "mode": "raise"})
    with pytest.raises(TimeoutError, match="timed out"):
        tool.invoke({"text": "g", "mode": "raise_timeout"})
    # Invalid argument type triggers ValidationError path
    assert "[ERROR]" in tool.invoke({"text": 123, "mode": "ok"})

    # Disabled path
    disabled_tool = SampleTool(name="DisabledTool").set_disabled(True, "off")
    disabled_tool.set_tool_ledger(ledger)
    assert "[ERROR]" in disabled_tool.invoke({"text": "x"})

    # Busy lock-timeout path
    busy_tool = SampleTool(name="BusyTool", lock_time_out=0).set_tool_ledger(ledger)
    held = threading.Event()
    release = threading.Event()

    def hold_lock():
        with busy_tool.sync_lock:
            held.set()
            release.wait(2)

    holder = threading.Thread(target=hold_lock)
    holder.start()
    try:
        assert held.wait(1)
        assert "busy" in busy_tool.invoke({"text": "x"})
    finally:
        release.set()
        holder.join(2)

    turn_rec = ledger.close_turn(turn_id, reason="finished")
    records = _read_jsonl(ledger.path)
    calls = [row for row in records if row["type"] == "call"]
    assert len(calls) == 11
    assert turn_rec is not None and turn_rec["tool_calls"] == 11
    outcomes = [(row["tool"], row["outcome"]) for row in calls]
    assert outcomes == [
        ("SampleTool", "ok"),
        ("SampleTool", "error"),
        ("SampleTool", "error"),
        ("SampleTool", "error"),
        ("SampleTool", "timeout"),
        ("SampleTool", "timeout"),
        ("SampleTool", "error"),
        ("SampleTool", "timeout"),
        ("SampleTool", "error"),
        ("DisabledTool", "disabled"),
        ("BusyTool", "busy"),
    ]
    assert [row["seq"] for row in calls] == list(range(1, 12))


def test_async_mcp_and_nested_deduplication(tmp_path):
    """MCP calls record once without double-counting nested tools or ctx payloads."""
    ledger = ToolLedger(tmp_path, "mcp-sess", owner="Agent", backend="cmdline")
    child = SampleTool(name="InnerTool").set_tool_ledger(ledger)
    parent = SampleTool(name="OuterTool", child=child).set_tool_ledger(ledger)
    mcp_tool = to_mcp_tool(parent)

    turn_id = ledger.open_turn()
    sync_res = parent.invoke({"text": "s", "mode": "nest"})
    async_res = asyncio.run(mcp_tool.fn(text="a", mode="nest"))
    ledger.close_turn(turn_id)

    assert sync_res == "echo:s"
    assert async_res == "echo:a"
    calls = [row for row in _read_jsonl(ledger.path) if row["type"] == "call"]
    assert len(calls) == 2
    assert all(row["tool"] == "OuterTool" for row in calls)
    assert all(row["outcome"] == "ok" for row in calls)


def test_args_sha_privacy_and_duplicate_detection(tmp_path):
    """Duplicate detection works via args_sha without writing raw secret arguments."""
    secret = "super-secret-token-value-98765"
    ledger = ToolLedger(tmp_path, "dup-sess", record_args_sha=True)
    tool = SampleTool().set_tool_ledger(ledger)
    turn_id = ledger.open_turn()
    tool.invoke({"text": secret, "mode": "ok"})
    tool.invoke({"text": secret, "mode": "ok"})
    tool.invoke({"text": "other", "mode": "ok"})
    turn = ledger.close_turn(turn_id)

    raw_text = ledger.path.read_text(encoding="utf-8")
    assert secret not in raw_text
    assert turn["duplicate_calls"] == 1

    no_sha_ledger = ToolLedger(tmp_path, "nosha-sess", record_args_sha=False)
    tool.set_tool_ledger(no_sha_ledger)
    t2 = no_sha_ledger.open_turn()
    tool.invoke({"text": secret, "mode": "ok"})
    tool.invoke({"text": secret, "mode": "ok"})
    turn2 = no_sha_ledger.close_turn(t2)
    assert turn2["duplicate_calls"] == 0
    calls = [row for row in _read_jsonl(no_sha_ledger.path) if row["type"] == "call"]
    assert all(row["args_sha"] is None for row in calls)


def test_concurrent_calls_produce_valid_jsonl(tmp_path):
    """Concurrent invocations on path-locked tools produce valid sequential JSONL rows."""
    ledger = ToolLedger(tmp_path, "conc-sess")
    tool = LockedPathTool(workspace=str(tmp_path)).set_tool_ledger(ledger)
    turn_id = ledger.open_turn()
    threads = [
        threading.Thread(
            target=tool.invoke, args=({"path": f"file_{i}.txt", "value": i},)
        )
        for i in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    turn = ledger.close_turn(turn_id)

    calls = [row for row in _read_jsonl(ledger.path) if row["type"] == "call"]
    assert len(calls) == 8
    assert sorted(row["seq"] for row in calls) == list(range(1, 9))
    assert turn["tool_calls"] == 8


def test_recording_overhead_under_1ms_per_call(tmp_path):
    """Recording 200 sync tool calls stays under 1.0 ms average overhead per call."""
    tool = SampleTool()
    plain_start = time.monotonic()
    for _ in range(200):
        tool.invoke({"text": "bench", "mode": "ok"})
    plain_elapsed = time.monotonic() - plain_start

    ledger = ToolLedger(tmp_path, "bench-sess")
    tool.set_tool_ledger(ledger)
    turn_id = ledger.open_turn()
    rec_start = time.monotonic()
    for _ in range(200):
        tool.invoke({"text": "bench", "mode": "ok"})
    rec_elapsed = time.monotonic() - rec_start
    ledger.close_turn(turn_id)

    avg_overhead_ms = ((rec_elapsed - plain_elapsed) / 200.0) * 1000.0
    assert avg_overhead_ms < 1.0, f"overhead {avg_overhead_ms:.3f} ms/call >= 1.0 ms"


def test_summarize_ledger_metrics(tmp_path):
    """Offline analyzer computes percentiles, duplicates, streaks, and pre-Check counts."""
    class StubStage:
        stage_index = 0
        validation_revision = 0

    stage = StubStage()
    ledger = ToolLedger(tmp_path, "summary-sess", stage_manager=stage)
    t1 = ledger.open_turn(tokens_before=100)
    ledger.record_call(
        tool_name="ReadTextFile", started=1.0, duration_ms=10, outcome="ok",
        result_chars=100, args_chars=20, args_sha="aaa",
    )
    ledger.record_call(
        tool_name="ReadTextFile", started=1.1, duration_ms=20, outcome="ok",
        result_chars=200, args_chars=20, args_sha="aaa",
    )
    ledger.record_call(
        tool_name="SearchText", started=1.2, duration_ms=30, outcome="error",
        result_chars=50, args_chars=25, args_sha="bbb",
    )
    ledger.close_turn(t1, reason="finished", tokens_after=250)

    t2 = ledger.open_turn(tokens_before=250)
    ledger.record_call(
        tool_name="EditTextFile", started=2.0, duration_ms=15, outcome="error",
        result_chars=30, args_chars=40, args_sha="ccc",
    )
    ledger.record_call(
        tool_name="Check", started=2.1, duration_ms=50, outcome="ok",
        result_chars=120, args_chars=2, args_sha="ddd",
    )
    stage.validation_revision = 1
    stage.stage_index = 1
    ledger.close_turn(t2, reason="finished", tokens_after=400)

    # Out-of-turn call
    ledger.record_call(
        tool_name="ReadTextFile", started=3.0, duration_ms=5, outcome="ok",
        result_chars=10, args_chars=10, args_sha="eee",
    )

    stats = summarize_ledger(ledger.path)
    assert stats["turns"] == 2
    assert stats["total_calls"] == 6
    assert stats["out_of_turn_calls"] == 1
    assert stats["calls_per_turn"] == {"p50": 2, "p95": 3, "max": 3}
    assert stats["result_chars_per_turn"] == {"p50": 150, "p95": 350, "max": 350, "total": 510}
    assert stats["outcome_counts"] == {"ok": 4, "error": 2}
    assert stats["failure_rate"] == round(2 / 6, 4)
    assert stats["max_error_streak"] == 2
    assert stats["duplicate_call_count"] == 1
    assert stats["duplicate_call_rate"] == round(1 / 5, 4)
    assert stats["effective_turn_count"] == 1
    assert stats["effective_turn_rate"] == 0.5
    assert stats["by_tool"]["ReadTextFile"] == {
        "calls": 3, "errors": 0, "result_chars": 310, "avg_duration_ms": 11.67,
    }
    assert stats["by_stage"]["0"]["calls_before_first_check"] == 4


def test_agent_session_run_turn_records_calls_and_turn_metadata(tmp_path):
    """AgentSession.run_turn opens/closes turns and captures stage, validation, and token deltas."""
    from types import SimpleNamespace
    from ucagent.core.agent.session import AgentSession
    from ucagent.core.backends.base import BackendCapabilities, TurnResult

    ledger = ToolLedger(tmp_path, "turn-meta", owner="Agent", backend="stub")
    tool = SampleTool(name="ReadSample")
    mcp_tool = to_mcp_tool(tool)

    class StubStageManager:
        stage_index = 0
        validation_revision = 2

    stage_mgr = StubStageManager()

    class StubBackend:
        capabilities = BackendCapabilities(managed_sessions=True, model_rounds=False)

        def __init__(self):
            self.tokens = 100
            self.mode = "ok"

        def token_total(self):
            return self.tokens

        def run_turn(self, instructions, config=None, *, stream=False):
            if self.mode == "error":
                raise RuntimeError("backend failed")
            if self.mode == "cancel":
                raise InterruptedError("cancelled by user")
            tool.invoke({"text": "dup", "mode": "ok"})
            tool.invoke({"text": "dup", "mode": "ok"})
            asyncio.run(mcp_tool.fn(text="via_mcp", mode="ok"))
            stage_mgr.validation_revision += 1
            stage_mgr.stage_index = 1
            self.tokens = 260
            return TurnResult("finished")

    backend = StubBackend()
    owner = SimpleNamespace(
        workspace=str(tmp_path),
        cfg={"backend": {"key_name": "stub"}},
        stage_manager=stage_mgr,
        test_tools=[tool],
        backend=backend,
        tool_ledger=ledger,
        message_sender="Agent",
    )
    ledger.stage_manager = stage_mgr
    session = AgentSession(owner, directory=tmp_path / "sess", tool_ledger=ledger)

    # Out-of-turn call before any run_turn
    tool.invoke({"text": "outside", "mode": "ok"})

    # Normal turn
    res = session.run_turn({"messages": []})
    assert res.reason == "finished"

    # Error turn still closes cleanly and re-raises
    backend.mode = "error"
    with pytest.raises(RuntimeError, match="backend failed"):
        session.run_turn({"messages": []})

    # Cancelled turn records reason="cancelled"
    backend.mode = "cancel"
    with pytest.raises(InterruptedError, match="cancelled by user"):
        session.run_turn({"messages": []})

    rows = _read_jsonl(ledger.path)
    calls = [r for r in rows if r["type"] == "call"]
    turns = [r for r in rows if r["type"] == "turn"]
    assert len(calls) == 4
    assert calls[0]["turn_id"] is None and calls[0]["seq"] is None
    assert [c["seq"] for c in calls[1:]] == [1, 2, 3]
    assert len(turns) == 3
    assert turns[0]["stage_before"] == 0 and turns[0]["stage_after"] == 1
    assert turns[0]["validations"] == 1
    assert turns[0]["tool_calls"] == 3
    assert turns[0]["duplicate_calls"] == 1
    assert turns[0]["tokens"] == 160
    assert turns[0]["reason"] == "finished"
    assert turns[1]["reason"] == "error" and turns[1]["tokens"] == 0
    assert turns[2]["reason"] == "cancelled" and turns[2]["tokens"] == 0
    assert ledger.summary()["out_of_turn_calls"] == 1


def test_agent_session_run_turn_tokens_unavailable(tmp_path):
    """Turn token delta stays -1 when backend does not expose token usage."""
    from types import SimpleNamespace
    from ucagent.core.agent.session import AgentSession
    from ucagent.core.backends.base import BackendCapabilities, TurnResult

    class NoTokenBackend:
        capabilities = BackendCapabilities(managed_sessions=True, model_rounds=False)

        def token_total(self):
            return -1

        def run_turn(self, instructions, config=None, *, stream=False):
            return TurnResult("finished")

    owner = SimpleNamespace(
        workspace=str(tmp_path),
        cfg={"backend": {"key_name": "cmdline"}},
        stage_manager=None,
        test_tools=[],
        backend=NoTokenBackend(),
    )
    session = AgentSession(owner, directory=tmp_path / "sess")
    session.run_turn({"messages": []})
    turns = [r for r in _read_jsonl(session.tool_ledger.path) if r["type"] == "turn"]
    assert len(turns) == 1
    assert turns[0]["tokens"] == -1


class NestedChecker(Checker):
    """Module-level checker invoking a nested UCTool during Check."""

    def __init__(self, cfg=None):
        """Accept injected cfg as required by VerifyStage checker construction."""
        super().__init__()
        self.cfg = cfg

    def do_check(self, is_complete=False, **kwargs):
        """Invoke a nested UCTool during Check to verify nesting deduplication."""
        nested = SampleTool(name="NestedFromChecker")
        nested.invoke({"text": "inside_check"})
        return True, "ok"


def test_multi_agent_worker_ledger_dedup_and_root_workspace(tmp_path):
    """Sub BoundTool calls record once under root workspace even for isolated split tasks."""
    from ucagent import VerifyAgent

    (tmp_path / "input.txt").write_text("seed", encoding="utf-8")
    config_file = tmp_path / "launch.yaml"
    config_file.write_text("applications: []\n", encoding="utf-8")
    cfg = {
        "applications": [],
        "common.agent.backend.key_name": "langchain",
        "common.agent.langfuse.enable": False,
        "skill.enabled": False,
        "runtime_options.agent_mode": "multi",
        "agent_run.agent_role": "super",
        "multi.super.delegation.max_parallel_subs": 1,
        "multi.sub.profiles.default.agent.backend.key_name": "langchain",
        "output": "out",
        "write_dirs": ["out"],
        "un_write_dirs": [],
        "template": None,
        "stage": [
            {
                "name": "s1",
                "desc": "Stage one",
                "task": ["Check nested tool behavior"],
                "checker": [
                    {
                        "name": "nested",
                        "clss": f"{NestedChecker.__module__}.{NestedChecker.__qualname__}",
                        "args": {},
                    }
                ],
            }
        ],
        "vmanager.llm_suggestion.check_fail_refinement.enable": False,
        "vmanager.llm_suggestion.check_pass_refinement.enable": False,
    }
    agent = VerifyAgent(
        str(tmp_path), "DUT", None, config_file=str(config_file),
        cfg_override=cfg, no_embed_tools=True, no_history=True,
    )
    service = agent.multi_agent
    captured = {}
    try:
        # 1. Stage-scope worker: BoundTool -> delegate and Check -> nested tool
        def stage_runner(worker):
            captured["stage_ledger"] = worker.tool_ledger
            bound_tips = next(t for t in worker.test_tools if t.name == "CurrentTips")
            bound_check = next(t for t in worker.test_tools if t.name == "Check")
            mcp_tips = to_mcp_tool(bound_tips)
            asyncio.run(mcp_tips.fn())
            bound_check.invoke({})
            next(t for t in worker.test_tools if t.name == "SetCurrentStageJournal").invoke(
                {"journal": "done"}
            )
            next(t for t in worker.test_tools if t.name == "SubmitTaskResult").invoke(
                {"summary": "completed"}
            )

        service.runner_factory = stage_runner
        service.submit({"plan_id": "p1", "tasks": [{"task_ref": "t1", "instruction": "run"}]})
        deadline = time.monotonic() + 10
        while service.status()["running"] or service.plans["p1"]["state"] == "running":
            assert time.monotonic() < deadline
            time.sleep(0.05)

        stage_ledger = captured["stage_ledger"]
        assert stage_ledger is not None
        assert stage_ledger.path.parent == tmp_path / ".ucagent" / "telemetry" / "tool_ledger"
        calls = [r for r in _read_jsonl(stage_ledger.path) if r["type"] == "call"]
        assert [c["tool"] for c in calls] == [
            "CurrentTips", "Check", "SetCurrentStageJournal", "SubmitTaskResult"
        ]
        assert all(c["owner"].startswith("Sub:") for c in calls)
        # Ensure delegate tools stayed clean (no ledger attached)
        assert all(t.get_tool_ledger() is None for t in agent.multi_agent_business_tools)
    finally:
        assert service.close(5)["closed"]
        agent._startup_cleanup.close()


def test_split_isolated_worker_writes_ledger_to_root_workspace(tmp_path):
    """Split isolated task workers store their ledger under the root workspace."""
    from ucagent import VerifyAgent

    (tmp_path / "in.txt").write_text("hello", encoding="utf-8")
    config_file = tmp_path / "launch.yaml"
    config_file.write_text("applications: []\n", encoding="utf-8")
    cfg = {
        "applications": [],
        "common.agent.backend.key_name": "langchain",
        "common.agent.langfuse.enable": False,
        "skill.enabled": False,
        "runtime_options.agent_mode": "multi",
        "agent_run.agent_role": "super",
        "multi.super.delegation.max_parallel_subs": 1,
        "multi.sub.profiles.default.agent.backend.key_name": "opencode",
        "multi.super.delegation.task_contracts.doc": {
            "rules": [{"path": "out/a.md", "min_bytes": 1}]
        },
        "output": "out",
        "write_dirs": ["out"],
        "un_write_dirs": [],
        "template": None,
        "stage": [{"name": "s1", "desc": "Split stage", "task": ["Split work"]}],
        "vmanager.llm_suggestion.check_fail_refinement.enable": False,
        "vmanager.llm_suggestion.check_pass_refinement.enable": False,
    }
    agent = VerifyAgent(
        str(tmp_path), "DUT", None, config_file=str(config_file),
        cfg_override=cfg, no_embed_tools=True, no_history=True,
    )
    service = agent.multi_agent
    captured = {}
    try:
        def split_runner(worker):
            captured["isolated"] = worker.isolated
            captured["worker_ws"] = worker.workspace
            captured["ledger_path"] = worker.tool_ledger.path
            next(t for t in worker.test_tools if t.name == "CurrentTips").invoke({})
            out_file = worker.artifact_path("out/a.md")
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text("ok", encoding="utf-8")
            next(t for t in worker.test_tools if t.name == "SubmitTaskResult").invoke(
                {"summary": "wrote a.md"}
            )

        service.runner_factory = split_runner
        service.submit({
            "plan_id": "split1",
            "scope": "task",
            "scope_reason": "independent file task",
            "tasks": [{
                "task_ref": "w1",
                "instruction": "write a.md",
                "inputs": ["in.txt"],
                "outputs": ["out/a.md"],
                "contract": "doc",
            }],
        })
        deadline = time.monotonic() + 10
        while service.status()["running"] or service.plans["split1"]["state"] == "running":
            assert time.monotonic() < deadline
            time.sleep(0.05)

        assert captured["isolated"] is True
        expected_dir = (tmp_path / ".ucagent" / "telemetry" / "tool_ledger").resolve()
        assert captured["ledger_path"].parent == expected_dir
        assert captured["ledger_path"].is_file()
        assert not (Path(captured["worker_ws"]) / ".ucagent" / "telemetry").exists()
    finally:
        assert service.close(5)["closed"]
        agent._startup_cleanup.close()


def test_setting_yaml_defaults_and_status_info(tmp_path):
    """setting.yaml defaults enable ToolLedger and status_info/get_statistics surface summaries."""
    from ucagent import VerifyAgent
    from ucagent.util.config import load_yaml_with_env_vars

    raw_settings = load_yaml_with_env_vars(
        Path(__file__).resolve().parents[1] / "ucagent" / "setting.yaml"
    )
    assert raw_settings["tool_ledger"] == {"enable": True, "record_args_sha": True}

    config_file = tmp_path / "launch.yaml"
    config_file.write_text("applications: []\n", encoding="utf-8")
    base_override = {
        "applications": [],
        "runtime_options.agent_model_enabled": False,
        "common.agent.langfuse.enable": False,
        "skill.enabled": False,
        "runtime_options.agent_mode": "single",
        "output": "out",
        "write_dirs": ["out"],
        "un_write_dirs": [],
        "template": None,
        "stage": [{"name": "s1", "desc": "One", "task": ["Do work"]}],
        "vmanager.llm_suggestion.check_fail_refinement.enable": False,
        "vmanager.llm_suggestion.check_pass_refinement.enable": False,
    }
    enabled_agent = VerifyAgent(
        str(tmp_path / "enabled"), "DUT", None,
        config_file=str(config_file),
        cfg_override={**base_override, "tool_ledger.enable": True},
        no_embed_tools=True, no_history=True,
    )
    try:
        assert enabled_agent.tool_ledger is not None
        assert enabled_agent.status_info()["Tool Ledger"] == "idle"
        enabled_agent.get_tool_by_name("CurrentTips").invoke({})
        assert enabled_agent.status_info()["Tool Ledger"] == "turns=0, calls=1, errors=0"
    finally:
        enabled_agent._startup_cleanup.close()

    disabled_agent = VerifyAgent(
        str(tmp_path / "disabled"), "DUT", None,
        config_file=str(config_file),
        cfg_override={**base_override, "tool_ledger.enable": False},
        no_embed_tools=True, no_history=True,
    )
    try:
        assert disabled_agent.tool_ledger is None
        assert "Tool Ledger" not in disabled_agent.status_info()
        assert not (tmp_path / "disabled" / ".ucagent" / "telemetry").exists()
    finally:
        disabled_agent._startup_cleanup.close()


def test_backend_get_statistics_exposes_tool_ledger_without_mutating(tmp_path):
    """Both cmdline and langchain backends expose tool_ledger without mutating existing stats."""
    from types import SimpleNamespace
    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    from ucagent.core.backends.langchain.agent import UCAgentLangChainBackend
    from ucagent.util.config import Config

    ledger = ToolLedger(tmp_path, "stat-sess", owner="Agent", backend="cmdline")
    turn_id = ledger.open_turn()
    ledger.record_call(
        tool_name="ReadTextFile", started=1.0, duration_ms=5, outcome="ok",
        result_chars=12, args_chars=8, args_sha="abcd",
    )
    ledger.close_turn(turn_id)

    cmd_agent = SimpleNamespace(tool_ledger=ledger, test_tools=[])
    cmd_backend = UCAgentCmdLineBackend(cmd_agent, Config({}), executable="codex")
    cmd_stats = cmd_backend.get_statistics()
    assert cmd_stats["model_rounds"] is None
    assert cmd_stats["tool_ledger"]["turns"] == 1
    assert cmd_stats["tool_ledger"]["total_calls"] == 1

    base_stats = {"message_in": 2, "message_out": 1}
    lc_backend = object.__new__(UCAgentLangChainBackend)
    lc_backend.vagent = SimpleNamespace(tool_ledger=ledger)
    lc_backend.message_statistic = SimpleNamespace(get_statistics=lambda: base_stats)
    lc_stats = lc_backend.get_statistics()
    assert "tool_ledger" not in base_stats
    assert lc_stats["message_in"] == 2
    assert lc_stats["tool_ledger"]["total_calls"] == 1


def test_complete_call_records_entry_stage_index(tmp_path):
    """A call that advances stage_index records the stage active when the call began."""

    class _AdvancingStageManager:
        def __init__(self):
            self.stage_index = 0

    class _AdvancingTool(UCTool):
        name: str = "Complete"
        description: str = "Advance stage index."
        args_schema: ClassVar[type[BaseModel]] = EchoArgs
        stage_manager: object = None

        def _run(self, text: str = "ok", mode: str = "ok", delay: float = 0.0):
            self.stage_manager.stage_index += 1
            return f"advanced:{text}"

    mgr = _AdvancingStageManager()
    ledger = ToolLedger(tmp_path, "entry-stage", stage_manager=mgr)
    tool = _AdvancingTool(stage_manager=mgr).set_tool_ledger(ledger)

    tool.invoke({"text": "sync"})
    asyncio.run(tool.ainvoke({"text": "async"}))

    calls = [r for r in _read_jsonl(ledger.path) if r["type"] == "call"]
    assert [c["stage_index"] for c in calls] == [0, 1]
    assert mgr.stage_index == 2


def test_turn_one_tokens_captured_when_initial_tokens_unavailable(tmp_path):
    """Turn 1 uses tokens_after when cumulative backend usage starts unavailable (-1)."""
    ledger = ToolLedger(tmp_path, "turn1-tokens")
    turn1 = ledger.open_turn(tokens_before=-1)
    rec1 = ledger.close_turn(turn1, tokens_after=420)
    turn2 = ledger.open_turn(tokens_before=-1)
    rec2 = ledger.close_turn(turn2, tokens_after=900)
    assert rec1["tokens"] == 420
    assert rec2["tokens"] == -1


def test_ledger_oserror_does_not_break_succeeded_tool_call(tmp_path, monkeypatch):
    """Telemetry write failures (e.g., disk full) are logged and counted without failing tools."""
    from pathlib import Path

    ledger = ToolLedger(tmp_path, "disk-full")
    tool = SampleTool(name="WriteOk").set_tool_ledger(ledger)
    turn_id = ledger.open_turn()

    orig_open = Path.open

    def fail_ledger_open(self, *args, **kwargs):
        if self == ledger.path:
            raise OSError("No space left on device")
        return orig_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_ledger_open)
    assert tool.invoke({"text": "saved"}) == "echo:saved"
    rec = ledger.close_turn(turn_id, tokens_after=10)
    assert rec is not None
    assert ledger.summary()["write_errors"] == 2
    assert "write_errors=2" in ledger.status_line()


def test_classify_tool_outcome_unified_across_raw_tool_message_and_blocks():
    """Error dicts classify identically as raw dicts, ToolMessage JSON strings, and text blocks."""
    from langchain_core.messages import ToolMessage
    from ucagent.core.tools.ledger import classify_tool_outcome

    cases = [
        ({"error": "bad input"}, "error"),
        ({"success": False}, "error"),
        ({"ok": False, "error_code": "BAD_INPUT"}, "error"),
        ({"error": "request timed out"}, "timeout"),
        ({"ok": True, "value": 42}, "ok"),
        ({"success": True}, "ok"),
    ]
    for payload, expected in cases:
        encoded = json.dumps(payload)
        assert classify_tool_outcome(payload) == expected
        assert classify_tool_outcome(
            ToolMessage(content=encoded, tool_call_id="c1", name="GenericTool", status="success")
        ) == expected
        assert classify_tool_outcome(
            ToolMessage(
                content=[{"type": "text", "text": encoded}],
                tool_call_id="c2",
                name="GenericTool",
                status="success",
            )
        ) == expected
