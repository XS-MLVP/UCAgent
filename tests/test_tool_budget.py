# -*- coding: utf-8 -*-
"""Focused tests for categorized soft/hard ToolBudgetGovernor."""

import pytest

from ucagent.core.tools.budget import (
    ToolBudgetExceeded,
    ToolBudgetGovernor,
    parse_category_rule,
    parse_stage_tool_budget,
    resolve_tool_budget_config,
)


class _StubStageManager:
    def __init__(self, stage_index=0, stage_budget=None):
        self.stage_index = stage_index
        self._stage_budget = stage_budget

    def get_current_stage(self):
        class _Stage:
            pass

        stage = _Stage()
        stage.tool_budget = self._stage_budget
        return stage


class _StubTool:
    def __init__(self, name, budget_category="general"):
        self.name = name
        self.budget_category = budget_category


def test_resolve_config_defaults_and_strict_validation():
    """Default budget config is disabled; invalid types or unknown keys fail clearly."""
    cfg = resolve_tool_budget_config(None)
    assert cfg == {
        "enable": False,
        "default_hard_overrun": 3,
        "tool_categories": {},
        "turn": {},
        "stage": {},
    }

    valid = resolve_tool_budget_config(
        {
            "tool_budget": {
                "enable": True,
                "default_hard_overrun": 2,
                "tool_categories": {"CustomRead": "inspect"},
                "turn": {"inspect": {"max_effective": 3}},
                "stage": {"execution": {"max_trial_error": 2, "hard_overrun": 0}},
            }
        }
    )
    assert valid["enable"] is True
    assert valid["default_hard_overrun"] == 2
    assert valid["turn"]["inspect"]["hard_overrun"] == 2
    assert valid["stage"]["execution"]["hard_overrun"] == 0

    with pytest.raises(ValueError, match="boolean"):
        resolve_tool_budget_config({"tool_budget": {"enable": "yes"}})
    with pytest.raises(ValueError, match="unknown keys"):
        resolve_tool_budget_config({"tool_budget": {"bogus": 1}})
    with pytest.raises(ValueError, match="non-negative integer"):
        parse_category_rule({"hard_overrun": True})
    with pytest.raises(ValueError, match="positive integer"):
        parse_category_rule({"max_effective": 0})
    with pytest.raises(ValueError, match="exempt category 'control'"):
        resolve_tool_budget_config({"tool_budget": {"turn": {"control": {"max_effective": 1}}}})
    with pytest.raises(ValueError, match="unknown keys"):
        parse_stage_tool_budget({"inspect": {"unknown_key": 1}}, stage_name="s1")


def test_category_precedence_and_control_exemption():
    """Category resolution prefers explicit config override, then tool declaration, then default."""
    governor = ToolBudgetGovernor(
        enabled=True,
        tool_categories={"ReadTextFile": "custom_read"},
        turn_rules={"custom_read": {"max_effective": 1}},
    )
    assert governor.category_for(_StubTool("ReadTextFile", "inspect")) == "custom_read"
    assert governor.category_for(_StubTool("MyWave", "waveform")) == "waveform"
    assert governor.category_for(_StubTool("WaveInfo")) == "waveform"
    assert governor.category_for(_StubTool("EditTextFile")) == "mutate"
    assert governor.category_for(_StubTool("UnknownTool")) == "general"

    # Control tools are always exempt from admission and charging.
    control_tool = _StubTool("Complete")
    assert governor.category_for(control_tool) == "control"
    assert governor.check_admission(control_tool) == ("allow", None)
    governor.record_outcome(control_tool, "effective")
    assert governor.summary()["turn_usage"] == {}


