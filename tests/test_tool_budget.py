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
    assert governor.category_for(_StubTool("WaveInfo")) == "general"
    assert governor.category_for(_StubTool("WaveInfo", "waveform")) == "waveform"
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
    from ucagent.core.agent.stages import stage_declarations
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
    assert stage_declarations(root_cfg.stage)[0].tool_budget == {"inspect": {"max_effective": 2}}
    with pytest.raises(ValueError, match="exempt category 'control'"):
        stage_declarations([dict(root_cfg.stage[0].as_dict(), tool_budget={"control": {"max_effective": 1}})])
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
    stage.meta_get_journal = lambda: "batch 1 journal"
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


@pytest.mark.parametrize("wrapper", ["super", "sub"])
@pytest.mark.parametrize("name,category", [
    ("ReadTextFile", "inspect"),
    ("EditTextFile", "mutate"),
    ("RunBashCommand", "execution"),
    ("CustomProbe", "probe"),
])
def test_wrapped_tool_preserves_budget_policy(wrapper, name, category):
    """Both wrappers charge the delegate's custom outcome once and enforce its category."""
    import threading
    from types import SimpleNamespace
    from unittest.mock import Mock
    from ucagent.core.multi_agent.super_agent.sub import BoundTool
    from ucagent.core.tools.delegation import SupervisorTool
    from ucagent.core.tools.uctool import EmptyArgs, UCTool

    class Probe(UCTool):
        """Treat an otherwise successful reply as a trial error."""

        def _run(self):
            """Return an ordinary success payload."""
            return "retry"

        def classify_budget_outcome(self, raw_args, result=None, *, error=None, force_exit=False):
            """Require the actual delegate result and call metadata."""
            assert (raw_args, result, error, force_exit) == ({}, "retry", None, False)
            return "trial_error"

    governor = ToolBudgetGovernor(enabled=True, turn_rules={category: {"max_trial_error": 1}})
    fields = dict(name=name, description="Probe", args_schema=EmptyArgs)
    delegate = Probe(**fields, budget_category=category).set_tool_governor(governor)
    if wrapper == "super":
        tool = SupervisorTool(**fields, delegate=delegate, service=Mock(), action="read")
    else:
        record = SimpleNamespace(key="worker", sub_attempt=1, calls=0, lock=threading.RLock(), tool_evidence=[])
        sub = SimpleNamespace(parent=Mock(), record=record, service=Mock(),
                              invoke=lambda action, tool, args: tool.invoke(args))
        tool = BoundTool(**fields, delegate=delegate, sub=sub)
    tool.set_tool_governor(governor)
    assert tool.budget_category == category
    assert tool.invoke({}) == "retry"
    assert governor.summary()["turn_usage"][category]["trial_error"] == 1
    blocked = tool.invoke({})
    assert blocked["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"
    assert blocked["category"] == category
    assert delegate.call_count == 1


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


@pytest.mark.parametrize("asynchronous", [False, True])
def test_lock_lookup_error_releases_lease(monkeypatch, asynchronous):
    """A failure before lock acquisition must leave both windows usable."""
    import asyncio
    from ucagent.core.tools.uctool import EmptyArgs, UCTool

    class Probe(UCTool):
        """Exercise both lock paths without worker threads."""

        def _run(self):
            """Confirm synchronous execution."""
            return "ok"

        async def _arun(self):
            """Confirm asynchronous execution."""
            return "ok"

    rules = {"inspect": {"max_effective": 1, "max_trial_error": 1}}
    governor = ToolBudgetGovernor(enabled=True, turn_rules=rules, stage_rules=rules)
    tool = Probe(name="ReadTextFile", description="Probe", args_schema=EmptyArgs).set_tool_governor(governor)

    def invoke():
        """Exercise the corresponding public entry point."""
        return asyncio.run(tool.ainvoke({})) if asynchronous else tool.invoke({})

    def fail_lookup(self, input):
        """Fail only after admission has reserved the last slot."""
        assert governor.summary()["turn_usage"]["inspect"]["in_flight"] == 1
        raise RuntimeError("lock lookup failed")

    with monkeypatch.context() as patch:
        patch.setattr(Probe, "_get_call_locks" if asynchronous else "_get_sync_call_locks", fail_lookup)
        with pytest.raises(RuntimeError, match="lock lookup failed"):
            invoke()
    for window in ("turn_usage", "stage_usage"):
        assert governor.summary()[window]["inspect"]["in_flight"] == 0
    assert invoke() == "ok"
    assert governor.summary()["turn_usage"]["inspect"]["effective"] == 1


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


@pytest.mark.parametrize("enabled", [False, True])
def test_reference_reads_preserve_filename_spaces(tmp_path, enabled):
    """Only the declared file can satisfy the read gate and receive an exemption."""
    from types import SimpleNamespace
    from ucagent.core.stage.vstage import parse_vstage
    from ucagent.core.tools.fileops import ReadTextFile
    from ucagent.util.config import Config

    for name in ("spec.md", "spec.md ", " spec.md"):
        (tmp_path / name).write_text(repr(name))
    cfg = Config({"stage": [{"name": "review", "desc": "Review", "task": ["Read the spec"],
                            "checker": [], "reference_files": ["spec.md"]}]})
    cfg._temp_cfg = Config({"OUT": "output"})
    stage = parse_vstage(cfg, cfg.stage, str(tmp_path), None)[0]
    stage.vmanager = SimpleNamespace(stage_index=0, get_current_stage=lambda: stage)
    reader = ReadTextFile(str(tmp_path))
    reader.append_callback(stage.on_file_read)
    if enabled:
        governor = ToolBudgetGovernor(
            enabled=True, stage_manager=stage.vmanager,
            turn_rules={"inspect": {"max_effective": 2, "hard_overrun": 0}},
        )
        reader.set_tool_governor(governor)
    for name in ("spec.md ", " spec.md"):
        assert repr(name) in reader.invoke({"path": name})
        assert stage.reference_files == {"spec.md": False}
    if enabled:
        assert governor.summary()["turn_usage"]["inspect"]["effective"] == 2
        assert reader.invoke({"path": "spec.md "})["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"
    assert "'spec.md'" in reader.invoke({"path": "./spec.md"})
    assert stage.reference_files == {"spec.md": True}


def test_invalid_reference_paths_never_match():
    """Invalid inputs and invalid reference keys cannot match even by exact spelling."""
    from types import SimpleNamespace
    from ucagent.core.stage.vstage import VerifyStage

    stage = object.__new__(VerifyStage)
    stage.name = "review"
    invalid = ["", "  ", ".", "/spec.md", "../spec.md", "dir/../../spec.md", "spec.md/", None]
    stage.reference_files = dict.fromkeys([*invalid, "spec.md"], False)
    manager = SimpleNamespace(stage_index=0, get_current_stage=lambda: stage)
    governor = ToolBudgetGovernor(
        enabled=True, stage_manager=manager,
        turn_rules={"inspect": {"max_effective": 1, "hard_overrun": 0}},
    )
    governor.record_outcome("ReadTextFile", "effective")
    for path in invalid:
        stage._mark_reference_file_read(path)
        assert not any(stage.reference_files.values())
        assert governor.check_admission("ReadTextFile", raw_args={"path": path})[0] == "soft_block"
    assert governor.check_admission("ReadTextFile", raw_args={"path": "dir/../spec.md"})[0] == "allow"
    stage._mark_reference_file_read("dir/../spec.md")
    assert stage.reference_files["spec.md"]


def test_upstream_readers_share_inspect_budget(tmp_path, monkeypatch):
    """Reading DVSpec consumes the same quota as both lemma entry points."""
    from pathlib import Path
    from ucagent.core.tools.bash import RunBashCommand
    from ucagent.util.config import Config

    package = Path(__file__).resolve().parents[1] / "ucagent"
    monkeypatch.syspath_prepend(str(package / "plugins/Lemmas/src"))
    monkeypatch.syspath_prepend(str(package / "applications/DVSpec/src"))
    from dvspec.reader import ReadDVSpec
    from toffee_ut.tools.ut_project import UTProject
    from ucagent_lemmas.tools import QueryLemmas

    governor = ToolBudgetGovernor(enabled=True, turn_rules={"inspect": {"max_effective": 1}})
    reader = ReadDVSpec().set_tool_governor(governor)
    lemmas = QueryLemmas(workspace=str(tmp_path)).set_tool_governor(governor)
    project = UTProject(workspace=str(tmp_path), project="out", dut="DUT", cfg=Config())
    project.set_tool_governor(governor)
    assert lemmas.budget_category == "inspect"
    assert project.budget_category == reader.budget_category == "inspect"
    assert reader.invoke({"count": 1})["end"] == 1
    for tool, args in ((lemmas, {}), (project, {"action": "lemmas"})):
        assert tool.invoke(args)["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"
        assert tool.call_count == 0
    bash = RunBashCommand(str(tmp_path))
    assert bash.budget_category == "execution"
    assert governor.check_admission(bash) == ("allow", None)


def test_core_budget_has_no_app_tools_and_all_app_tools_self_declare_category():
    """Core DEFAULT_TOOL_CATEGORIES holds no application tools; each app tool declares its own."""
    from pathlib import Path
    import sys
    from ucagent.core.tools.budget import DEFAULT_TOOL_CATEGORIES

    core_names = set().union(*DEFAULT_TOOL_CATEGORIES.values())
    forbidden_app_tools = {
        "WaveInfo", "RunToffee", "RunTestCases", "BuildToffeeDUT", "CoverageInfo",
        "ReviewCase", "ReviewUTCase", "UTBatchWrite", "UTProject",
        "RunDesignTests", "RunDesignConsistency", "AnalyzePPA", "RunRepoValidation",
        "InspectDesignWaveform", "ACT4Resources", "ACT4ReviewDocument", "RTL2SpecCommand",
        "QueryLemmas", "ReadDVSpec",
    }
    assert core_names.isdisjoint(forbidden_app_tools)
    assert "waveform" not in DEFAULT_TOOL_CATEGORIES
    assert "SemanticSearchInGuideDoc" in DEFAULT_TOOL_CATEGORIES["inspect"]

    repo = Path(__file__).resolve().parents[1]
    for rel in (
        "ucagent/applications/ToffeeUT/src",
        "ucagent/applications/DesignWithPPA/src",
        "ucagent/applications/ACT4/src",
        "ucagent/applications/RTL2Spec/src",
    ):
        root = str((repo / rel).resolve())
        if root not in sys.path:
            sys.path.insert(0, root)

    from toffee_ut.tools.build_toffee_dut import BuildToffeeDUT
    from toffee_ut.tools.coverage_info import CoverageInfo
    from toffee_ut.tools.review_case import ReviewCase
    from toffee_ut.tools.review_ut_case import ReviewUTCase
    from toffee_ut.tools.run_toffee import RunToffee
    from toffee_ut.tools.ut_batch_write import UTBatchWrite
    from toffee_ut.tools.ut_project import UTProject
    from toffee_ut.tools.wave_info import WaveInfo
    from design_with_ppa.consistency import RunDesignConsistency
    from design_with_ppa.managed_testing import RunDesignTests
    from design_with_ppa.ppa.tool import AnalyzePPA
    from design_with_ppa.repo.tools import RunRepoValidation
    from design_with_ppa.waveform import InspectDesignWaveform
    from ucagent_act4.resource_tools import ACT4Resources
    from ucagent_act4.review_tools import ACT4ReviewDocument
    from rtl2spec.tools import RTL2SpecCommand

    expected = [
        (BuildToffeeDUT, "execution"),
        (CoverageInfo, "inspect"),
        (ReviewCase, "execution"),
        (ReviewUTCase, "execution"),
        (RunToffee, "execution"),
        (UTBatchWrite, "mutate"),
        (UTProject, "inspect"),
        (WaveInfo, "waveform"),
        (RunDesignConsistency, "execution"),
        (RunDesignTests, "execution"),
        (AnalyzePPA, "execution"),
        (RunRepoValidation, "execution"),
        (InspectDesignWaveform, "waveform"),
        (ACT4Resources, "inspect"),
        (ACT4ReviewDocument, "mutate"),
        (RTL2SpecCommand, "execution"),
    ]
    gov = ToolBudgetGovernor(enabled=True)
    for cls, cat in expected:
        assert cls.model_fields["budget_category"].default == cat, cls.__name__
        stub = _StubTool(name=cls.model_fields["name"].default)
        stub.budget_category = cat
        assert gov.category_for(stub) == cat


def test_managed_cli_run_turn_aggregates_multiple_calls_and_resets_next_turn(tmp_path):
    """Managed CLI backends scope turn budgets across all calls inside one run_turn()."""
    from types import SimpleNamespace
    from typing import ClassVar
    from pydantic import BaseModel
    from ucagent.core.agent.session import AgentSession
    from ucagent.core.tools.ledger import ToolLedger
    from ucagent.core.tools.uctool import UCTool
    from ucagent.util.config import Config

    class _Empty(BaseModel):
        pass

    class _Probe(UCTool):
        name: str = "ProbeRead"
        description: str = "Read probe."
        args_schema: ClassVar[type[BaseModel]] = _Empty
        budget_category: str = "inspect"
        calls: int = 0

        def _run(self):
            self.calls += 1
            return f"ok-{self.calls}"

    ledger = ToolLedger(tmp_path, "cli-turn-scope", owner="Sub", backend="codex")
    governor = ToolBudgetGovernor(
        enabled=True,
        turn_rules={"inspect": {"max_effective": 2, "hard_overrun": 2}},
        stage_rules={"inspect": {"max_effective": 5, "hard_overrun": 2}},
    )
    tool = _Probe()
    results = []

    class _FakeCLIBackend:
        capabilities = SimpleNamespace(model_rounds=False)

        def run_turn(self, instructions, config=None, *, stream=False):
            # Simulate 3 MCP tool calls inside a single managed CLI subprocess turn.
            results.append(tool.invoke({}))
            results.append(tool.invoke({}))
            results.append(tool.invoke({}))
            return SimpleNamespace(reason="finished")

        def token_total(self):
            return -1

    owner = SimpleNamespace(
        backend=_FakeCLIBackend(),
        cfg=Config({"agent": {"backend": {"key_name": "codex"}}}),
        test_tools=[tool],
        workspace=str(tmp_path),
        session_id="cli-turn-scope",
        message_sender="Sub",
    )
    session = AgentSession(
        owner, directory=tmp_path / "cli_sess", tool_ledger=ledger, tool_governor=governor
    )
    session.run_turn({"messages": []})
    assert results[:2] == ["ok-1", "ok-2"]
    assert isinstance(results[2], dict) and results[2]["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"
    assert tool.calls == 2

    # Next run_turn() resets turn counts while preserving stage counts (still 2).
    results.clear()
    session.run_turn({"messages": []})
    assert results[:2] == ["ok-3", "ok-4"]
    assert isinstance(results[2], dict) and results[2]["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"
    assert governor.summary()["stage_usage"]["inspect"]["effective"] == 4
    assert governor.summary()["turn_resets"] == 2


def test_tool_message_json_errors_charge_trial_error_and_soft_block():
    """JSON error payloads wrapped in LangChain ToolMessage charge trial_error consistently."""
    import json
    from typing import ClassVar
    from pydantic import BaseModel
    from ucagent.core.tools.uctool import UCTool

    class _Empty(BaseModel):
        pass

    class _JsonErrTool(UCTool):
        name: str = "JsonErrProbe"
        description: str = "Returns JSON error dicts."
        args_schema: ClassVar[type[BaseModel]] = _Empty
        budget_category: str = "inspect"
        payload: dict = {}

        def _run(self):
            return dict(self.payload)

    for payload in (
        {"error": "bad input"},
        {"success": False},
        {"ok": False, "error_code": "BAD_INPUT"},
    ):
        gov = ToolBudgetGovernor(
            enabled=True,
            turn_rules={"inspect": {"max_trial_error": 1, "hard_overrun": 2}},
        )
        tool = _JsonErrTool(payload=payload).set_tool_governor(gov)
        first = tool.invoke({"type": "tool_call", "id": "tc1", "name": tool.name, "args": {}})
        assert getattr(first, "status", None) != "error"
        assert gov.summary()["turn_usage"]["inspect"]["trial_error"] == 1
        assert gov.summary()["turn_usage"]["inspect"]["effective"] == 0
        second = tool.invoke({"type": "tool_call", "id": "tc2", "name": tool.name, "args": {}})
        body = json.loads(second.content)
        assert body["error_code"] == "TOOL_BUDGET_CONVERGE_REQUIRED"
        assert body["limit_kind"] == "trial_error"


def test_complete_full_output_still_resets_batch_budget(tmp_path):
    """StageManager.complete() resets tool_governor on batch_advanced even with full_output=True."""
    import threading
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
    stage = parse_vstage(root_cfg, root_cfg.stage, str(tmp_path), None)[0]
    stage.do_check = lambda timeout=0, stage_args=None, is_complete=False: (False, {"batch": 1})
    stage.is_batch_success = True
    stage.get_checker_list = lambda: []
    stage.meta_get_journal = lambda: "batch 1 journal"
    stage.meta_get_skill_usage = lambda: None

    gov = ToolBudgetGovernor.from_config(root_cfg)
    gov.record_outcome(_StubTool("ReadTextFile"), "effective")
    assert gov.summary()["stage_usage"]["inspect"]["effective"] == 1

    mgr = object.__new__(StageManager)
    mgr._progress_lock = threading.RLock()
    mgr._progress_updates = 0
    mgr._progress_dirty = False
    mgr.agent = SimpleNamespace(tool_governor=gov)
    mgr.stages = [stage]
    mgr.stage_index = 0
    mgr.cfg = Config({})
    mgr.last_check_info = None
    mgr.validation_revision = 0
    mgr.get_current_stage = lambda: stage
    mgr._ignored_stage_args_keys = lambda s, a: []
    mgr._batch_progress_action = lambda cmd: "Check"
    mgr._build_batch_progress_summary = lambda s, info, action, idx: {"status": "batch_advanced"}
    mgr._public_check_result = lambda data: dict(data)
    mgr._reset_repeat_failure_state = lambda idx: None
    mgr._compact_check_result = lambda data: data
    mgr._record_validation = lambda op, ok, res=None: None
    mgr._annotate_ignored_stage_args = lambda target, keys: None

    result = mgr.complete(timeout=10, stage_args={"full_output": True})
    assert result["check_pass"] is False
    assert gov.summary()["stage_usage"] == {}
    assert gov.summary()["turn_usage"] == {}


def test_summary_and_status_line_reflect_stage_change_without_mutation():
    """summary() and status_line() project live stage transitions immediately and non-mutatingly."""
    sm = _StubStageManager(stage_index=0)
    gov = ToolBudgetGovernor(
        enabled=True,
        turn_rules={"inspect": {"max_effective": 3}},
        stage_rules={"inspect": {"max_effective": 5}},
        stage_manager=sm,
    )
    gov.record_outcome(_StubTool("ReadTextFile"), "effective")
    assert gov.summary()["stage_index"] == 0
    assert gov.status_line() == "enabled, turn=1, stage=1, soft=0, hard=0"

    # Forward transition 0 -> 1: observe immediately BEFORE any tool call.
    sm.stage_index = 1
    snap_fwd = gov.summary()
    assert snap_fwd["stage_index"] == 1
    assert snap_fwd["turn_usage"] == {}
    assert snap_fwd["stage_usage"] == {}
    assert snap_fwd["stage_resets"] == 1
    assert gov.status_line() == "enabled, turn=0, stage=0, soft=0, hard=0"
    # Verify pure read-only: internal markers did not mutate.
    assert gov._last_stage_index == 0
    assert gov._stage_resets == 0
    assert gov._turn_counts["inspect"]["effective"] == 1

    # Backtrack 1 -> 0: stage 0 bucket is still visible with preserved turn counts.
    sm.stage_index = 0
    snap_back = gov.summary()
    assert snap_back["stage_index"] == 0
    assert snap_back["stage_usage"]["inspect"]["effective"] == 1
    assert snap_back["turn_usage"]["inspect"]["effective"] == 1
    assert gov.status_line() == "enabled, turn=1, stage=1, soft=0, hard=0"

    # Commit forward transition via a real call, then backtrack and observe immediately.
    sm.stage_index = 1
    gov.record_outcome(_StubTool("ReadTextFile"), "effective")
    assert gov.summary()["stage_index"] == 1
    assert gov.status_line() == "enabled, turn=1, stage=1, soft=0, hard=0"
    sm.stage_index = 0
    snap_ret = gov.summary()
    assert snap_ret["stage_index"] == 0
    assert snap_ret["stage_usage"]["inspect"]["effective"] == 1
    assert snap_ret["turn_usage"]["inspect"]["effective"] == 1
    assert gov._last_stage_index == 1