def test_outcome_charging_soft_to_hard_escalation_and_zero_stays_soft():
    """Effective, trial_error, and exempt charge independently with hard_overrun escalation."""
    governor = ToolBudgetGovernor(
        enabled=True,
        turn_rules={"inspect": {"max_effective": 1, "max_trial_error": 2, "hard_overrun": 2}},
    )
    reader = _StubTool("ReadTextFile")

    assert governor.check_admission(reader) == ("allow", None)
    governor.record_outcome(reader, "exempt")
    assert governor.summary()["turn_usage"] == {}

    governor.record_outcome(reader, "trial_error")
    assert governor.check_admission(reader) == ("allow", None)

    governor.record_outcome(reader, "effective")
    action, diag = governor.check_admission(reader)
    assert action == "soft_block"
    assert diag["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"
    assert diag["overrun"] == 1 and diag["hard_overrun"] == 2

    action, diag = governor.check_admission(reader)
    assert action == "soft_block" and diag["overrun"] == 2

    with pytest.raises(ToolBudgetExceeded) as exc_info:
        governor.check_admission(reader)
    assert exc_info.value.diagnostic["overrun"] == 3
    assert governor.summary()["soft_blocked"] == 2
    assert governor.summary()["hard_blocked"] == 1

    # hard_overrun == 0 keeps returning soft blocks indefinitely.
    soft_only = ToolBudgetGovernor(
        enabled=True,
        turn_rules={"inspect": {"max_effective": 1, "hard_overrun": 0}},
    )
    soft_only.record_outcome(reader, "effective")
    for expected in range(1, 6):
        action, diag = soft_only.check_admission(reader)
        assert action == "soft_block" and diag["overrun"] == expected


def test_turn_stage_resets_and_stage_override_precedence():
    """Per-stage overrides replace global stage rules and counters reset on turn/stage boundaries."""
    stage_mgr = _StubStageManager(stage_index=0, stage_budget={"inspect": {"max_effective": 2}})
    governor = ToolBudgetGovernor(
        enabled=True,
        stage_rules={"inspect": {"max_effective": 1}},
        stage_manager=stage_mgr,
    )
    reader = _StubTool("ReadTextFile")

    governor.record_outcome(reader, "effective")
    # Stage 0 override raises limit from 1 to 2.
    assert governor.check_admission(reader) == ("allow", None)
    governor.record_outcome(reader, "effective")
    assert governor.check_admission(reader)[0] == "soft_block"

    # Advancing stage_index automatically clears stage counters and uses new stage rules.
    stage_mgr.stage_index = 1
    stage_mgr._stage_budget = None
    assert governor.check_admission(reader) == ("allow", None)
    governor.record_outcome(reader, "effective")
    assert governor.check_admission(reader)[0] == "soft_block"

    # Explicit reset_stage / reset_turn clear only their own scopes.
    governor.reset_turn()
    assert governor.check_admission(reader)[0] == "soft_block"
    governor.reset_stage()
    assert governor.check_admission(reader) == ("allow", None)


def test_uctool_sync_and_async_mcp_soft_block_and_hard_overrun(tmp_path):
    """Sync invoke, ToolMessage calls, and async MCP calls soft-block then raise on hard overrun."""
    import asyncio
    import json
    from typing import ClassVar
    from langchain_core.messages import ToolMessage
    from pydantic import BaseModel, Field
    from ucagent.core.tools.ledger import ToolLedger
    from ucagent.core.tools.uctool import UCTool, to_mcp_tool

    class _ReadArgs(BaseModel):
        path: str = Field(default="a.md", description="Target file.")
        fail: bool = Field(default=False, description="Simulate error.")

    class _ReadStub(UCTool):
        name: str = "ReadTextFile"
        description: str = "Stub reader."
        args_schema: ClassVar[type[BaseModel]] = _ReadArgs
        runs: int = 0

        def _run(self, path: str = "a.md", fail: bool = False):
            self.runs += 1
            if fail:
                return "[ERROR] read failed"
            return f"content:{path}"

    ledger = ToolLedger(tmp_path, "budget-sync-async")
    governor = ToolBudgetGovernor(
        enabled=True,
        turn_rules={"inspect": {"max_effective": 1, "max_trial_error": 1, "hard_overrun": 2}},
    )
    tool = _ReadStub().set_tool_ledger(ledger).set_tool_governor(governor)
    mcp_tool = to_mcp_tool(tool)

    # First effective call succeeds.
    assert tool.invoke({"path": "one.md"}) == "content:one.md"
    assert tool.runs == 1 and tool.call_count == 1

    # Second call soft-blocks as raw dict (skips _run and call_count).
    blocked = tool.invoke({"path": "two.md"})
    assert isinstance(blocked, dict)
    assert blocked["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"
    assert tool.runs == 1 and tool.call_count == 1

    # ToolMessage call wraps soft-block JSON without status='error'.
    msg = asyncio.run(
        mcp_tool.fn(path="three.md")
    )
    assert isinstance(msg, dict)
    assert msg["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"

    # Next call exceeds hard_overrun=2: MCP surfaces ToolError with diagnostic JSON;
    # direct ainvoke() still raises ToolBudgetExceeded.
    from mcp.server.mcpserver.exceptions import ToolError
    with pytest.raises(ToolError) as mcp_exc:
        asyncio.run(mcp_tool.fn(path="four.md"))
    mcp_diag = json.loads(str(mcp_exc.value))
    assert mcp_diag["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"
    assert mcp_diag["overrun"] == 3
    with pytest.raises(ToolBudgetExceeded):
        asyncio.run(tool.ainvoke({"path": "five.md"}))

    # ToolMessage invocation path produces ToolMessage with default success status.
    governor.reset_turn()
    governor.record_outcome(tool, "effective")
    tc_msg = tool.invoke({"type": "tool_call", "id": "call_1", "name": "ReadTextFile", "args": {"path": "x"}})
    assert isinstance(tc_msg, ToolMessage)
    assert tc_msg.status == "success"
    assert json.loads(tc_msg.content)["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"

    # Ledger records soft/hard blocks distinctly.
    outcomes = [
        json.loads(line)["outcome"]
        for line in ledger.path.read_text(encoding="utf-8").splitlines()
        if '"type":"call"' in line
    ]
    assert "budget_soft_blocked" in outcomes
    assert "budget_hard_blocked" in outcomes


def test_nesting_dedup_without_ledger_and_session_turn_reset(tmp_path):
    """Nested tool calls are not double-charged even when tool_ledger is disabled."""
    from types import SimpleNamespace
    from typing import ClassVar
    from pydantic import BaseModel, Field
    from ucagent.core.agent.session import AgentSession
    from ucagent.core.backends.base import BackendCapabilities, TurnResult
    from ucagent.core.tools.uctool import UCTool

    class _Empty(BaseModel):
        pass

    class _InnerTool(UCTool):
        name: str = "ReadTextFile"
        description: str = "Inner read."
        args_schema: ClassVar[type[BaseModel]] = _Empty

        def _run(self):
            return "inner"

    class _OuterTool(UCTool):
        name: str = "FindFiles"
        description: str = "Outer inspect calling inner."
        args_schema: ClassVar[type[BaseModel]] = _Empty
        inner: UCTool = Field(exclude=True)

        def _run(self):
            return self.inner.invoke({})

    governor = ToolBudgetGovernor(
        enabled=True,
        turn_rules={"inspect": {"max_effective": 1, "hard_overrun": 1}},
    )
    inner = _InnerTool().set_tool_governor(governor)
    outer = _OuterTool(inner=inner).set_tool_governor(governor)

    class _Backend:
        capabilities = BackendCapabilities(managed_sessions=True, model_rounds=False)

        def run_turn(self, instructions, config=None, *, stream=False):
            assert outer.invoke({}) == "inner"
            return TurnResult("finished")

    owner = SimpleNamespace(
        workspace=str(tmp_path),
        cfg={"tool_ledger": {"enable": False}, "tool_budget": {"enable": False}},
        stage_manager=None,
        test_tools=[outer, inner],
        backend=_Backend(),
    )
    session = AgentSession(owner, directory=tmp_path / "sess", tool_governor=governor)
    assert session.tool_ledger is None

    session.run_turn({"messages": []})
    assert governor.summary()["turn_usage"]["inspect"]["effective"] == 1

    # Next turn resets turn counters cleanly so outer succeeds again.
    session.run_turn({"messages": []})
    assert governor.summary()["turn_usage"]["inspect"]["effective"] == 1
    assert governor.summary()["soft_blocked"] == 0


def test_parse_vstage_tool_budget_and_batch_reset(tmp_path):
    """parse_vstage attaches validated per-stage tool_budget rules and resets on batch advance."""
    from types import SimpleNamespace
    from ucagent.core.stage.vmanager import StageManager
    from ucagent.core.stage.vstage import parse_vstage
    from ucagent.util.config import Config

    root_cfg = Config(
        {
            "tool_budget": {"enable": True, "default_hard_overrun": 2},
            "stage": [
                {
                    "name": "s1",
                    "desc": "Stage 1",
                    "task": ["Do work"],
                    "checker": [],
                    "tool_budget": {"inspect": {"max_effective": 2}},
                }
            ],
        }
    )
    root_cfg._temp_cfg = Config({"OUT": "output"})
    stages = parse_vstage(root_cfg, root_cfg.stage, str(tmp_path), None)
    assert len(stages) == 1
    assert stages[0].tool_budget == {"inspect": {"max_effective": 2, "hard_overrun": 2}}

    governor = ToolBudgetGovernor.from_config(root_cfg)
    governor.record_outcome(_StubTool("ReadTextFile"), "effective")
    assert governor.summary()["stage_usage"]["inspect"]["effective"] == 1

    # Simulate batch_advanced path in StageManager.check().
    stage = stages[0]
    stage.do_check = lambda timeout=0, stage_args=None: (False, {"batch": 1})
    stage.is_batch_success = True
    stage.get_checker_list = lambda: []
    stage.meta_get_journal = lambda: None
    import threading
    fake_mgr = object.__new__(StageManager)
    fake_mgr._progress_lock = threading.RLock()
    fake_mgr._progress_updates = 0
    fake_mgr._progress_dirty = False
    fake_mgr.agent = SimpleNamespace(tool_governor=governor)
    fake_mgr.stages = stages
    fake_mgr.stage_index = 0
    fake_mgr.cfg = Config({})
    fake_mgr.last_check_info = None
    fake_mgr.validation_revision = 0
    fake_mgr.get_current_stage = lambda: stage
    fake_mgr._ignored_stage_args_keys = lambda s, a: []
    fake_mgr._batch_progress_action = lambda cmd: "next"
    fake_mgr._build_batch_progress_summary = lambda s, info, action, idx: {"status": "batch_advanced"}
    fake_mgr._public_check_result = lambda data: data
    fake_mgr._reset_repeat_failure_state = lambda idx: None
    fake_mgr._compact_check_result = lambda data: data
    fake_mgr.check(timeout=10)
    assert governor.summary()["stage_usage"] == {}
    assert governor.summary()["stage_resets"] >= 1


def test_bound_tool_soft_block_and_control_exemption():
    """Multi-Agent BoundTool delegates outcome classification, blocks once, and exempts control."""
    from types import SimpleNamespace
    from typing import ClassVar
    from pydantic import BaseModel
    from ucagent.core.multi_agent.super_agent.sub import BoundTool
    from ucagent.core.tools.uctool import UCTool

    class _Empty(BaseModel):
        pass

    class _DelegateRead(UCTool):
        name: str = "ReadTextFile"
        description: str = "Delegate reader."
        args_schema: ClassVar[type[BaseModel]] = _Empty
        budget_category: str = "inspect"
        calls: int = 0

        def _run(self):
            self.calls += 1
            return "ok-data"

    class _DelegateControl(UCTool):
        name: str = "CurrentTips"
        description: str = "Control tips."
        args_schema: ClassVar[type[BaseModel]] = _Empty

        def _run(self):
            return "tips"

    class _Worker:
        from ucagent.util.config import Config
        backend_class = SimpleNamespace(capabilities=SimpleNamespace(model_rounds=True))
        parent = SimpleNamespace(cfg=Config({}))
        record = SimpleNamespace(key="w1", sub_attempt=1)

        def message_echo(self, msg):
            pass

    delegate_read = _DelegateRead()
    delegate_ctrl = _DelegateControl()
    governor = ToolBudgetGovernor(
        enabled=True,
        turn_rules={"inspect": {"max_effective": 1, "hard_overrun": 2}},
    )
    bound_read = BoundTool(
        name=delegate_read.name,
        description=delegate_read.description,
        args_schema=delegate_read.args_schema,
        sub=_Worker(),
        delegate=delegate_read,
        budget_category=delegate_read.budget_category,
    ).set_tool_governor(governor)
    bound_ctrl = BoundTool(
        name=delegate_ctrl.name,
        description=delegate_ctrl.description,
        args_schema=delegate_ctrl.args_schema,
        sub=_Worker(),
        delegate=delegate_ctrl,
        budget_category="control",
    ).set_tool_governor(governor)

    # Monkeypatch action dispatch so BoundTool calls delegate cleanly.
    bound_read._run = lambda: delegate_read.invoke({})
    bound_ctrl._run = lambda: delegate_ctrl.invoke({})

    assert bound_read.invoke({}) == "ok-data"
    assert governor.summary()["turn_usage"]["inspect"]["effective"] == 1
    blocked = bound_read.invoke({})
    assert isinstance(blocked, dict)
    assert blocked["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"
    assert delegate_read.calls == 1

    assert bound_ctrl.invoke({}) == "tips"
    assert bound_ctrl.invoke({}) == "tips"


def test_default_setting_yaml_disables_tool_budget():
    """ucagent/setting.yaml ships tool_budget disabled by default."""
    from pathlib import Path
    from ucagent.util.config import load_yaml_with_env_vars

    setting = load_yaml_with_env_vars(Path(__file__).resolve().parents[1] / "ucagent" / "setting.yaml")
    parsed = resolve_tool_budget_config(setting)
    assert parsed["enable"] is False
    assert parsed["default_hard_overrun"] == 3
    assert parsed["turn"] == {}
    assert parsed["stage"] == {}


def test_toffee_ut_classifiers_and_status_statistics_hooks():
    """RunToffee and WaveInfo classify trial errors accurately; status/stats expose budget non-mutatingly."""
    from pathlib import Path
    import sys
    from types import SimpleNamespace
    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    from ucagent.core.backends.langchain.agent import UCAgentLangChainBackend
    from ucagent.util.config import Config

    toffee_src = str(Path("ucagent/applications/ToffeeUT/src").resolve())
    if toffee_src not in sys.path:
        sys.path.insert(0, toffee_src)
    from toffee_ut.tools.run_toffee import RunToffee
    from toffee_ut.tools.wave_info import WaveInfo

    runner = RunToffee()
    assert runner.budget_category == "execution"
    assert runner.classify_budget_outcome({}, {"ok": False, "error_code": "UT_INPUT_CHANGED"}) == "trial_error"
    assert runner.classify_budget_outcome({}, "ERROR collecting test_a.py") == "trial_error"
    assert runner.classify_budget_outcome({}, "no tests ran in 0.1s") == "trial_error"
    assert runner.classify_budget_outcome({}, "Test execution failed: boom") == "trial_error"
    assert runner.classify_budget_outcome({}, {"ok": True, "run": "r1"}) == "effective"
    assert runner.classify_budget_outcome({}, {"ok": False, "passed": 0, "failed": 1}) == "effective"

    wave = WaveInfo(workspace=".", project="out", dut="DUT", cfg=Config({}))
    assert wave.budget_category == "waveform"
    assert wave.classify_budget_outcome({}, {"waves": []}) == "trial_error"
    assert wave.classify_budget_outcome({"test_case_name": "t::c"}, {"ok": False, "error_code": "UT_WAVEFORM_INVALID"}) == "trial_error"
    assert wave.classify_budget_outcome({"test_case_name": "t::c"}, {"status": "evidence_window_required"}) == "trial_error"
    assert wave.classify_budget_outcome({"test_case_name": "t::c"}, {"error_code": "MISSING_WAVE"}) == "trial_error"
    assert wave.classify_budget_outcome({"test_case_name": "t::c"}, "[ERROR] boom") == "trial_error"
    assert wave.classify_budget_outcome({"test_case_name": "t::c"}, {"status": "ok", "events": [1]}) == "effective"

    governor = ToolBudgetGovernor(enabled=True, turn_rules={"inspect": {"max_effective": 2}})
    governor.record_outcome(_StubTool("ReadTextFile"), "effective")
    assert governor.status_line() == "enabled, turn=1, stage=1, soft=0, hard=0"

    cmd_agent = SimpleNamespace(tool_ledger=None, tool_governor=governor, test_tools=[])
    cmd_backend = UCAgentCmdLineBackend(cmd_agent, Config({}), executable="codex")
    cmd_stats = cmd_backend.get_statistics()
    assert cmd_stats["tool_budget"]["turn_usage"]["inspect"]["effective"] == 1

    base_stats = {"message_in": 1, "message_out": 2}
    lc_backend = object.__new__(UCAgentLangChainBackend)
    lc_backend.vagent = SimpleNamespace(tool_ledger=None, tool_governor=governor)
    lc_backend.message_statistic = SimpleNamespace(get_statistics=lambda: base_stats)
    lc_stats = lc_backend.get_statistics()
    assert "tool_budget" not in base_stats
    assert lc_stats["tool_budget"]["enabled"] is True


def test_forward_stage_progress_resets_turn_budget_but_backtrack_does_not():
    """Advancing to a new highest stage resets turn budgets; backtracking does not."""
    stage_mgr = _StubStageManager(stage_index=0)
    governor = ToolBudgetGovernor(
        enabled=True,
        turn_rules={"inspect": {"max_effective": 1, "hard_overrun": 2}},
        stage_manager=stage_mgr,
    )
    for name in ("Status", "Detail", "GoToStage"):
        assert governor.category_for(_StubTool(name)) == "control"

    reader = _StubTool("ReadTextFile")
    governor.record_outcome(reader, "effective")
    assert governor.check_admission(reader)[0] == "soft_block"

    # Forward progress (0 -> 1) inside the same CLI turn opens a fresh budget window.
    stage_mgr.stage_index = 1
    assert governor.check_admission(reader) == ("allow", None)
    governor.record_outcome(reader, "effective")
    assert governor.check_admission(reader)[0] == "soft_block"

    # Backtracking (1 -> 0 -> 1) does NOT reset turn counts (3rd overrun escalates).
    stage_mgr.stage_index = 0
    assert governor.check_admission(reader)[0] == "soft_block"
    stage_mgr.stage_index = 1
    with pytest.raises(ToolBudgetExceeded):
        governor.check_admission(reader)


def test_concurrent_reservation_prevents_toctou_and_settles_original_window():
    """Concurrent calls reserve in-flight slots atomically and settle into their original window."""
    import threading
    from typing import ClassVar
    from pydantic import BaseModel
    from ucagent.core.tools.uctool import UCTool

    entered = threading.Event()
    release = threading.Event()

    class _Empty(BaseModel):
        pass

    class _SlowInspect(UCTool):
        name: str = "ReadTextFile"
        description: str = "Slow reader."
        args_schema: ClassVar[type[BaseModel]] = _Empty

        def _run(self):
            entered.set()
            release.wait(timeout=5)
            return "slow-ok"

    class _FastInspect(UCTool):
        name: str = "PathList"
        description: str = "Fast lister."
        args_schema: ClassVar[type[BaseModel]] = _Empty

        def _run(self):
            return "fast-ok"

    stage_mgr = _StubStageManager(stage_index=0)
    governor = ToolBudgetGovernor(
        enabled=True,
        turn_rules={"inspect": {"max_effective": 1, "hard_overrun": 2}},
        stage_rules={"inspect": {"max_effective": 1, "hard_overrun": 2}},
        stage_manager=stage_mgr,
    )
    slow = _SlowInspect().set_tool_governor(governor)
    fast = _FastInspect().set_tool_governor(governor)

    results = {}

    def run_slow():
        results["slow"] = slow.invoke({})

    t = threading.Thread(target=run_slow)
    t.start()
    assert entered.wait(timeout=5)

    # While slow is still in flight, fast cannot bypass max_effective=1.
    results["fast"] = fast.invoke({})
    assert isinstance(results["fast"], dict)
    assert results["fast"]["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"

    # Advancing stage while slow is in flight must not pollute stage 1 once slow finishes.
    stage_mgr.stage_index = 1
    assert governor.check_admission(fast) == ("allow", None)

    release.set()
    t.join(timeout=5)
    assert results["slow"] == "slow-ok"
    assert governor.summary()["stage_index"] == 1
    assert governor.summary()["stage_usage"] == {}
    assert governor.summary()["turn_usage"] == {}


def test_lock_busy_releases_in_flight_reservation():
    """A lock timeout releases its in-flight reservation without charging quota."""
    from typing import ClassVar
    from pydantic import BaseModel
    from ucagent.core.tools.uctool import UCTool

    class _Empty(BaseModel):
        pass

    class _Inspect(UCTool):
        name: str = "ReadTextFile"
        description: str = "Lockable reader."
        args_schema: ClassVar[type[BaseModel]] = _Empty

        def _run(self):
            return "ok"

    governor = ToolBudgetGovernor(
        enabled=True,
        turn_rules={"inspect": {"max_effective": 1, "hard_overrun": 1}},
    )
    tool = _Inspect(lock_time_out=0).set_tool_governor(governor)
    import threading
    held = threading.Event()
    release = threading.Event()

    def hold_lock():
        with tool.sync_lock:
            held.set()
            release.wait(timeout=5)

    holder = threading.Thread(target=hold_lock)
    holder.start()
    assert held.wait(timeout=5)
    try:
        res = tool.invoke({})
        assert "is busy" in res
    finally:
        release.set()
        holder.join(timeout=5)
    assert governor.summary()["turn_usage"]["inspect"]["in_flight"] == 0
    assert governor.summary()["turn_usage"]["inspect"]["effective"] == 0
    assert tool.invoke({}) == "ok"


def test_stage_budget_survives_backtrack_round_trip():
    """Backtracking 1 -> 0 -> 1 preserves stage 1's stage-scoped usage counter."""
    stage_mgr = _StubStageManager(stage_index=1)
    governor = ToolBudgetGovernor(
        enabled=True,
        stage_rules={"inspect": {"max_effective": 2, "hard_overrun": 2}},
        stage_manager=stage_mgr,
    )
    reader = _StubTool("ReadTextFile")
    governor.record_outcome(reader, "effective")
    governor.record_outcome(reader, "effective")
    assert governor.check_admission(reader)[0] == "soft_block"

    # Visiting stage 0 has its own empty bucket.
    stage_mgr.stage_index = 0
    assert governor.check_admission(reader) == ("allow", None)

    # Returning to stage 1 must still block (not reset).
    stage_mgr.stage_index = 1
    assert governor.check_admission(reader)[0] == "soft_block"


def test_toolmessage_unwrapping_and_fastmcp_tool_error():
    """Plugins classify ToolMessage payloads identically to raw dicts; MCPTool.run raises ToolError."""
    import asyncio
    import json
    from pathlib import Path
    import sys
    from typing import ClassVar
    from langchain_core.messages import ToolMessage
    from mcp.server.mcpserver.exceptions import ToolError
    from pydantic import BaseModel, Field
    from ucagent.core.tools.uctool import UCTool, to_mcp_tool

    toffee_src = str(Path("ucagent/applications/ToffeeUT/src").resolve())
    if toffee_src not in sys.path:
        sys.path.insert(0, toffee_src)
    from toffee_ut.tools.run_toffee import RunToffee
    from toffee_ut.tools.wave_info import WaveInfo
    from ucagent.util.config import Config

    wave = WaveInfo(workspace=".", project="out", dut="DUT", cfg=Config({}))
    diag_msg = ToolMessage(
        content=json.dumps({"status": "evidence_window_required"}),
        tool_call_id="c1",
        name="WaveInfo",
    )
    assert wave.classify_budget_outcome({"test_case_name": "t::c"}, diag_msg) == "trial_error"
    err_msg = ToolMessage(content="ok", tool_call_id="c2", name="WaveInfo", status="error")
    assert wave.classify_budget_outcome({"test_case_name": "t::c"}, err_msg) == "trial_error"

    runner = RunToffee()
    runner_msg = ToolMessage(
        content=json.dumps({"ok": False, "error_code": "UT_COVERAGE_PREFLIGHT"}),
        tool_call_id="c3",
        name="RunToffee",
    )
    assert runner.classify_budget_outcome({}, runner_msg) == "trial_error"

    class _Args(BaseModel):
        path: str = Field(default="a.md", description="Target path.")

    class _ReadStub(UCTool):
        name: str = "ReadTextFile"
        description: str = "Reader."
        args_schema: ClassVar[type[BaseModel]] = _Args

        def _run(self, path: str = "a.md"):
            return f"ok:{path}"

    governor_hard = ToolBudgetGovernor(
        enabled=True,
        turn_rules={"inspect": {"max_effective": 1, "hard_overrun": 1}},
    )
    tool = _ReadStub().set_tool_governor(governor_hard)
    mcp_tool = to_mcp_tool(tool)
    assert tool.invoke({"path": "1.md"}) == "ok:1.md"
    # overrun 1 -> soft_block
    soft = asyncio.run(mcp_tool.run({"path": "2.md"}, context=None))
    assert soft is not None
    # overrun 2 -> MCPTool.run must surface ToolError (NOT UnexpectedToolError)
    with pytest.raises(ToolError) as exc_info:
        asyncio.run(mcp_tool.run({"path": "3.md"}, context=None))
    assert "TOOL_BUDGET_CONVERGE_REQUIRED" in str(exc_info.value)


def test_unread_reference_file_exempt_from_inspect_budget():
    """Unread stage reference_files get one atomic exempt slot; callback marks read and failures charge trial_error."""
    import threading
    from types import SimpleNamespace
    from typing import ClassVar
    from pydantic import BaseModel, Field
    from ucagent.core.stage.vstage import VerifyStage
    from ucagent.core.tools.uctool import UCTool

    stage = object.__new__(VerifyStage)
    stage.name = "verify_and_report"
    stage.reference_files = {"Guide_Doc/bench_guide.md": False}
    stage.tool_budget = None
    sm = SimpleNamespace(stage_index=1, get_current_stage=lambda: stage)
    governor = ToolBudgetGovernor(
        enabled=True,
        turn_rules={"inspect": {"max_effective": 1, "max_trial_error": 1, "hard_overrun": 1}},
        stage_manager=sm,
    )

    entered = threading.Event()
    release = threading.Event()
    fail_mode = {"on": False}

    class _ReadArgs(BaseModel):
        path: str = Field(description="Path to read.")

    class _ReadStub(UCTool):
        name: str = "ReadTextFile"
        description: str = "Reader."
        args_schema: ClassVar[type[BaseModel]] = _ReadArgs

        def _run(self, path: str):
            if fail_mode["on"]:
                return "[ERROR] missing file"
            if path.startswith("./"):
                entered.set()
                release.wait(timeout=2.0)
            stage._mark_reference_file_read(path)
            return f"read:{path}"

    reader = _ReadStub().set_tool_governor(governor)
    # Exhaust inspect effective budget on a normal (non-reference) file.
    assert reader.invoke({"path": "output/other.md"}) == "read:output/other.md"
    assert governor.summary()["turn_usage"]["inspect"]["effective"] == 1

    # Non-reference file hits soft-block (overrun 1), then hard-block (overrun 2).
    soft = reader.invoke({"path": "output/another.md"})
    assert isinstance(soft, dict) and soft["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"
    with pytest.raises(ToolBudgetExceeded):
        reader.invoke({"path": "output/third.md"})

    # Failing read of an unread reference file releases the exempt slot and charges trial_error.
    fail_mode["on"] = True
    assert reader.invoke({"path": "./Guide_Doc/bench_guide.md"}) == "[ERROR] missing file"
    assert stage.reference_files["Guide_Doc/bench_guide.md"] is False
    assert governor.summary()["turn_usage"]["inspect"]["trial_error"] == 1
    fail_mode["on"] = False

    # Two concurrent reads of the same unread reference file: only ONE gets the exempt slot.
    # Use a fresh governor with room for trial_error check isolated.
    stage.reference_files["Guide_Doc/bench_guide.md"] = False
    gov2 = ToolBudgetGovernor(
        enabled=True,
        turn_rules={"inspect": {"max_effective": 1, "hard_overrun": 1}},
        stage_manager=sm,
    )
    reader2 = _ReadStub().set_tool_governor(gov2)
    assert reader2.invoke({"path": "output/other.md"}) == "read:output/other.md"

    results = {}
    def _first():
        results["first"] = reader2.invoke({"path": "./Guide_Doc/bench_guide.md"})

    t = threading.Thread(target=_first)
    t.start()
    assert entered.wait(timeout=2.0)
    # While first exempt call is in flight, a second concurrent call must be soft-blocked.
    results["second"] = reader2.invoke({"path": "Guide_Doc/bench_guide.md"})
    release.set()
    t.join(timeout=2.0)

    assert results["first"] == "read:./Guide_Doc/bench_guide.md"
    assert isinstance(results["second"], dict) and results["second"]["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"
    # Real _mark_reference_file_read matched normalized './' path!
    assert stage.reference_files["Guide_Doc/bench_guide.md"] is True
    assert gov2.summary()["turn_usage"]["inspect"]["effective"] == 1
    # Re-read after marking read obeys normal inspect budget (overrun 2 -> hard-block).
    with pytest.raises(ToolBudgetExceeded):
        reader2.invoke({"path": "Guide_Doc/bench_guide.md"})
