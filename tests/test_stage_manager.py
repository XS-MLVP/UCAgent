#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for StageManager progress loading behavior."""

import os
import json
import sys
import asyncio
import pytest
from types import SimpleNamespace

current_dir = os.path.dirname(os.path.abspath(__file__))
repo_root = os.path.abspath(os.path.join(current_dir, ".."))
repo_package_root = os.path.join(repo_root, "ucagent")
sys.path.insert(0, repo_root)

loaded_ucagent = sys.modules.get("ucagent")
loaded_ucagent_path = os.path.abspath(getattr(loaded_ucagent, "__file__", "") or "")
if loaded_ucagent is not None and not loaded_ucagent_path.startswith(repo_package_root + os.sep):
    for module_name in list(sys.modules):
        if module_name == "ucagent" or module_name.startswith("ucagent."):
            del sys.modules[module_name]

import ucagent.core.stage.vmanager as vmanager
from ucagent.core.stage.vstage import VerifyStage
from ucagent.core.stage.vmanager import (
    ArgsDoCheck,
    StageManager,
    ToolDoCheck,
    ToolDoComplete,
    ToolSetCurrentStageJournal,
    ToolSetSkillUsage,
)
from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.util import functions as fc
from ucagent.util.config import Config


def test_set_skill_usage_contract_describes_observed_evidence_only():
    description = ToolSetSkillUsage().description

    assert "nonempty stage-specific skill_list" in description
    assert "no configured skill_list has no Skill usage check" in description
    assert "cannot create or upgrade list/read evidence" in description
    assert "`ListSkill` records list=true" in description
    assert "`ReadTextFile` records read=true" in description
    assert "passing current `Check`" in description
    assert "use=false" in description


class _FakeStage:
    def __init__(self, index):
        self.index = index
        self.name = f"stage-{index}"
        self.fail_count = 0
        self.time_prev_cost = 0.0
        self.is_complete = False
        self.meta_data = {}
        self._is_reached = False
        self._is_skipped = False
        self.reference_file_status = {}
        self.init_count = 0
        self.hist_init_count = 0
        self.stage_manager = None

    def title(self):
        return self.name

    def is_skipped(self):
        return self._is_skipped

    def set_skip(self, value):
        self._is_skipped = value

    def is_reached(self):
        return self._is_reached

    def set_reached(self, value):
        self._is_reached = value

    def set_fail_count(self, value):
        self.fail_count = value

    def set_time_prev_cost(self, value):
        self.time_prev_cost = value

    def is_completed(self):
        return self.is_complete

    def restore_acceptance(self, saved):
        """Use the same stage completion interface in navigation tests."""
        self.is_complete = saved["is_completed"]

    def set_reference_file_status(self, status):
        self.reference_file_status = status

    def set_stage_manager(self, manager):
        self.stage_manager = manager

    def on_init(self):
        self.init_count += 1

    def hist_init(self):
        self.hist_init_count += 1

    def get_time_cost(self):
        return self.time_prev_cost

    def is_wait_human_check(self):
        return False

    def detail(self):
        return {
            "task": {"reference_files": self.reference_file_status},
            "reached": self.is_reached(),
            "is_completed": self.is_completed(),
            "fail_count": self.fail_count,
            "is_skipped": self.is_skipped(),
        }


class _FakeRootStage:
    def __init__(self, stages):
        self._stages = stages

    def get_substages(self):
        return self._stages


class _FakeAgent:
    def __init__(self, cfg, is_exit=False):
        self.cfg = cfg
        self._is_exit = is_exit

    def is_break(self):
        return False

    def is_exit(self):
        return self._is_exit

    def get_stat_info(self):
        return {"version": "test"}


class _FakeCurrentStageManager:
    def __init__(self, current_stage):
        self._current_stage = current_stage

    def get_current_stage(self):
        return self._current_stage


class _RecordingCheckStage:
    """Record validation calls while exposing the stage completion prerequisites."""

    name = "recording-stage"

    def __init__(self, journal="journal"):
        """Initialize a stage double with a configurable journal."""
        self.calls = []
        self.journal = journal
        self._is_reached = False
        self.init_count = 0

    def do_check(self, **kwargs):
        self.calls.append(kwargs)
        return True, {"seen": kwargs}

    def meta_get_journal(self):
        """Return the current journal without changing stage progress."""
        return self.journal

    def get_approved(self):
        return True

    def is_hmcheck_needed(self):
        return False

    def on_complete(self):
        pass

    def set_reached(self, value):
        self._is_reached = value

    def on_init(self):
        self.init_count += 1

    def hist_init(self):
        """The forwarding fixture has no filesystem history to initialize."""
        pass


def _cfg():
    """Use the resolved configuration interface required by the real stage manager."""
    return Config({
        "mission": {"name": "mission"},
        "vmanager": {"llm_suggestion": {"check_fail_refinement": None, "check_pass_refinement": None}},
        "skill": {"enabled": False},
    })


def _saved_info():
    return {
        "stage_index": 3,
        "all_completed": True,
        "time_begin": 100.0,
        "time_end": 200.0,
        "is_agent_exit": True,
        "is_wait_human_check": True,
        "stages_info": {
            str(index): {
                "name": f"stage-{index}",
                "fail_count": index + 1,
                "time_cost": float((index + 1) * 10),
                "reached": True,
                "is_skipped": False,
                "is_completed": True,
                "task": {"reference_files": {"ref.md": "Readed"}},
                "meta_data": {"journal": f"journal-{index}"},
            }
            for index in range(4)
        },
    }


@pytest.mark.parametrize("multi", [False, True])
def test_force_stage_rewind_truncates_loaded_stage_progress(monkeypatch, tmp_path, multi):
    """Explicit revalidation clears progress after checking the unchanged workflow identity."""
    stages = [_FakeStage(index) for index in range(4)]
    cfg = _cfg()
    workspace = str(tmp_path)

    monkeypatch.setattr(vmanager, "get_root_stage", lambda *_args: _FakeRootStage(stages))
    monkeypatch.setattr(vmanager, "get_llm_check_instance", lambda *_args: None)

    saved_info = _saved_info()
    if multi:
        saved_info["multi_agent"] = {}
    manager = StageManager(
        workspace,
        cfg,
        _FakeAgent(cfg),
        tool_read_text=None,
        ucagent_info=saved_info,
        force_stage_index=1,
        tool_inspect_file=[],
    )
    manager.force_stage_index_explicit = True

    manager.init_stage()

    assert manager.stage_index == 1
    assert manager.all_completed is False
    assert manager.time_end is None

    assert stages[0].is_completed() is True
    assert stages[0].fail_count == 1
    assert stages[0].time_prev_cost == 10.0
    assert stages[0].meta_data == {"journal": "journal-0"}

    for stage in stages[1:]:
        assert stage.is_completed() is False
        assert stage.fail_count == 0
        assert stage.time_prev_cost == 0.0
        assert stage.meta_data == {}

    saved = fc.load_ucagent_info(workspace)
    assert saved["stage_index"] == 1
    assert saved["all_completed"] is False
    assert saved["time_end"] is None
    assert saved["is_agent_exit"] is False
    assert saved["is_wait_human_check"] is False
    assert saved["stages_info"]["0"]["is_completed"] is True
    assert saved["stages_info"]["0"]["meta_data"] == {"journal": "journal-0"}
    assert saved["stages_info"]["1"]["is_completed"] is False
    assert saved["stages_info"]["1"]["fail_count"] == 0
    assert saved["stages_info"]["1"]["time_cost"] == 0.0
    assert saved["stages_info"]["1"]["meta_data"] == {}


def test_force_stage_rewind_rejects_changed_workflow_before_clearing_progress(monkeypatch, tmp_path):
    """A rewind must not erase the identity mismatch that prevents restoring unrelated work."""
    stages = [_FakeStage(index) for index in range(4)]
    stages[2].name = "changed-stage"
    cfg = _cfg()
    saved_info = _saved_info()
    saved_info["multi_agent"] = {}
    monkeypatch.setattr(vmanager, "get_root_stage", lambda *_args: _FakeRootStage(stages))
    manager = StageManager(str(tmp_path), cfg, _FakeAgent(cfg), tool_read_text=None,
                           ucagent_info=saved_info, force_stage_index=0,
                           force_stage_index_explicit=True, tool_inspect_file=[])

    with pytest.raises(ValueError, match="Saved workflow stages changed"):
        manager.init_stage()

    assert manager.ucagent_info == saved_info
    assert not (tmp_path / ".ucagent/ucagent_info.json").exists()
    assert all(stage.init_count == 0 for stage in stages)


def test_save_stage_info_persists_mission_name_and_exit_state(tmp_path):
    cfg = _cfg()
    cfg.mission.name = "Formal Coverage Mission"
    agent = _FakeAgent(cfg, is_exit=True)
    stage = _FakeStage(0)
    manager = StageManager(
        str(tmp_path),
        cfg,
        agent,
        tool_read_text=None,
        ucagent_info={},
        force_stage_index=0,
        tool_inspect_file=[],
    )
    manager.stages = [stage]
    manager.stage_index = 0
    manager.time_begin = 10.0
    manager.time_end = None

    manager.save_stage_info()

    saved = fc.load_ucagent_info(str(tmp_path))
    assert saved["mission_name"] == "Formal Coverage Mission"
    assert saved["is_agent_exit"] is True
    assert saved["all_completed"] is False


def _make_verify_stage(tmp_path, name, reference_files, parent=None):
    stage = VerifyStage.__new__(VerifyStage)
    stage.name = name
    stage.reference_file_patterns = list(reference_files)
    stage.reference_files = dict(reference_files)
    for path in reference_files:
        (tmp_path / path).write_text("Reference content")
    stage.parent = parent
    stage.force_unactive = False
    stage.skill_list = {}
    stage.workspace = str(tmp_path)
    stage.vmanager = None
    stage.is_skill_path = lambda _file_path: False
    return stage


def test_on_file_read_marks_only_the_current_stage_reference(tmp_path):
    root = _make_verify_stage(tmp_path, "root", {"shared.md": False, "root_only.md": False})
    parent = _make_verify_stage(tmp_path, "parent", {"shared.md": False}, parent=root)
    child = _make_verify_stage(tmp_path, "child", {"shared.md": False, "child_only.md": False}, parent=parent)
    manager = _FakeCurrentStageManager(child)
    root.vmanager = manager
    parent.vmanager = manager
    child.vmanager = manager

    child.on_file_read(True, "shared.md", "")

    assert root.reference_files["shared.md"] is False
    assert parent.reference_files["shared.md"] is False
    assert child.reference_files["shared.md"] is True
    assert root.reference_files["root_only.md"] is False
    assert child.reference_files["child_only.md"] is False


def test_tool_do_check_passes_stage_args_to_function():
    calls = []

    def check_func(timeout, **kwargs):
        calls.append((timeout, kwargs))
        return "ok"

    tool = ToolDoCheck().set_function(check_func)

    result = tool.invoke({
        "timeout": 12,
        "stage_args": {
            "metadata": {"item-1": "done"},
            "note": "extra",
            "detail": True,
        },
    })

    assert result == "ok"
    assert calls == [(
        12,
        {
            "stage_args": {
                "metadata": {"item-1": "done"},
                "note": "extra",
                "detail": True,
            },
        },
    )]


def test_mcp_check_preserves_stage_args():
    calls = []

    def check_func(timeout, **kwargs):
        calls.append((timeout, kwargs))
        return "ok"

    tool = ToolDoCheck().set_function(check_func)
    mcp_tool = to_mcp_tool(tool)

    result = asyncio.run(mcp_tool.run({
        "timeout": 13,
        "stage_args": {
            "metadata": {"item-2": "done"},
            "detail": False,
        },
    }, context=None))

    assert result == "ok"
    assert calls == [(
        13,
        {
            "stage_args": {
                "metadata": {"item-2": "done"},
                "detail": False,
            },
        },
    )]


def test_check_and_complete_schemas_expose_one_stage_args_object():
    expected_properties = {"timeout", "stage_args"}
    schemas = [
        ArgsDoCheck.model_json_schema(),
        to_mcp_tool(ToolDoCheck()).parameters,
        to_mcp_tool(ToolDoComplete()).parameters,
    ]

    for schema in schemas:
        assert set(schema["properties"]) == expected_properties
        assert schema["additionalProperties"] is False
        stage_arg_types = {
            item.get("type")
            for item in schema["properties"]["stage_args"]["anyOf"]
        }
        assert stage_arg_types == {"object", "string"}
        assert "is_complete" not in str(schema)
        assert "full_output" in schema["properties"]["stage_args"]["description"]


def test_check_arguments_accept_only_stage_args_json_object():
    structured = ArgsDoCheck.model_validate({
        "stage_args": {
            "metadata": {"group-a/item-a": "reviewed"},
            "results": {"group-a/item-a": "generated"},
            "items": [{"name": "overflow"}],
        },
    })

    assert structured.stage_args == {
        "metadata": {"group-a/item-a": "reviewed"},
        "results": {"group-a/item-a": "generated"},
        "items": [{"name": "overflow"}],
    }
    with pytest.raises(ValueError):
        ArgsDoCheck.model_validate({"metadata": {"item": "reviewed"}})


def test_check_accepts_json_string_stage_args_fallback():
    calls = []

    def check_func(timeout, **kwargs):
        calls.append((timeout, kwargs))
        return "ok"

    result = ToolDoCheck().set_function(check_func).invoke({
        "timeout": 15,
        "stage_args": '{"metadata":{"group-a/item-a":"reviewed"}}',
    })

    assert result == "ok"
    assert calls == [(
        15,
        {"stage_args": {"metadata": {"group-a/item-a": "reviewed"}}},
    )]


def test_mcp_check_accepts_json_string_stage_args_fallback():
    calls = []

    def check_func(timeout, **kwargs):
        calls.append((timeout, kwargs))
        return "ok"

    mcp_tool = to_mcp_tool(ToolDoCheck().set_function(check_func))
    result = asyncio.run(mcp_tool.run({
        "timeout": 16,
        "stage_args": '{"results":{"group-a/item-a":"generated"}}',
    }, context=None))

    assert result == "ok"
    assert calls == [(
        16,
        {"stage_args": {"results": {"group-a/item-a": "generated"}}},
    )]


def test_check_rejects_invalid_or_non_object_stage_args_string():
    tool = ToolDoCheck().set_function(lambda timeout, **kwargs: "not called")

    invalid_json = tool.invoke({"stage_args": "not-json"})
    json_array = tool.invoke({"stage_args": '[{"metadata":{}}]'})
    invalid_full_output = tool.invoke({"stage_args": {"full_output": "yes"}})
    invalid_timeout_string = tool.invoke({"stage_args": {"timeout": "long"}})
    invalid_timeout_negative = tool.invoke({"stage_args": {"timeout": -5}})
    invalid_timeout_boolean = tool.invoke({"stage_args": {"timeout": True}})
    reserved_is_complete = tool.invoke({"stage_args": {"is_complete": True}})

    assert "must contain a valid JSON object" in invalid_json
    assert "must be a JSON object or a string containing one" in json_array
    assert "stage_args.full_output must be a boolean" in invalid_full_output
    assert "stage_args.timeout must be a non-negative integer" in invalid_timeout_string
    assert "stage_args.timeout must be a non-negative integer" in invalid_timeout_negative
    assert "stage_args.timeout must be a non-negative integer" in invalid_timeout_boolean
    assert "reserved for internal dispatch" in reserved_is_complete
    assert "is_complete" in reserved_is_complete



def test_check_passes_stage_args_timeout_through_to_manager_function():
    calls = []

    def check_func(timeout, **kwargs):
        calls.append((timeout, kwargs))
        return "ok"

    result = ToolDoCheck().set_function(check_func).invoke({
        "timeout": 15,
        "stage_args": {"timeout": 5000, "metadata": {"item": "reviewed"}},
    })

    assert result == "ok"
    assert calls == [(
        15,
        {"stage_args": {"timeout": 5000, "metadata": {"item": "reviewed"}}},
    )]


def test_mcp_complete_preserves_stage_args():
    calls = []

    def complete_func(timeout, **kwargs):
        calls.append((timeout, kwargs))
        return "ok"

    tool = ToolDoComplete().set_function(complete_func)
    mcp_tool = to_mcp_tool(tool)
    result = asyncio.run(mcp_tool.run({
        "timeout": 14,
        "stage_args": {
            "results": {"item-3": "done"},
            "items": [{"name": "overflow"}],
            "detail": True,
        },
    }, context=None))

    assert result == "ok"
    assert calls == [(
        14,
        {
            "stage_args": {
                "results": {"item-3": "done"},
                "items": [{"name": "overflow"}],
                "detail": True,
            },
        },
    )]


def test_stage_manager_check_and_complete_forward_stage_args(tmp_path):
    """Resume final validation after recording a journal without losing stage arguments."""
    stage = _RecordingCheckStage(journal=None)
    next_stage = _RecordingCheckStage()
    manager = _bare_manager()
    manager.workspace = str(tmp_path)
    (tmp_path / ".ucagent").mkdir()
    status = tmp_path / ".ucagent/last_validation.json"
    manager.stage_index = 0
    manager.stages = [stage, next_stage]
    manager.last_check_info = None
    manager.llm_fail_suggestion = None
    manager.llm_pass_suggestion = None
    manager.all_completed = False
    manager.gen_fail_suggestion = lambda data: data
    manager.gen_pass_suggestion = lambda ck_info: ""
    manager._stage_complete = lambda _stage: None
    manager.save_stage_info = lambda: None

    def next_stage_func():
        manager.stage_index += 1
        manager.all_completed = manager.stage_index >= len(manager.stages)
        return None if manager.all_completed else manager.stages[manager.stage_index]

    manager.next_stage = next_stage_func

    check_ret = manager.check(9, stage_args={
        "full_output": True,
        "metadata": {"item": "check"},
        "detail": True,
    })
    missing_journal = manager.complete(10, stage_args={"full_output": True})
    assert json.loads(status.read_text())["passed"] is False
    assert missing_journal["complete"] is False
    assert "SetCurrentStageJournal" in missing_journal["error"]
    assert len(stage.calls) == 1
    stage.journal = "Recorded the current work and check results"
    complete_ret = manager.complete(10, stage_args={
        "full_output": True,
        "metadata": {"item": "complete"},
    })

    assert check_ret["check_pass"] is True
    assert complete_ret["complete"] is True
    event = json.loads(status.read_text())
    assert (event["operation"], event["stage_index"], event["passed"], event["diagnostic"]) == ("Complete", 0, True, {})
    assert manager.validation_revision == 2
    assert stage.calls == [
        {
            "stage_args": {"metadata": {"item": "check"}, "detail": True},
            "timeout": 9,
        },
        {
            "stage_args": {"metadata": {"item": "complete"}},
            "timeout": 10,
            "is_complete": True,
        },
    ]


@pytest.mark.parametrize("journal", [None, "Recorded summary"])
def test_check_success_prompts_for_missing_journal(journal):
    """Keep Check available without a journal and give the correct completion action."""
    stage = _RecordingCheckStage(journal=journal)
    manager = _bare_manager()
    manager.stage_index = 0
    manager.stages = [stage]
    manager.last_check_info = None

    result = manager.check(9, stage_args={"full_output": True})

    assert result["check_pass"] is True
    assert len(stage.calls) == 1
    assert manager.stage_index == 0
    assert stage.journal == journal
    assert ("SetCurrentStageJournal" in result["message"]) is (journal is None)
    assert "Complete" in result["message"]


@pytest.mark.parametrize("full_output", [False, True])
def test_complete_missing_journal_skips_validation_and_preserves_state(full_output):
    """Reject missing journals before validation, suggestions, or progress mutations."""
    stage = _RecordingCheckStage(journal=None)
    manager = _bare_manager()
    manager.stage_index = 0
    manager.stages = [stage]
    previous_result = {"check_pass": False, "check_info": "Previous diagnostic"}
    manager.last_check_info = previous_result
    manager.validation_revision = 7
    manager._repeat_failure_state = {0: {"count": 2}}
    manager.gen_pass_suggestion = lambda _data: pytest.fail("Must not request review")
    manager._stage_complete = lambda _stage: pytest.fail("Must not complete the stage")
    manager.next_stage = lambda: pytest.fail("Must not advance the stage")

    result = manager.complete(9, stage_args={"full_output": full_output})

    assert result["complete"] is False
    assert "SetCurrentStageJournal" in result["error"]
    assert stage.calls == []
    assert manager.stage_index == 0
    assert manager.last_check_info is previous_result
    assert manager.validation_revision == 7
    assert manager._repeat_failure_state == {0: {"count": 2}}


def test_disabling_pass_review_after_rejection_keeps_the_human_gate():
    """Retry Complete with the live stage flag and keep the two approval decisions independent."""
    class ReviewStage(_RecordingCheckStage):
        """Use the actual per-stage model decision for a passing deterministic check."""
        set_approved = VerifyStage.set_approved
        get_approved = VerifyStage.get_approved
        set_force_unactive = VerifyStage.set_force_unactive
        meta_set_llm_pass_suggestion = VerifyStage.meta_set_llm_pass_suggestion

    stage = ReviewStage()
    stage.meta_data = {}
    stage.need_pass_llm_suggestion = True
    stage.task_info = lambda: 'Review the current stage'
    stage.is_hmcheck_needed = lambda: True
    stage.get_hmcheck_state = lambda: (None, '')
    manager = _bare_manager()
    manager.stage_index = 0
    manager.stages = [stage]
    manager.agent = SimpleNamespace(_need_human=False)
    reviews = []

    def reject(messages, reviewed):
        """Record the model decision through the same interface as ApproveStagePass."""
        reviews.append(reviewed)
        manager.tool_stage_approve(False)
        return 'Missing evidence'

    manager.llm_pass_suggestion = SimpleNamespace(suggest=reject)
    assert 'Missing evidence' in manager.complete(9)['error']
    assert not manager.agent._need_human and not stage.get_approved()
    stage.need_pass_llm_suggestion = False
    retry = manager.complete(9)
    assert not retry['complete'] and manager.agent._need_human
    assert reviews == [stage] and len(stage.calls) == 2
    stage.need_pass_llm_suggestion = True
    assert 'Missing evidence' in manager.complete(9)['error']
    assert reviews == [stage, stage]


def test_complete_with_journal_still_requires_human_approval():
    """A recorded journal permits validation but does not authorize stage completion."""
    stage = _RecordingCheckStage()
    stage.is_hmcheck_needed = lambda: True
    stage.get_hmcheck_state = lambda: (None, "")
    manager = _bare_manager()
    manager.stage_index = 0
    manager.stages = [stage]
    manager.agent = SimpleNamespace(_need_human=False)
    manager.gen_pass_suggestion = lambda _data: ""
    manager._stage_complete = lambda _stage: pytest.fail("Human approval is required")
    manager.next_stage = lambda: pytest.fail("Human approval is required")

    result = manager.complete(9)

    assert result["complete"] is False
    assert len(stage.calls) == 1
    assert manager.stage_index == 0
    assert manager.agent._need_human is True



def test_stage_manager_merges_stage_args_timeout_budget():
    stage = _RecordingCheckStage()
    next_stage = _RecordingCheckStage()
    manager = _bare_manager()
    manager.stage_index = 0
    manager.stages = [stage, next_stage]
    manager.last_check_info = None
    manager.llm_fail_suggestion = None
    manager.llm_pass_suggestion = None
    manager.all_completed = False
    manager.gen_fail_suggestion = lambda data: data
    manager.gen_pass_suggestion = lambda ck_info: ""
    manager._stage_complete = lambda _stage: None
    manager.save_stage_info = lambda: None

    def next_stage_func():
        manager.stage_index += 1
        manager.all_completed = manager.stage_index >= len(manager.stages)
        return None if manager.all_completed else manager.stages[manager.stage_index]

    manager.next_stage = next_stage_func

    # A stage_args timeout grants the same budget as the tool parameter and
    # the larger value wins, so a longer caller-granted budget is never
    # truncated and a smaller one never shrinks the effective budget.
    manager.check(9, stage_args={
        "timeout": 5000,
        "metadata": {"item": "check"},
    })
    manager.check(600, stage_args={"timeout": 30})
    complete_ret = manager.complete(10, stage_args={"timeout": 77})

    assert complete_ret["complete"] is True
    assert stage.calls == [
        {"stage_args": {"metadata": {"item": "check"}}, "timeout": 5000},
        {"stage_args": {}, "timeout": 600},
        {"stage_args": {}, "timeout": 77, "is_complete": True},
    ]
    assert next_stage.calls == []


def test_verify_stage_expands_stage_args_at_checker_boundary(tmp_path):
    calls = []

    class _Checker:
        def check(self, **kwargs):
            calls.append(kwargs)
            return True, "ok"

    stage = VerifyStage.__new__(VerifyStage)
    stage.cfg = SimpleNamespace(skill=SimpleNamespace(enabled=False))
    stage.skill_list = {}
    stage.reference_file_patterns = []
    stage.reference_files = {}
    stage.output_files = []
    stage.workspace = str(tmp_path)
    stage._is_reached = False
    stage.check_pass = False
    stage.checker = [_Checker()]
    stage._checker = [SimpleNamespace(name="fake_checker")]
    stage.check_info = [None]
    stage.fail_count = 0
    stage.continue_fail_count = 0
    stage.succ_count = 0
    stage.is_batch_success = False

    passed, _info = stage._do_check(
        timeout=9,
        stage_args={
            "metadata": {"group-a/item-a": "done"},
            "detail": True,
        },
    )

    assert passed is True
    assert calls == [{
        "timeout": 9,
        "metadata": {"group-a/item-a": "done"},
        "detail": True,
    }]


def test_report_wrapper_promotes_nested_diagnostic_to_failure_summary():
    """Promote the explicit diagnostic while preserving its repair details."""
    diagnostic = {
        "error_code": "INDEX_MISMATCH",
        "error": "Index entries do not match the data files.",
        "details": {
            "repair_scope": ["index entries"],
        },
        "next_action": "Update the listed index entries, then call Check.",
    }
    wrapped = {"diagnostic": diagnostic, "report": {"cases": {}}, "stdout": "test output"}

    summary = StageManager._build_failure_summary(
        SimpleNamespace(name="index_validation"),
        [{
            "checker_name": "index_check",
            "checker_class": "ExampleChecker",
            "checked_in_last_run": True,
            "last_check_pass": False,
            "last_msg": wrapped,
        }],
        stage_index=22,
    )

    assert summary["error_code"] == "INDEX_MISMATCH"
    assert summary["details"] == diagnostic["details"]


def test_batch_review_diagnostic_preserves_full_tool_call():
    """Preserve nested tool arguments and explicit false flags in the summary."""
    diagnostic = {
        "error_code": "BATCH_REVIEW_REQUIRED",
        "error": "Review both records in a single batch.",
        "next_action": "Prepare and submit the complete batch, then call Check once.",
        "review_batch_call": {
            "tool": "ReviewPendingItems",
            "arguments": {
                "target_file": "output/items.json",
                "items": [
                    {
                        "item_id": "item-80",
                        "group_path": "group-a/items/80",
                        "source": "inputs/a.txt:3",
                        "receipt_id": "a" * 32,
                    },
                    {
                        "item_id": "item-90",
                        "group_path": "group-b/items/90",
                        "source": "inputs/b.txt:7",
                        "receipt_id": "b" * 32,
                    },
                ],
            },
        },
        "rerun_validation": False,
        "regenerate_inputs": False,
    }
    summary = StageManager._build_failure_summary(
        SimpleNamespace(name="review_records"),
        [{
            "checker_name": "review_check",
            "checker_class": "BatchReviewChecker",
            "checked_in_last_run": True,
            "last_check_pass": False,
            "last_msg": {
                "error": diagnostic["error"],
                "diagnostic": diagnostic,
            },
        }],
        stage_index=31,
    )

    assert summary["error_code"] == diagnostic["error_code"]
    assert summary["review_batch_call"] == diagnostic["review_batch_call"]
    assert summary["rerun_validation"] is False
    assert summary["regenerate_inputs"] is False


def test_check_failure_summary_precedes_verbose_diagnostics():
    class FailingStage:
        name = "validate_results"

        @staticmethod
        def do_check(**_kwargs):
            return False, [{
                "name": "ResultChecker",
                "checker_name": "test_check",
                "checker_class": "ResultChecker",
                "checked_in_last_run": True,
                "last_check_pass": False,
                "count_fail": 866,
                "last_msg": {
                    "STDOUT": "verbose validation output" * 5000,
                    "error": "Missing source at output/items.json:8.",
                    "diagnostic": {
                        "error_code": "SOURCE_MISSING",
                        "error": "Missing source at output/items.json:8.",
                        "observed": {"missing_sources": ["output/items.json:8"]},
                        "expected": "Every item has a source.",
                        "next_action": "Add the missing source and call `Check` again.",
                    },
                },
            }]

    manager = _bare_manager()
    manager.stage_index = 25
    manager.stages = [None] * 25 + [FailingStage()]
    manager.last_check_info = None
    manager.gen_fail_suggestion = lambda data: data

    result = manager.check(30)
    rendered = fc.make_llm_tool_ret(result)

    assert next(iter(result)) == "failure_summary"
    assert result["failure_summary"]["stage_index"] == 25
    assert result["failure_summary"]["failed_validation_gate_index"] == 0
    assert "checker" not in str(result["failure_summary"]).lower()
    assert result["failure_summary"]["error_code"] == "SOURCE_MISSING"
    assert "output/items.json:8" in result["failure_summary"]["error"]
    assert rendered.index("failure_summary:") < rendered.index("verbose validation output")


def test_line_map_failure_summary_preserves_concrete_repair_fields():
    class FailingStage:
        name = "functional_line_mapping_gap_analysis"

        @staticmethod
        def do_check(**_kwargs):
            return False, [{
                "name": "LineMapChecker",
                "checker_name": "functional_line_mapping_batch_check",
                "checker_class": "LineMapChecker",
                "checked_in_last_run": True,
                "last_check_pass": False,
                "last_msg": {
                    "error": "generic batch error",
                    "diagnostic": {
                        "error_code": "LINE_MAP_IGNORE_REASON_MISSING",
                        "error": "map.txt:5-5: IGNORE mapping requires a reason comment after '#'.",
                        "artifact": "out/line_map/map.txt",
                        "location": "out/line_map/map.txt:5-5",
                        "line_block": "docs/spec.md:1-10",
                        "observed": "IGNORE mapping requires a reason comment after '#'.",
                        "expected": "IGNORE/FC-*/CK-*: start-end # concrete reason.",
                        "next_action": "Add a concrete inline reason at 'out/line_map/map.txt:5-5', then call `Check` again.",
                    },
                    "invalid_mappings": [{
                        "line_block": "docs/spec.md:1-10@sha256=internal",
                        "details": {"error": "large duplicate diagnostics" * 100},
                    }],
                },
            }]

    manager = _bare_manager()
    manager.stage_index = 8
    manager.stages = [None] * 8 + [FailingStage()]
    manager.last_check_info = None
    manager.stage_need_llm_fail_suggestion = lambda _stage: False
    manager.gen_fail_suggestion = StageManager.gen_fail_suggestion.__get__(
        manager, StageManager
    )

    result = manager.check(30)
    summary = result["failure_summary"]

    assert summary["error_code"] == "LINE_MAP_IGNORE_REASON_MISSING"
    assert summary["error"].startswith("map.txt:5-5:")
    assert summary["artifact"] == "out/line_map/map.txt"
    assert summary["location"] == "out/line_map/map.txt:5-5"
    assert summary["line_block"] == "docs/spec.md:1-10"
    assert summary["next_action"].startswith("Add a concrete inline reason")
    assert "check_info" not in result
    assert "@sha256=" not in str(summary)


def test_line_map_failure_summary_keeps_complete_uncovered_content():
    uncovered_content = {
        3: "first uncovered requirement",
        4: "second uncovered requirement",
    }
    check_info = [{
        "checker_name": "functional_line_mapping_batch_check",
        "checker_class": "LineMapChecker",
        "checked_in_last_run": True,
        "last_check_pass": False,
        "last_msg": {
            "error_code": "LINE_MAP_UNCOVERED_LINES",
            "error": "docs/spec.md has 2 uncovered non-blank lines.",
            "artifact": "out/line_map/docs_spec_md_line_func_map.txt",
            "line_block": "docs/spec.md:1-10",
            "uncovered_line_count": 2,
            "uncovered_blocks": ["3-4"],
            "uncovered_content": uncovered_content,
            "next_action": "Add mappings for block 3-4, then call `Check` again.",
        },
    }]

    summary = StageManager._build_failure_summary(
        SimpleNamespace(name="functional_line_mapping_gap_analysis"),
        check_info,
        stage_index=8,
    )

    assert summary["error_code"] == "LINE_MAP_UNCOVERED_LINES"
    assert summary["uncovered_line_count"] == 2
    assert summary["uncovered_blocks"] == ["3-4"]
    assert summary["uncovered_content"] == uncovered_content
    assert summary["next_action"] == (
        "Add mappings for block 3-4, then call `Check` again."
    )


def test_check_reports_batch_advance_as_progress_not_failure():
    class BatchStage:
        name = "generate_items"
        is_batch_success = True

        @staticmethod
        def do_check(**_kwargs):
            return False, [{
                "name": "ItemBatchChecker",
                "checker_name": "item_batch_check",
                "checker_class": "ItemBatchChecker",
                "checked_in_last_run": True,
                "last_check_pass": False,
                "last_msg": {
                    "success": "The current batch completed.",
                    "current_batch": [{"id": "item-next"}],
                },
            }]

    manager = _bare_manager()
    manager.stage_index = 3
    manager.stages = [None] * 3 + [BatchStage()]
    manager.last_check_info = None
    manager.gen_fail_suggestion = lambda _data: pytest.fail(
        "batch progress must not invoke failure suggestions"
    )

    result = manager.check(30)

    assert result["check_pass"] is False
    assert "failure_summary" not in result
    assert result["progress_summary"]["status"] == "batch_advanced"
    assert result["progress_summary"]["validation_gate_index"] == 0
    assert "checker" not in str(result["progress_summary"]).lower()
    assert manager.last_check_info["check_info"][0]["checker_class"] == (
        "ItemBatchChecker"
    )
    assert "check_info" not in result
    assert result["progress_summary"]["progress"]["current_batch"] == [
        {"id": "item-next"}
    ]
    assert "not a gate failure" in result["progress_summary"]["diagnostic_note"]
    assert "Do not redo the completed batch" in result["action"]
    assert "check_info" not in result


def test_complete_reports_batch_advance_as_progress_not_failure():
    """Preserve batch progress responses when the completion journal is present."""
    class BatchStage(_RecordingCheckStage):
        """Expose a completed batch while retaining the journal prerequisite."""
        name = "batch_stage"
        is_batch_success = True

        @staticmethod
        def do_check(**_kwargs):
            return False, [{
                "name": "BatchChecker",
                "checker_name": "batch_check",
                "checker_class": "BatchChecker",
                "checked_in_last_run": True,
                "last_check_pass": False,
                "last_msg": {
                    "success": "The current batch completed.",
                    "current_batch": ["next-item"],
                },
            }]

    manager = _bare_manager()
    manager.stage_index = 1
    manager.stages = [None, BatchStage()]
    manager.last_check_info = None
    manager.gen_fail_suggestion = lambda _data: pytest.fail(
        "batch progress must not invoke failure suggestions"
    )

    result = manager.complete(30)

    assert result["complete"] is False
    assert result["check_pass"] is False
    assert result["message"] == "The current batch passed. Continue with the next batch."
    assert result["progress_summary"]["status"] == "batch_advanced"
    assert result["progress_summary"]["progress"]["current_batch"] == [
        "next-item"
    ]
    assert "failure_summary" not in result
    assert "check_info" not in result


def test_failure_summary_uses_current_run_not_historical_count_fail():
    check_info = [
        {
            "name": "HistoricalChecker",
            "checker_name": "historical_check",
            "checked_in_last_run": False,
            "last_check_pass": False,
            "count_fail": 100,
            "last_msg": {"error": "[Old Failure] stale diagnostic"},
        },
        {
            "name": "CurrentChecker",
            "checker_name": "current_check",
            "checked_in_last_run": True,
            "last_check_pass": False,
            "count_fail": 1,
            "last_msg": {
                "error": "[Current Failure] concrete current diagnostic",
                "diagnostic": {
                    "error_code": "CURRENT_FAILURE",
                    "error": "[Current Failure] concrete current diagnostic",
                    "next_action": "Fix current failure.",
                },
            },
        },
        None,
    ]

    summary = StageManager._build_failure_summary(
        SimpleNamespace(name="stage"), check_info, stage_index=7
    )

    assert summary["failed_validation_gate_index"] == 1
    assert summary["error_code"] == "CURRENT_FAILURE"
    assert summary["remaining_validation_gates_not_run"] == 1


def test_compact_check_result_preserves_unstructured_errors():
    """A plain error without a complete diagnostic must be returned intact."""
    result = {
        "check_pass": False,
        "check_info": [{"last_msg": {"error": "Missing run report"}}],
    }

    assert StageManager._compact_check_result(result) is result


def test_public_check_result_recursively_hides_validation_implementation_identity():
    """LLM-facing results must retain evidence without Python class identities."""

    internal = {
        "check_pass": False,
        "check_info": [{
            "name": "PrivateValidationClass",
            "checker_name": "configured_private_gate",
            "checker_class": "PrivateValidationClass",
            "last_msg": {
                "diagnostic": {
                    "error_code": "PUBLIC_ERROR",
                    "error": "tests/test_design.py::test_case failed",
                    "checker_name": "nested_private_gate",
                    "checker_class": "NestedPrivateValidationClass",
                    "artifact": "tests/test_design.py",
                    "next_action": "Repair the assertion and call Check again.",
                }
            },
        }],
    }

    public = StageManager._public_check_result(internal)

    assert internal["check_info"][0]["checker_class"] == "PrivateValidationClass"
    assert "checker" not in str(public).lower()
    assert public["check_info"][0]["last_msg"]["diagnostic"] == {
        "error_code": "PUBLIC_ERROR",
        "error": "tests/test_design.py::test_case failed",
        "artifact": "tests/test_design.py",
        "next_action": "Repair the assertion and call Check again.",
    }


def test_failure_summary_preserves_multiple_validation_issues():
    diagnostic = {
        "error_code": "INVALID_FUNCTION_NAMES",
        "error": "Found two invalid function names.",
        "observed": {
            "issue_count": 2,
            "issues": [
                "src/first.py:3-3: first is invalid",
                "src/second.py:8-8: second is invalid",
            ],
        },
        "expected": "Every function uses its stage-specific prefix.",
        "next_action": "Rename both functions, then call `Check` again.",
    }
    summary = StageManager._build_failure_summary(
        SimpleNamespace(name="validate_function_names"),
        [{
            "name": "FunctionNameChecker",
            "checker_name": "function_name_check",
            "checker_class": "FunctionNameChecker",
            "checked_in_last_run": True,
            "last_check_pass": False,
            "last_msg": {
                "error": diagnostic["error"],
                "diagnostic": diagnostic,
                "details": diagnostic["observed"]["issues"],
            },
        }],
        stage_index=12,
    )

    assert summary["error_code"] == "INVALID_FUNCTION_NAMES"
    assert summary["observed"] == diagnostic["observed"]
    assert summary["next_action"] == diagnostic["next_action"]


def test_failure_without_explicit_diagnostic_preserves_all_checker_output():
    """Preserve raw Check and Complete failures after satisfying completion prerequisites."""
    raw_message = {
        "error": "Input validation failed.",
        "details": [
            "Item names must start with item_",
            "Each item requires a value",
        ],
        "STDOUT": "full validation stdout",
        "STDERR": "full validation stderr",
    }

    class FailingStage(_RecordingCheckStage):
        """Return raw validation failure after the journal prerequisite is satisfied."""
        name = "validate_inputs"

        @staticmethod
        def do_check(**_kwargs):
            return False, [{
                "name": "ValidationChecker",
                "checker_name": "input_check",
                "checker_class": "ValidationChecker",
                "checked_in_last_run": True,
                "last_check_pass": False,
                "last_msg": raw_message,
            }]

    manager = _bare_manager()
    manager.stage_index = 19
    manager.stages = [None] * 19 + [FailingStage()]
    manager.last_check_info = None
    manager.gen_fail_suggestion = lambda _data: pytest.fail(
        "Raw Checker output must not be summarized by the manager"
    )

    result = manager.check(30)

    assert "failure_summary" not in result
    assert result["check_info"][0]["last_msg"] == raw_message
    assert "original `check_info`" in result["action"]
    assert "preserved without summarization" in result["action"]

    complete_result = manager.complete(30)
    assert "failure_summary" not in complete_result
    assert complete_result["check_info"][0]["last_msg"] == raw_message
    assert "call `Complete` again" in complete_result["action"]


def test_stage_args_full_output_preserves_raw_output_with_diagnostic(tmp_path):
    calls = []
    raw_message = {
        "error": "short error",
        "diagnostic": {
            "error_code": "EXPLICIT_FAILURE",
            "error": "A deterministic failure occurred.",
            "observed": {"item": "bad"},
            "expected": {"item": "good"},
            "next_action": "Fix the item, then call `Check` again.",
            "checker_specific_context": {
                "candidates": ["tests/test_a.py::test_a"],
            },
        },
        "STDOUT": "complete raw output",
    }

    class FailingStage:
        name = "diagnostic_stage"

        @staticmethod
        def do_check(**kwargs):
            calls.append(kwargs)
            return False, [{
                "name": "ExplicitChecker",
                "checker_name": "explicit_check",
                "checker_class": "ExplicitChecker",
                "checked_in_last_run": True,
                "last_check_pass": False,
                "last_msg": raw_message,
            }]

    manager = _bare_manager()
    manager.stage_index = 0
    manager.stages = [FailingStage()]
    manager.last_check_info = None
    manager.gen_fail_suggestion = lambda _data: pytest.fail(
        "full_output must bypass compact or generated suggestions"
    )
    manager.workspace = str(tmp_path)
    (tmp_path / ".ucagent").mkdir()

    result = manager.check(30, stage_args={
        "full_output": True,
        "metadata": {"item-a": "done"},
    })

    assert result["failure_summary"]["error_code"] == "EXPLICIT_FAILURE"
    assert result["failure_summary"]["checker_specific_context"] == {
        "candidates": ["tests/test_a.py::test_a"],
    }
    assert result["check_info"][0]["last_msg"] == raw_message
    event = json.loads((tmp_path / ".ucagent/last_validation.json").read_text())
    assert (event["operation"], event["stage_index"], event["passed"]) == ("Check", 0, False)
    assert event["diagnostic"] == {"error_code": "EXPLICIT_FAILURE", "failed_validation_gate_index": 0,
                                   "next_action": raw_message["diagnostic"]["next_action"]}
    assert "complete raw output" not in str(event) and "item-a" not in str(event)
    assert calls == [{
        "timeout": 30,
        "stage_args": {"metadata": {"item-a": "done"}},
    }]


def test_complete_stage_args_full_output_preserves_raw_diagnostic():
    """Keep the full failure response when final validation follows journal preflight."""
    raw_message = {
        "error": "short error",
        "diagnostic": {
            "error_code": "EXPLICIT_COMPLETE_FAILURE",
            "error": "A deterministic completion failure occurred.",
            "next_action": "Fix the item, then call `Complete` again.",
        },
        "STDERR": "complete raw stderr",
    }

    class FailingStage(_RecordingCheckStage):
        """Retain full completion diagnostics with an existing journal."""
        name = "diagnostic_stage"

        @staticmethod
        def do_check(**kwargs):
            assert kwargs == {
                "timeout": 30,
                "stage_args": {},
                "is_complete": True,
            }
            return False, [{
                "name": "ExplicitChecker",
                "checker_name": "explicit_check",
                "checker_class": "ExplicitChecker",
                "checked_in_last_run": True,
                "last_check_pass": False,
                "last_msg": raw_message,
            }]

    manager = _bare_manager()
    manager.stage_index = 0
    manager.stages = [FailingStage()]
    manager.last_check_info = None
    manager.gen_fail_suggestion = lambda _data: pytest.fail(
        "full_output must bypass compact or generated suggestions"
    )

    result = manager.complete(30, stage_args={"full_output": True})

    assert result["failure_summary"]["error_code"] == (
        "EXPLICIT_COMPLETE_FAILURE"
    )
    assert result["check_info"][0]["last_msg"] == raw_message


def test_disabled_fail_suggestion_omits_duplicate_check_info():
    manager = _bare_manager()
    manager.stage_index = 0
    manager.stages = [
        SimpleNamespace(
            name="process_items_in_batch",
            need_fail_llm_suggestion=False,
        )
    ]
    manager.llm_fail_suggestion = None
    raw_result = {
        "failure_summary": {"error": "[Current Failure] repair this"},
        "check_pass": False,
        "action": "repair this",
        "check_info": [
            {
                "last_msg": {
                    "error": "[Current Failure] repair this",
                    "STDOUT": "duplicate verbose output" * 100,
                }
            }
        ],
    }

    compact = manager.gen_fail_suggestion(raw_result)

    assert compact == {
        "failure_summary": {"error": "[Current Failure] repair this"},
        "check_pass": False,
        "action": "repair this",
    }
    assert "check_info" not in compact


def test_enabled_fail_suggestion_cannot_replace_checker_diagnostic():
    stage = SimpleNamespace(
        name="diagnostic_stage",
        meta_set_llm_fail_suggestion=lambda suggestion: setattr(
            stage, "saved_suggestion", suggestion
        ),
    )
    manager = _bare_manager()
    manager.stage_index = 0
    manager.stages = [stage]
    manager.stage_need_llm_fail_suggestion = lambda _stage: True
    manager.llm_fail_suggestion = object()
    manager.gen_llm_suggestion = lambda *_args, **_kwargs: "refined action"
    raw_result = {
        "failure_summary": {
            "error_code": "CHECKER_AUTHORED",
            "error": "Checker-authored error",
            "next_action": "Checker-authored action",
        },
        "check_pass": False,
        "action": "Checker-authored action",
        "check_info": [{"last_msg": {"STDOUT": "duplicate output"}}],
    }

    result = manager.gen_fail_suggestion(raw_result)

    assert result["failure_summary"] == raw_result["failure_summary"]
    assert result["action"] == "refined action"
    assert "check_info" not in result
    assert stage.saved_suggestion == "refined action"


def test_verify_stage_marks_only_current_checker_as_run():
    class StubChecker:
        def __init__(self, passed, message):
            self.passed = passed
            self.message = message

        def check(self, *_args, **_kwargs):
            return self.passed, self.message

    stage = VerifyStage.__new__(VerifyStage)
    stage.cfg = SimpleNamespace(skill=SimpleNamespace(enabled=False))
    stage.skill_list = {}
    stage._is_reached = False
    stage.reference_file_patterns = []
    stage.reference_files = {}
    stage.output_files = []
    stage.workspace = ""
    stage.checker = [StubChecker(False, {"error": "current"}), StubChecker(True, "unused")]
    stage._checker = [SimpleNamespace(name="current"), SimpleNamespace(name="later")]
    stage.check_info = [
        {
            "name": "OldChecker",
            "checker_name": "old",
            "checker_class": "OldChecker",
            "checked_in_last_run": True,
            "last_check_pass": False,
            "last_msg": {"error": "old"},
            "count_pass": 0,
            "count_fail": 5,
            "count_check": 5,
        },
        {
            "name": "LaterChecker",
            "checker_name": "later",
            "checker_class": "LaterChecker",
            "checked_in_last_run": True,
            "last_check_pass": True,
            "last_msg": "previous",
            "count_pass": 1,
            "count_fail": 0,
            "count_check": 1,
        },
    ]
    stage.is_batch_success = False
    stage.fail_count = 0
    stage.continue_fail_count = 0
    stage.succ_count = 0

    passed, check_info = stage._do_check()

    assert passed is False
    assert check_info[0]["checked_in_last_run"] is True
    assert check_info[0]["last_check_pass"] is False
    assert check_info[0]["last_msg"] == {"error": "current"}
    assert check_info[1]["checked_in_last_run"] is False
    assert check_info[1]["count_check"] == 1


def _make_output_gate_stage(tmp_path, checker, output_files):
    stage = VerifyStage.__new__(VerifyStage)
    stage.name = "generic-output-stage"
    stage.cfg = SimpleNamespace(skill=SimpleNamespace(enabled=False))
    stage.skill_list = {}
    stage.force_use_skill = False
    stage._is_reached = False
    stage.reference_file_patterns = []
    stage.reference_files = {}
    stage.output_files = output_files
    stage.workspace = str(tmp_path)
    stage.checker = [checker]
    stage._checker = [SimpleNamespace(name="configured_check")]
    stage.check_info = [None]
    stage.is_batch_success = False
    stage.fail_count = 0
    stage.continue_fail_count = 0
    stage.succ_count = 0
    stage.last_do_check_info_pass = None
    stage.last_do_check_info_fail = None
    return stage


def test_verify_stage_checker_diagnostic_precedes_missing_output_gate(tmp_path):
    class LineMapLikeChecker:
        def check(self, **_kwargs):
            return False, {
                "error_code": "LINE_MAP_FILE_MISSING",
                "error": "The current mapping file is missing.",
                "artifact": "resolved/line_map/docs_spec_md_line_func_map.txt",
                "line_block": "docs/spec.md:1-10",
                "expected": "Create the canonical mapping file for this line block.",
                "next_action": (
                    "Create 'resolved/line_map/docs_spec_md_line_func_map.txt', "
                    "then call `Check` again."
                ),
                "current_line_block_contents": [{
                    "line_block": "docs/spec.md:1-10",
                    "map_file": "resolved/line_map/docs_spec_md_line_func_map.txt",
                }],
            }

    stage = _make_output_gate_stage(
        tmp_path,
        LineMapLikeChecker(),
        ["resolved/line_map/*_line_func_map.txt"],
    )

    passed, check_info = stage._do_check()

    assert passed is False
    assert len(check_info) == 1
    assert check_info[0]["checker_name"] == "configured_check"
    assert check_info[0]["last_msg"]["current_line_block_contents"][0][
        "map_file"
    ] == "resolved/line_map/docs_spec_md_line_func_map.txt"
    summary = StageManager._build_failure_summary(
        stage,
        check_info,
        stage_index=5,
    )
    assert summary["failed_validation_gate_index"] == 0
    assert "checker" not in str(summary).lower()
    assert summary["error_code"] == "LINE_MAP_FILE_MISSING"
    assert summary["artifact"] == (
        "resolved/line_map/docs_spec_md_line_func_map.txt"
    )
    assert summary["line_block"] == "docs/spec.md:1-10"
    assert summary["next_action"].startswith(
        "Create 'resolved/line_map/docs_spec_md_line_func_map.txt'"
    )


def test_output_gate_reports_all_resolved_patterns_and_matches(tmp_path):
    class PassingChecker:
        def check(self, **_kwargs):
            return True, "ok"

    (tmp_path / "resolved").mkdir()
    (tmp_path / "resolved" / "ready.md").write_text("ready\n", encoding="utf-8")
    output_files = [
        "resolved/ready.md",
        "resolved/line_map/*_line_func_map.txt",
        "resolved/reports/*.json",
    ]
    stage = _make_output_gate_stage(
        tmp_path,
        PassingChecker(),
        output_files,
    )
    manager = _bare_manager()
    manager.stage_index = 0
    manager.stages = [stage]
    manager.last_check_info = None
    manager.gen_fail_suggestion = lambda data: data

    result = manager.check(30)
    summary = result["failure_summary"]

    assert result["check_pass"] is False
    assert result["check_info"][-1]["last_msg"]["error"] == summary["error"]
    assert summary["failed_validation_gate_index"] == 1
    assert summary["error_code"] == "OUTPUT_FILE_PATTERN_MISSING"
    assert summary["remaining_validation_gates_not_run"] == 0
    assert "2 of 3" in summary["error"]
    assert "resolved/line_map/*_line_func_map.txt" in summary["error"]
    assert "resolved/reports/*.json" in summary["error"]
    assert summary["observed"]["matches_by_pattern"] == {
        "resolved/ready.md": ["resolved/ready.md"],
        "resolved/line_map/*_line_func_map.txt": [],
        "resolved/reports/*.json": [],
    }
    assert summary["observed"]["workspace"] == str(tmp_path)
    assert summary["expected"]["required_patterns"] == output_files
    assert summary["expected"]["missing_patterns"] == output_files[1:]
    assert "literal '*'" in summary["next_action"]
    assert summary["next_action"].endswith("Then call `Check` again.")


def test_output_gate_complete_failure_names_complete_as_next_action(tmp_path):
    class PassingChecker:
        def check(self, **_kwargs):
            return True, "ok"

    stage = _make_output_gate_stage(
        tmp_path,
        PassingChecker(),
        ["resolved/final.md"],
    )

    passed, check_info = stage._do_check(is_complete=True)

    assert passed is False
    diagnostic = check_info[-1]["last_msg"]["diagnostic"]
    assert diagnostic["error_code"] == "OUTPUT_FILE_PATTERN_MISSING"
    assert diagnostic["next_action"].endswith("Then call `Complete` again.")


def _make_precheck_gate_stage(tmp_path, checkers):
    stage = VerifyStage.__new__(VerifyStage)
    stage.name = "generic-precheck-stage"
    stage.cfg = SimpleNamespace(skill=SimpleNamespace(enabled=True))
    stage.skill_list = {}
    stage.force_use_skill = False
    stage._is_reached = False
    stage.reference_file_patterns = []
    stage.reference_files = {}
    stage.output_files = []
    stage.workspace = str(tmp_path)
    stage.checker = checkers
    stage._checker = [
        SimpleNamespace(name=f"configured_check_{index}")
        for index, _checker in enumerate(checkers)
    ]
    stage.check_info = [None] * len(checkers)
    stage.is_batch_success = False
    stage.fail_count = 0
    stage.continue_fail_count = 0
    stage.succ_count = 0
    stage.last_do_check_info_pass = None
    stage.last_do_check_info_fail = None
    stage.meta_data = {}
    return stage


class _RecordingChecker:
    def __init__(self, calls, name):
        self.calls = calls
        self.name = name

    def check(self, **kwargs):
        self.calls.append((self.name, kwargs))
        return True, "ok"


def test_filtered_skills_are_optional_only_for_non_forced_stages(tmp_path):
    """Missing optional skills may be filtered; required skills and path checks still apply."""
    stage = _make_verify_stage(tmp_path, 'sample', {})
    stage.cfg = SimpleNamespace(skill=SimpleNamespace(enabled=True))
    stage.force_use_skill = False
    assert stage._init_skill_list(['ext/demo/missing']) == {}
    with pytest.raises(ValueError, match='outside'):
        stage._init_skill_list(['../outside'])
    stage.force_use_skill = True
    with pytest.raises(ValueError, match='not found'):
        stage._init_skill_list(['ext/demo/missing'])


def test_optional_skill_usage_does_not_block_check_or_complete(tmp_path):
    calls = []
    stage = _make_precheck_gate_stage(
        tmp_path, [_RecordingChecker(calls, "checker")]
    )
    stage.skill_list = {"example/optional-skill": [False, False, False]}

    check_pass, _check_info = stage._do_check()
    complete_pass, _complete_info = stage._do_check(is_complete=True)

    assert check_pass is True
    assert complete_pass is True
    assert calls == [
        ("checker", {}),
        ("checker", {"is_complete": True}),
    ]


def test_stage_without_configured_skills_skips_skill_usage_gate(tmp_path):
    calls = []
    stage = _make_precheck_gate_stage(
        tmp_path, [_RecordingChecker(calls, "checker")]
    )
    stage.force_use_skill = True
    stage.cfg.skill.general_skill_list = ["example/general-optional"]

    check_pass, _check_info = stage._do_check()
    complete_pass, _complete_info = stage._do_check(is_complete=True)

    assert check_pass is True
    assert complete_pass is True
    assert calls == [
        ("checker", {}),
        ("checker", {"is_complete": True}),
    ]

    stage.task_list = []
    stage.output_files = []
    stage.parent = None
    stage.substages = []
    stage.need_human_check = False
    stage.title = lambda: "generic-precheck-stage"
    stage.task = lambda: []
    assert "skill_list" not in stage.task_info()

    manager = _bare_manager()
    manager.stage_index = 0
    manager.stages = [stage]
    assert manager.set_current_stage_skill_usage({}) == (
        "No stage-specific Skill usage needs to be recorded."
    )


def test_status_omits_skill_list_for_stage_without_configured_skills(tmp_path):
    stage = _make_precheck_gate_stage(tmp_path, [])
    stage.title = lambda: "generic-precheck-stage"
    stage.is_reached = lambda: False
    stage.is_skipped = lambda: False
    stage.get_time_start_str = lambda: ""
    stage.get_time_end_str = lambda: ""
    stage.get_time_cost_str = lambda: "0s"
    stage.is_completed = lambda: False
    stage.is_hmcheck_needed = lambda: False
    stage.task_info = lambda: {}

    manager = _bare_manager()
    manager.mission = SimpleNamespace(name="mission")
    manager.stages = [stage]
    manager.stage_index = 0
    manager.cfg = stage.cfg
    manager.last_check_info = None
    manager.stage_need_llm_fail_suggestion = lambda _stage: False
    manager.stage_need_llm_pass_suggestion = lambda _stage: False

    status = manager.status()

    assert "skill_list" not in status["stage_list"][0]


def test_status_keeps_skill_list_for_configured_stage_skill(tmp_path):
    stage = _make_precheck_gate_stage(tmp_path, [])
    stage.title = lambda: "skill-stage"
    stage.skill_list = {"example/example": [False, False, False]}
    stage.is_reached = lambda: False
    stage.is_skipped = lambda: False
    stage.get_time_start_str = lambda: ""
    stage.get_time_end_str = lambda: ""
    stage.get_time_cost_str = lambda: "0s"
    stage.is_completed = lambda: False
    stage.is_hmcheck_needed = lambda: False
    stage.task_info = lambda: {}

    manager = _bare_manager()
    manager.mission = SimpleNamespace(name="mission")
    manager.stages = [stage]
    manager.stage_index = 0
    manager.cfg = stage.cfg
    manager.last_check_info = None
    manager.stage_need_llm_fail_suggestion = lambda _stage: False
    manager.stage_need_llm_pass_suggestion = lambda _stage: False

    status = manager.status()

    assert status["stage_list"][0]["skill_list"] == ["example/example"]


def test_set_skill_usage_skips_injected_stage_skills_when_support_disabled(tmp_path):
    stage = _make_precheck_gate_stage(tmp_path, [])
    stage.skill_list = {"example/required-skill": [False, False, False]}
    stage.cfg.skill.enabled = False
    manager = _bare_manager()
    manager.stage_index = 0
    manager.stages = [stage]

    assert manager.set_current_stage_skill_usage({}) == (
        "Skill support is disabled; no stage-specific Skill usage needs to be recorded."
    )


def test_forced_skill_usage_does_not_block_intermediate_check(tmp_path):
    calls = []
    stage = _make_precheck_gate_stage(
        tmp_path, [_RecordingChecker(calls, "checker")]
    )
    stage.skill_list = {"example/required-skill": [False, False, False]}
    stage.force_use_skill = True

    passed, _check_info = stage._do_check()

    assert passed is True
    assert calls == [("checker", {})]


def test_skill_readiness_diagnostic_keeps_successful_check_intact(tmp_path):
    """Inspecting completion readiness cannot revoke the Check needed by SetSkillUsage."""
    calls = []
    stage = _make_precheck_gate_stage(tmp_path, [_RecordingChecker(calls, "checker")])
    stage.skill_list = {"example/required-skill": [False, False, False]}
    stage.force_use_skill = True
    assert stage._do_check()[0]
    assert stage.check_pass
    assert stage.skill_usage_diagnostic()["error_code"] == "SKILL_USAGE_INCOMPLETE"
    assert stage.check_pass and calls == [("checker", {})]
    stage.cfg.skill.enabled = False
    assert stage.skill_usage_diagnostic() is None and stage.check_pass


def test_forced_skill_usage_complete_failure_is_named_and_actionable(tmp_path):
    """Report missing forced Skill evidence once the completion journal is recorded."""
    calls = []
    stage = _make_precheck_gate_stage(
        tmp_path,
        [
            _RecordingChecker(calls, "first"),
            _RecordingChecker(calls, "second"),
        ],
    )
    stage.skill_list = {
        "example/required-a": [True, False, False],
        "example/required-b": [False, True, False],
    }
    stage.force_use_skill = True
    stage.meta_set_journal("Implementation reviewed; required Skill evidence remains incomplete")
    stage.cfg.skill.general_skill_list = ["example/general-optional"]
    manager = _bare_manager()
    manager.stage_index = 3
    manager.stages = [None, None, None, stage]
    manager.last_check_info = None
    manager.gen_fail_suggestion = lambda data: data

    result = manager.complete(30)
    summary = result["failure_summary"]

    assert result["check_pass"] is False
    assert calls == []
    assert summary["failed_validation_gate_index"] == 0
    assert summary["error_code"] == "SKILL_USAGE_INCOMPLETE"
    assert summary["remaining_validation_gates_not_run"] == 2
    assert summary["observed"]["incomplete_skills"] == {
        "example/required-a": {"list": True, "read": False, "use": False},
        "example/required-b": {"list": False, "read": True, "use": False},
    }
    assert summary["expected"]["applied_method_usage"] == {
        "example/required-a": {"list": True, "read": True, "use": True},
        "example/required-b": {"list": True, "read": True, "use": True},
    }
    assert summary["expected"]["no_applicable_usage"] == {
        "example/required-a": {
            "list": True,
            "read": True,
            "use": False,
            "reason": "Explain why this checked stage has no applicable object.",
        },
        "example/required-b": {
            "list": True,
            "read": True,
            "use": False,
            "reason": "Explain why this checked stage has no applicable object.",
        },
    }
    assert "example/general-optional" not in str(summary)
    assert "checker" not in str(summary).lower()
    assert 'SetSkillUsage(skill_usage={"example/required-a"' in summary[
        "next_action"
    ]
    assert "no applicable object" in summary["next_action"]
    assert "no script or artifact mutation is needed" in summary["next_action"]
    assert '"list": true, "read": true, "use": true' in summary["next_action"]
    assert summary["next_action"].endswith("finish the current authorized stage.")


def test_complete_reaches_checker_after_forced_skill_usage_is_complete(tmp_path):
    calls = []
    stage = _make_precheck_gate_stage(
        tmp_path, [_RecordingChecker(calls, "checker")]
    )
    stage.skill_list = {"example/required-skill": [True, True, True]}
    stage.force_use_skill = True
    stage.meta_data = {}
    stage.meta_set_skill_usage(stage.get_skill_usage(), validated=True)

    passed, _check_info = stage._do_check(is_complete=True)

    assert passed is True
    assert calls == [("checker", {"is_complete": True})]


def test_complete_accepts_validated_no_applicable_skill_outcome(tmp_path):
    calls = []
    stage = _make_precheck_gate_stage(
        tmp_path, [_RecordingChecker(calls, "checker")]
    )
    stage.skill_list = {"example/review-items": [True, True, False]}
    stage.force_use_skill = True
    stage.desc = "generic stage"
    stage.task_list = []
    stage.meta_set_skill_usage(
        stage.get_skill_usage(),
        validated=True,
        reasons={
            "example/review-items": "No pending items require review.",
        },
    )

    passed, _check_info = stage._do_check(is_complete=True)
    assert passed is True
    assert calls == [("checker", {"is_complete": True})]
    assert stage.is_skill_usage_validated() is True


def test_complete_requires_set_skill_usage_validation_after_evidence(tmp_path):
    calls = []
    stage = _make_precheck_gate_stage(
        tmp_path, [_RecordingChecker(calls, "checker")]
    )
    stage.skill_list = {"example/required-skill": [True, True, True]}
    stage.force_use_skill = True

    passed, check_info = stage._do_check(is_complete=True)

    assert passed is False
    assert calls == []
    diagnostic = check_info[0]["last_msg"]["diagnostic"]
    assert diagnostic["error_code"] == "SKILL_USAGE_NOT_VALIDATED"
    assert diagnostic["observed"]["incomplete_skills"] == {}
    assert "call `SetSkillUsage" in diagnostic["next_action"]


def test_reference_file_gate_reports_all_files_and_exact_retry_tool(tmp_path):
    calls = []
    stage = _make_precheck_gate_stage(
        tmp_path,
        [
            _RecordingChecker(calls, "first"),
            _RecordingChecker(calls, "second"),
        ],
    )
    stage.reference_files = {
        "guide_doc/first.md": False,
        "guide_doc/already-read.md": True,
        "spec/second.md": False,
    }
    stage.reference_file_patterns = list(stage.reference_files)
    for name in stage.reference_files:
        target = tmp_path / name
        target.parent.mkdir(exist_ok=True)
        target.write_text("Reference content")
    manager = _bare_manager()
    manager.stage_index = 4
    manager.stages = [None, None, None, None, stage]
    manager.last_check_info = None
    manager.gen_fail_suggestion = lambda data: data

    result = manager.check(30)
    summary = result["failure_summary"]

    assert calls == []
    assert summary["failed_validation_gate_index"] == 0
    assert summary["error_code"] == "REFERENCE_FILES_UNREAD"
    assert summary["remaining_validation_gates_not_run"] == 2
    assert summary["observed"]["unread_files"] == [
        "guide_doc/first.md",
        "spec/second.md",
    ]
    assert "ReadTextFile(path='guide_doc/first.md')" in summary["next_action"]
    assert "ReadTextFile(path='spec/second.md')" in summary["next_action"]
    assert "then call `Check` again." in summary["next_action"]
    assert "backend-native read/edit tools do not count" in summary["next_action"]
    assert "`Complete`" not in summary["next_action"]

    passed, complete_info = stage._do_check(is_complete=True)
    assert passed is False
    complete_diagnostic = complete_info[0]["last_msg"]["diagnostic"]
    assert "then call `Complete` again." in complete_diagnostic["next_action"]
    assert "`Check`" not in complete_diagnostic["next_action"]


def test_invalid_direct_stage_args_uses_named_gate(tmp_path):
    calls = []
    stage = _make_precheck_gate_stage(
        tmp_path, [_RecordingChecker(calls, "checker")]
    )

    passed, check_info = stage._do_check(stage_args=["not", "an", "object"])
    summary = StageManager._build_failure_summary(
        stage, check_info, stage_index=2
    )

    assert passed is False
    assert calls == []
    assert summary["failed_validation_gate_index"] == 0
    assert summary["error_code"] == "STAGE_ARGS_INVALID"
    assert summary["remaining_validation_gates_not_run"] == 1
    assert summary["observed"] == {"type": "list"}
    assert summary["next_action"].startswith("Call `Check` again")


def test_current_tips_distinguish_optional_and_forced_skills(tmp_path):
    stage = SimpleNamespace(
        force_use_skill=False,
        skill_list={"example/example-skill": [False, False, False]},
        reference_files={},
        detail=lambda: {"name": "generic-stage"},
    )
    manager = _bare_manager()
    manager.stage_index = 0
    manager.stages = [stage]
    manager.workspace = str(tmp_path)
    manager.cfg = Config(
        {
            "skill": {
                "no_applicable_examples": {
                    "ext/example/review-items": (
                        "For example, when no items require review: "
                        "{\"ext/example/review-items\": {\"list\": true, "
                        "\"read\": true, \"use\": false, \"reason\": \"No pending items require review.\"}}."
                    ),
                },
            },
        }
    )
    manager.mission = SimpleNamespace(
        name="mission",
        get_value=lambda _key: None,
    )
    manager.force_todo = False
    manager.todo_panel = None

    optional_tips = manager.get_current_tips()
    stage.force_use_skill = True
    forced_tips = manager.get_current_tips()

    assert "Optional Skills available" in optional_tips
    assert "non-use does not block Check or Complete" in optional_tips
    assert "requires the following Skills" in forced_tips
    assert (
        "ListSkill -> ReadTextFile(SKILL.md) -> perform the Skill method"
        in forced_tips
    )
    assert "-> Check -> SetSkillUsage -> Complete" in forced_tips
    assert "use=false with a nonempty reason" in forced_tips
    assert "No pending items require review" not in forced_tips

    stage.skill_list = {
        "ext/example/review-items": [False, False, False]
    }
    review_tips = manager.get_current_tips()

    assert '"use": false' in review_tips
    assert "No pending items require review" in review_tips


def test_passing_check_records_text_skill_use_only_after_list_and_read(tmp_path):
    calls = []
    stage = _make_precheck_gate_stage(
        tmp_path, [_RecordingChecker(calls, "checker")]
    )
    stage.skill_list = {"example/required-skill": [False, False, False]}
    stage.force_use_skill = True
    os.makedirs(
        os.path.join(
            fc.get_workspace_skill_root(str(tmp_path)),
            "example/required-skill",
        )
    )
    open(
        os.path.join(
            fc.get_workspace_skill_root(str(tmp_path)),
            "example/required-skill/SKILL.md",
        ),
        "w",
        encoding="utf-8",
    ).close()
    manager = _bare_manager()
    manager.workspace = str(tmp_path)
    manager.stage_index = 0
    manager.stages = [stage]
    manager.last_check_info = None
    manager.validation_revision = 0
    manager.gen_fail_suggestion = lambda data: data
    save_calls = []
    manager.save_stage_info = lambda: save_calls.append(True)

    first_result = manager.check(30)

    assert first_result["check_pass"] is True
    assert stage.skill_list["example/required-skill"] == [False, False, False]
    assert save_calls == []

    stage.set_usage_skill_list(
        "example/required-skill", listed=True, read=True
    )
    second_result = manager.check(30)

    assert second_result["check_pass"] is True
    assert stage.skill_list["example/required-skill"] == [True, True, False]
    assert save_calls == []

    result = manager.set_current_stage_skill_usage({
        "example/required-skill": {"list": True, "read": True, "use": True},
    })

    assert result == "All required stage Skills have complete usage evidence."
    assert stage.skill_list["example/required-skill"] == [True, True, True]
    assert save_calls == [True]


def test_skill_read_evidence_is_persisted_only_for_real_skill_directory(tmp_path):
    stage = _make_precheck_gate_stage(tmp_path, [])
    stage.skill_list = {"example/required-skill": [False, False, False]}
    stage.force_unactive = False
    save_calls = []
    manager = SimpleNamespace(
        get_current_stage=lambda: stage,
        save_stage_info=lambda: save_calls.append(True),
    )
    stage.vmanager = manager

    stage.on_file_read(
        True,
        ".ucagent/skills-shadow/example/required-skill/SKILL.md",
        "shadow",
    )
    assert stage.skill_list["example/required-skill"] == [False, False, False]
    assert save_calls == []

    stage.on_file_read(
        True,
        ".ucagent/skills/example/required-skill/SKILL.md",
        "real",
    )
    assert stage.skill_list["example/required-skill"] == [False, True, False]
    assert save_calls == [True]

    stage.skill_list["example/required-skill"] = [False, False, False]
    stage.on_file_read(
        True,
        os.path.join(
            fc.get_workspace_skill_root(str(tmp_path)),
            "example/required-skill/SKILL.md",
        ),
        "real absolute path",
    )
    assert stage.skill_list["example/required-skill"] == [False, True, False]
    assert save_calls == [True, True]


def test_set_skill_usage_records_optional_non_use_without_requiring_all(tmp_path):
    stage = _make_precheck_gate_stage(tmp_path, [])
    stage.skill_list = {
        "example/used-skill": [False, False, False],
        "example/unused-skill": [False, False, False],
    }
    manager = _bare_manager()
    manager.workspace = str(tmp_path)
    manager.stage_index = 0
    manager.stages = [stage]
    manager.save_stage_info = lambda: None
    stage.set_usage_skill_list(
        "example/used-skill", listed=True, read=True, used=True
    )
    stage.check_pass = True

    result = manager.set_current_stage_skill_usage({
        "example/used-skill": {"list": True, "read": True, "use": True},
    })

    assert "Optional stage Skill usage was recorded" in result
    assert stage.skill_list == {
        "example/used-skill": [True, True, True],
        "example/unused-skill": [False, False, False],
    }


def test_set_skill_usage_accepts_complete_forced_evidence(tmp_path):
    stage = _make_precheck_gate_stage(tmp_path, [])
    stage.skill_list = {"example/required-skill": [False, False, False]}
    stage.force_use_skill = True
    skill_dir = os.path.join(
        fc.get_workspace_skill_root(str(tmp_path)),
        "example/required-skill",
    )
    os.makedirs(skill_dir)
    open(os.path.join(skill_dir, "SKILL.md"), "w", encoding="utf-8").close()
    manager = _bare_manager()
    manager.workspace = str(tmp_path)
    manager.stage_index = 0
    manager.stages = [stage]
    manager.save_stage_info = lambda: None
    stage.check_pass = True
    stage.set_usage_skill_list(
        "example/required-skill", listed=True, read=True
    )
    stage.check_pass = True

    result = manager.set_current_stage_skill_usage({
        "example/required-skill": {
            "list": True,
            "read": True,
            "use": False,
            "reason": "No pending items require review.",
        },
    })

    assert result == (
        "All required stage Skills have complete usage evidence. "
        "No-applicable-work was recorded for: example/required-skill."
    )
    assert stage.skill_list == {
        "example/required-skill": [True, True, False],
    }
    assert stage.meta_data["skill_usage"]["validated"] is True
    assert stage.meta_data["skill_usage"]["reasons"] == {
        "example/required-skill": "No pending items require review."
    }


def test_set_skill_usage_requires_check_for_current_forced_evidence(tmp_path):
    stage = _make_precheck_gate_stage(tmp_path, [])
    stage.skill_list = {"example/required-skill": [True, True, False]}
    stage.force_use_skill = True
    skill_dir = os.path.join(
        fc.get_workspace_skill_root(str(tmp_path)),
        "example/required-skill",
    )
    os.makedirs(skill_dir)
    open(os.path.join(skill_dir, "SKILL.md"), "w", encoding="utf-8").close()
    manager = _bare_manager()
    manager.workspace = str(tmp_path)
    manager.stage_index = 0
    manager.stages = [stage]

    result = manager.set_current_stage_skill_usage({
        "example/required-skill": {
            "list": True,
            "read": True,
            "use": False,
            "reason": "No pending items require review.",
        },
    })

    assert "has not passed `Check`" in result
    assert stage.is_skill_usage_validated() is False


def test_set_skill_usage_requires_reason_for_no_applicable_outcome(tmp_path):
    stage = _make_precheck_gate_stage(tmp_path, [])
    stage.skill_list = {"example/required-skill": [True, True, False]}
    stage.force_use_skill = True
    skill_dir = os.path.join(
        fc.get_workspace_skill_root(str(tmp_path)),
        "example/required-skill",
    )
    os.makedirs(skill_dir)
    open(os.path.join(skill_dir, "SKILL.md"), "w", encoding="utf-8").close()
    manager = _bare_manager()
    manager.workspace = str(tmp_path)
    manager.stage_index = 0
    manager.stages = [stage]
    stage.check_pass = True

    result = manager.set_current_stage_skill_usage({
        "example/required-skill": {
            "list": True,
            "read": True,
            "use": False,
        },
    })

    assert "Provide a nonempty reason" in result
    assert stage.is_skill_usage_validated() is False


def test_skill_usage_restore_accepts_only_current_evidence_contract(tmp_path):
    original = _make_precheck_gate_stage(tmp_path, [])
    original.skill_list = {"example/required-skill": [True, True, False]}
    original.force_use_skill = True
    original.meta_set_skill_usage(
        original.get_skill_usage(),
        validated=True,
        reasons={"example/required-skill": "No applicable work remained."},
    )
    persisted_meta = original.meta_data.copy()

    restored = _make_precheck_gate_stage(tmp_path, [])
    restored.skill_list = {"example/required-skill": [False, False, False]}
    restored.force_use_skill = True
    restored.meta_data = persisted_meta

    assert restored.restore_skill_usage() is True
    assert restored.skill_list == {
        "example/required-skill": [True, True, False]
    }
    assert restored.is_skill_usage_validated() is True

    stale = _make_precheck_gate_stage(tmp_path, [])
    stale.skill_list = {"example/required-skill": [False, False, False]}
    stale.meta_data = {
        "skill_usage": {
            "example/required-skill": {
                "list": True,
                "read": True,
                "use": True,
            }
        }
    }

    assert stale.restore_skill_usage() is False
    assert stale.skill_list == {
        "example/required-skill": [False, False, False]
    }
    assert "skill_usage" not in stale.meta_data


def test_stage_activation_invalidates_plugin_transient_result(tmp_path):
    """Stage initialization calls the active plugin's hook with the workspace."""
    transient = tmp_path / "example-result.json"
    transient.write_text('{"stale": true}', encoding="utf-8")

    def clear_result(workspace):
        """Remove just this plugin's cached result before a stage starts."""
        assert workspace == str(tmp_path)
        transient.unlink()

    stage = VerifyStage.__new__(VerifyStage)
    stage.workspace = str(tmp_path)
    stage.pre_cmds = []
    stage.checker = []
    stage.skill_list = {}
    stage.time_start = None
    stage.name = "new-stage"
    stage.reference_file_patterns = []
    stage.reference_files = {}
    stage.vmanager = SimpleNamespace(runtime_hooks=[SimpleNamespace(on_stage_start=clear_result)],
                                     stages=[stage], ucagent_info={})

    stage.on_init()

    assert not transient.exists()


def test_set_skill_usage_rejects_unobserved_claims(tmp_path):
    stage = _make_precheck_gate_stage(tmp_path, [])
    stage.skill_list = {"example/required-skill": [True, True, False]}
    stage.force_use_skill = True
    skill_dir = os.path.join(
        fc.get_workspace_skill_root(str(tmp_path)),
        "example/required-skill",
    )
    os.makedirs(skill_dir)
    open(os.path.join(skill_dir, "SKILL.md"), "w", encoding="utf-8").close()
    manager = _bare_manager()
    manager.workspace = str(tmp_path)
    manager.stage_index = 0
    manager.stages = [stage]

    result = manager.set_current_stage_skill_usage({
        "example/required-skill": {"list": True, "read": True, "use": True},
    })

    assert "has not passed `Check`" in result
    assert stage.skill_list["example/required-skill"] == [True, True, False]


def test_stage_manager_warns_on_undeclared_stage_args():
    """stage_args keys no gate declares must be echoed back, not swallowed."""

    stage = _RecordingCheckStage()
    accepted_checker = SimpleNamespace(accepted_stage_args=("alpha",))
    other_checker = SimpleNamespace(accepted_stage_args=())
    manager = _bare_manager()
    manager.stage_index = 0
    manager.stages = [stage]
    manager.last_check_info = None
    manager.llm_fail_suggestion = None
    manager.llm_pass_suggestion = None
    manager.all_completed = False
    manager.gen_fail_suggestion = lambda data: data
    manager.gen_pass_suggestion = lambda ck_info: ""
    manager._stage_complete = lambda _stage: None
    manager.save_stage_info = lambda: None
    manager.validation_revision = 0

    def next_stage_func():
        manager.stage_index += 1
        manager.all_completed = manager.stage_index >= len(manager.stages)
        return None if manager.all_completed else manager.stages[manager.stage_index]

    manager.next_stage = next_stage_func
    stage_checker_list = [accepted_checker, other_checker]
    stage_holder = SimpleNamespace(checker=stage_checker_list)

    ignored = StageManager._ignored_stage_args_keys(
        stage_holder, {"alpha": 1, "beta": 2, "gamma": 3}
    )
    assert ignored == ["beta", "gamma"]
    assert StageManager._ignored_stage_args_keys(stage_holder, {"alpha": 1}) == []
    assert StageManager._ignored_stage_args_keys(stage_holder, {}) == []

    ret_data = {"message": "base", "action": "do work"}
    StageManager._annotate_ignored_stage_args(ret_data, ["beta"])
    assert ret_data["ignored_stage_args"] == ["beta"]
    assert "ignored by every validation gate: beta" in ret_data["message"]
    assert "ignored by every validation gate: beta" in ret_data["action"]
    StageManager._annotate_ignored_stage_args(ret_data, [])
    assert ret_data["ignored_stage_args"] == ["beta"]


def test_compact_check_result_dedupes_action_and_keeps_ignored_args():
    """Compact failures drop duplicated action text and keep stage-arg warnings."""

    duplicated = {
        "failure_summary": {"error_code": "x", "next_action": "repair the artifact"},
        "action": "repair the artifact",
        "check_pass": False,
        "check_info": {"huge": "raw" * 1000},
        "message": "Stage 3 not completed.",
        "ignored_stage_args": ["beta"],
    }
    compact = StageManager._compact_check_result(duplicated)
    assert "action" not in compact
    assert compact["failure_summary"]["next_action"] == "repair the artifact"
    assert compact["ignored_stage_args"] == ["beta"]
    assert "check_info" not in compact

    distinct = dict(duplicated, action="LLM-refined suggestion")
    compact2 = StageManager._compact_check_result(distinct)
    assert compact2["action"] == "LLM-refined suggestion"

    progress_only = {"progress_summary": {"status": "batch_advanced"}, "action": "next batch"}
    compact3 = StageManager._compact_check_result(progress_only)
    assert compact3["action"] == "next batch"


def test_repeated_identical_failure_gains_escalation_note():
    """A same-signature failure streak escalates to stop-and-rethink guidance."""

    manager = _bare_manager()
    summary = {"error_code": "rtl_regression_failed", "location": "node_x",
               "next_action": "repair the node"}

    versions = []
    for _ in range(StageManager.REPEAT_FAILURE_ESCALATION_THRESHOLD + 1):
        escalated = manager._escalate_repeated_failure(3, summary)
        versions.append(escalated)

    below = versions[StageManager.REPEAT_FAILURE_ESCALATION_THRESHOLD - 2]
    assert "ESCALATION" not in below["next_action"]
    at_threshold = versions[StageManager.REPEAT_FAILURE_ESCALATION_THRESHOLD - 1]
    assert "ESCALATION" in at_threshold["next_action"]
    assert "repeated 8 times" in at_threshold["next_action"]
    assert at_threshold["repeat_failure_count"] == 8
    above = versions[StageManager.REPEAT_FAILURE_ESCALATION_THRESHOLD]
    assert above["repeat_failure_count"] == 9

    # A different signature resets the streak; a pass clears the tracker.
    other = manager._escalate_repeated_failure(
        3, {"error_code": "other_code", "location": "y", "next_action": "n"}
    )
    assert "ESCALATION" not in other["next_action"]
    manager._reset_repeat_failure_state(3)
    again = manager._escalate_repeated_failure(3, summary)
    assert "ESCALATION" not in again["next_action"]


def test_checker_failure_key_distinguishes_errors_at_the_same_location():
    """Honor an explicit diagnostic identity without changing unkeyed checker behavior."""
    manager = _bare_manager()
    summary = {"error_code": "act4_review_scope", "location": "scope.yaml",
               "failure_key": "missing-context", "next_action": "Supply the missing field"}
    for _ in range(StageManager.REPEAT_FAILURE_ESCALATION_THRESHOLD):
        result = manager._escalate_repeated_failure(0, summary)
    assert result["repeat_failure_count"] == 8
    changed = {**summary, "failure_key": "overlapping-ranges"}
    assert "repeat_failure_count" not in manager._escalate_repeated_failure(0, changed)
    unkeyed = {"error_code": "ordinary_checker", "location": "artifact", "next_action": "Repair it"}
    for index in range(StageManager.REPEAT_FAILURE_ESCALATION_THRESHOLD):
        result = manager._escalate_repeated_failure(1, {**unkeyed, "error": f"detail {index}"})
    assert result["repeat_failure_count"] == 8


@pytest.mark.parametrize("stage_work,multi_agent,should_pause", [(None, None, True), (object(), None, False), (None, object(), False)])
def test_keyed_evidence_retry_respects_loop_owner(stage_work, multi_agent, should_pause):
    """Stop unchanged single-agent checks without cancelling other StageWork or agent tasks."""
    manager = _bare_manager()
    pauses = []
    manager.agent = SimpleNamespace(_max_stalled_rounds=2, set_break=pauses.append, multi_agent=multi_agent)
    manager.stage_work = stage_work
    summary = {"error_code": "missing", "location": "report", "failure_key": "first", "next_action": "Repair the inputs",
               "progress_requires_check": True}
    assert "paused" not in manager._escalate_repeated_failure(1, summary)
    changed = {**summary, "failure_key": "second"}
    assert "paused" not in manager._escalate_repeated_failure(1, changed)
    assert bool(manager._escalate_repeated_failure(1, changed).get("paused")) is should_pause
    assert pauses == ([True] if should_pause else [])


def test_previous_stage_journal_carried_into_tips():
    """CurrentTips surfaces the completed previous stage's journal excerpt."""

    class _Stage:
        def __init__(self, completed, journal):
            self._completed = completed
            self._journal = journal

        def is_completed(self):
            return self._completed

        def meta_get_journal(self):
            return self._journal

    manager = SimpleNamespace()
    long_journal = "## Fixed Bugs\n" + "detail " * 300
    manager.stages = [
        _Stage(True, long_journal),
        _Stage(False, None),
    ]
    excerpt = StageManager._previous_stage_journal(manager, 1)  # type: ignore[arg-type]
    assert excerpt.startswith("## Fixed Bugs")
    assert len(excerpt) <= 800 + len("...[truncated]")
    assert "...[truncated]" in excerpt
    assert StageManager._previous_stage_journal(manager, 0) == ""  # type: ignore[arg-type]
    incomplete_prev = [SimpleNamespace(), _Stage(True, "j")]
    incomplete_prev[0].is_completed = lambda: True
    incomplete_prev[0].meta_get_journal = lambda: None
    assert StageManager._previous_stage_journal(  # type: ignore[arg-type]
        SimpleNamespace(stages=incomplete_prev), 1
    ) == ""


class _JournalStage:
    """Minimal current-stage double storing its journal like VerifyStage."""

    def __init__(self, journal=None):
        self.meta_data = {} if journal is None else {"journal": journal}

    def meta_set_journal(self, journal):
        self.meta_data["journal"] = journal

    def meta_get_journal(self):
        return self.meta_data.get("journal", None)


def test_set_current_stage_journal_append_mode_appends_after_existing_record():
    stage = _JournalStage("first record")
    manager = SimpleNamespace(get_current_stage=lambda: stage)

    ret = StageManager.set_current_stage_journal(
        manager, "second record", mode="append"
    )  # type: ignore[arg-type]

    assert ret == "Append journal success."
    assert stage.meta_get_journal() == "first record\n\nsecond record"


def test_set_current_stage_journal_append_mode_replaces_missing_or_blank_journal():
    for empty in (None, "", "   \n  "):
        stage = _JournalStage(empty)
        manager = SimpleNamespace(get_current_stage=lambda: stage)

        ret = StageManager.set_current_stage_journal(
            manager, "first record", mode="append"
        )  # type: ignore[arg-type]

        assert ret == "Append journal success."
        assert stage.meta_get_journal() == "first record"


def test_set_current_stage_journal_replace_mode_rewrites_existing_journal():
    stage = _JournalStage("old record")
    manager = SimpleNamespace(get_current_stage=lambda: stage)

    ret = StageManager.set_current_stage_journal(manager, "new record")  # type: ignore[arg-type]

    assert ret == "Set journal success."
    assert stage.meta_get_journal() == "new record"

    stage = _JournalStage("old record")
    manager = SimpleNamespace(get_current_stage=lambda: stage)
    ret = StageManager.set_current_stage_journal(
        manager, "new record", mode="replace"
    )  # type: ignore[arg-type]

    assert ret == "Set journal success."
    assert stage.meta_get_journal() == "new record"


def test_set_current_stage_journal_without_current_stage():
    manager = SimpleNamespace(get_current_stage=lambda: None)

    assert (
        StageManager.set_current_stage_journal(manager, "x")  # type: ignore[arg-type]
        == "No current stage available."
    )
    assert (
        StageManager.set_current_stage_journal(
            manager, "x", mode="append"
        )  # type: ignore[arg-type]
        == "No current stage available."
    )


def test_set_current_stage_journal_tool_contract():
    calls = []

    def record(journal, mode="replace"):
        calls.append((journal, mode))
        return journal

    tool = ToolSetCurrentStageJournal().set_function(record)
    mcp_tool = to_mcp_tool(tool)

    assert asyncio.run(mcp_tool.run({"journal": "progress"}, context=None)) == "progress"
    assert calls == [("progress", "replace")]

    assert asyncio.run(mcp_tool.run({"journal": "more", "mode": "append"}, context=None)) == "more"
    assert calls[-1] == ("more", "append")

    assert (
        asyncio.run(mcp_tool.run({"journal": ""}, context=None))
        == "Journal content cannot be empty."
    )
    assert len(calls) == 2


def test_new_tools_expose_journal_tool(monkeypatch, tmp_path):
    stages = [_FakeStage(index) for index in range(2)]
    cfg = _cfg()

    monkeypatch.setattr(vmanager, "get_root_stage", lambda *_args: _FakeRootStage(stages))
    monkeypatch.setattr(vmanager, "get_llm_check_instance", lambda *_args: None)

    manager = StageManager(
        str(tmp_path),
        cfg,
        _FakeAgent(cfg),
        tool_read_text=None,
        ucagent_info={},
        tool_inspect_file=[],
    )
    manager.init_stage()

    names = [tool.name for tool in manager.new_tools()]
    assert "SetCurrentStageJournal" in names
    assert "AppendCurrentStageJournal" not in names


def _bare_manager():
    """Build focused manager doubles with the real persistence synchronization state."""
    import threading
    manager = StageManager.__new__(StageManager)
    manager._progress_lock = threading.RLock()
    manager._progress_updates = 0
    manager._progress_dirty = False
    return manager


def test_verified_remaining_work_prevents_premature_escalation():
    """Decreasing same-scope work is progress; equal, regressing or oscillating counts are not."""
    manager = _bare_manager()
    summary = {"error_code": "unfinished", "location": "output", "next_action": "Continue"}
    for remaining in range(20, 0, -1):
        result = manager._escalate_repeated_failure(0, {**summary, "progress": {"scope": "stable", "remaining": remaining}})
        assert "repeat_failure_count" not in result
    for remaining in [2, 1] * 4:
        result = manager._escalate_repeated_failure(0, {**summary, "progress": {"scope": "stable", "remaining": remaining}})
    assert result["repeat_failure_count"] == 9
    assert "repeat_failure_count" not in manager._escalate_repeated_failure(
        0, {**summary, "progress": {"scope": "stable", "remaining": 0}})


@pytest.mark.parametrize("progress", [None, {}, {"scope": "x", "remaining": True},
                                     {"scope": "x", "remaining": -1}, {"scope": "x", "remaining": "1"}])
def test_unverified_or_invalid_progress_cannot_reset_stagnation(progress):
    """Only a well-formed Checker progress observation can affect the loop counter."""
    manager = _bare_manager()
    for _ in range(8):
        result = manager._escalate_repeated_failure(0, {"error_code": "stuck", "next_action": "Repair", "progress": progress})
    assert result["repeat_failure_count"] == 8


def test_progress_scope_changes_do_not_reset_stagnation():
    """Switching measurement scopes does not manufacture a reduction of outstanding work."""
    manager = _bare_manager()
    for index in range(8):
        result = manager._escalate_repeated_failure(0, {"error_code": "stuck", "next_action": "Repair",
            "progress": {"scope": f"new-scope-{index}", "remaining": 8 - index}})
    assert result["repeat_failure_count"] == 8


@pytest.mark.parametrize("changed", [{"checker_name": "second"}, {"checker_class": "OtherChecker"},
                                     {"failure_key": "other-logical-task"}])
def test_distinct_checker_or_failure_key_is_not_an_identical_failure(changed):
    """Different gates and explicit logical task identities have separate failure streaks."""
    manager = _bare_manager()
    summary = {"checker_name": "first", "checker_class": "FileChecker", "artifact": "out/first.md",
               "error_code": "incomplete", "next_action": "Repair"}
    for _ in range(7):
        manager._escalate_repeated_failure(0, summary)
    result = manager._escalate_repeated_failure(0, {**summary, **changed})
    assert "repeat_failure_count" not in result


@pytest.mark.parametrize("with_progress", [False, True])
def test_changing_evidence_paths_does_not_reset_stagnation(with_progress):
    """Fresh report files cannot make an unchanged failure or unchanged work count healthy."""
    manager = _bare_manager()
    for index in range(12):
        summary = {"checker_name": "coverage", "error_code": "incomplete",
                   "artifact": f"results/run-{index}/manifest.json", "next_action": "Cover missing bins"}
        if with_progress:
            summary["progress"] = {"scope": "coverage-goals", "remaining": 5}
        result = manager._escalate_repeated_failure(0, summary)
    assert result["repeat_failure_count"] == 12


@pytest.mark.parametrize("cursor", [0, 1, 2])
def test_navigation_never_authorizes_completion(cursor):
    """The cursor is a location, including when it points past the last task."""
    manager = _bare_manager()
    manager.stages = [_FakeStage(0)]
    manager.stage_index = cursor
    assert not manager._compute_all_completed()
    manager.stages[0].is_complete = True
    assert manager._compute_all_completed()


@pytest.mark.parametrize("decision", [None, False, True])
def test_interrupted_required_review_cannot_approve(decision):
    """Discard even explicit decisions if the active review did not finish."""
    class ReviewStage(_RecordingCheckStage):
        """Record real approval decisions with a passing deterministic check."""
        set_approved = VerifyStage.set_approved
        get_approved = VerifyStage.get_approved
        set_force_unactive = VerifyStage.set_force_unactive
        need_pass_llm_suggestion = True

        def task_info(self):
            """Supply the reviewed stage to the injected reviewer."""
            return "review"

    def interrupted(messages, stage):
        """Interrupt the review before or after the decision."""
        if decision is not None:
            manager.tool_stage_approve(decision)
        raise RuntimeError("injected interruption")

    manager = _bare_manager()
    stage = ReviewStage()
    manager.stage_index = 0
    manager.stages = [stage]
    manager.llm_pass_suggestion = SimpleNamespace(suggest=interrupted)
    manager._stage_complete = lambda _: pytest.fail("completion after a failed review")
    result = manager.complete(9)
    assert result["complete"] is False and "review" in result["error"].lower()
    assert not stage.get_approved() and not stage.force_unactive and manager.stage_index == 0


@pytest.mark.parametrize("field", ["is_completed", "is_skipped"])
def test_invalid_progress_flags_are_rejected_before_restore(monkeypatch, tmp_path, field):
    """A corrupt stage record must not advance or overwrite the saved task."""
    cfg = _cfg()
    stages = [_FakeStage(index) for index in range(4)]
    saved = _saved_info()
    saved["stages_info"]["0"][field] = "false"
    monkeypatch.setattr(vmanager, "get_root_stage", lambda *_args: _FakeRootStage(stages))
    manager = StageManager(str(tmp_path), cfg, _FakeAgent(cfg), tool_read_text=None,
                           ucagent_info=saved, force_stage_index=3, tool_inspect_file=[])
    with pytest.raises(ValueError, match=field):
        manager.init_stage()
    assert not (tmp_path / ".ucagent/ucagent_info.json").exists()


def test_end_of_navigation_selects_unfinished_work():
    """An authorized jump to the last stage keeps every earlier gap reachable."""
    manager = _bare_manager()
    manager.stages = [_FakeStage(i) for i in range(3)]
    manager.stages[0].set_skip(True)
    manager.stages[2].is_complete = True
    manager.stage_index = 2
    manager.save_stage_info = lambda: None
    assert manager.next_stage() is manager.stages[1]
    assert not manager.all_completed
    manager.stages[1].is_complete = True
    assert manager.has_completed_work()
    for stage in manager.stages:
        stage.set_skip(True)
    assert not manager.has_completed_work()


def test_missing_reviewer_obeys_selection_and_requires_a_current_decision():
    """No missing reviewer, stale callback or implicit decision may grant approval."""
    from contextvars import copy_context

    manager = _bare_manager()
    manager.stage_index = 0
    manager.cfg = Config({"vmanager": {"llm_suggestion": {
        "check_pass_refinement": {"enable": True, "target_stages": ["recording-stage"]}}}})
    stage = _RecordingCheckStage()
    stage.meta_data = {}
    stage.set_approved = lambda value: setattr(stage, "approved", value)
    stage.get_approved = lambda: stage.approved
    stage.set_force_unactive = lambda value: setattr(stage, "force_unactive", value)
    stage.meta_set_llm_pass_suggestion = lambda value: None
    stage.need_pass_llm_suggestion = None
    manager.stages = [stage]
    manager.llm_pass_suggestion = None
    assert not manager.complete(2)["complete"]
    stage.need_pass_llm_suggestion = False
    manager.gen_pass_suggestion("next")
    assert stage.approved
    stage.need_pass_llm_suggestion = True
    stage.task_info = lambda: "review"
    previous = []

    def decide(messages, stage):
        """Simulate delivery of a superseded decision during the next attempt."""
        if not previous:
            previous.append(copy_context())
        else:
            previous[0].run(manager.tool_stage_approve, True)
        return "pending"

    manager.llm_pass_suggestion = SimpleNamespace(suggest=decide)
    assert not manager.complete(2)["complete"]
    assert not manager.complete(2)["complete"]
    assert not stage.approved and not stage.force_unactive
    for payload in ({}, {"pass_or_not": "false"}, {"pass_or_not": 1}):
        with pytest.raises(ValueError):
            vmanager.ArgApproveStagePass.model_validate(payload)


def test_checkpoint_duplicate_keys_rejected_by_read_and_switch(tmp_path):
    """Duplicate stage records cannot overwrite an unfinished decision during JSON parsing."""
    from ucagent.util.functions import load_ucagent_info
    from ucagent.util.progress import switch_progress_config
    path = tmp_path / ".ucagent/ucagent_info.json"
    path.parent.mkdir()
    original = '{"stages_info":{"0":{"is_completed":false},"0":{"is_completed":true}}}'
    path.write_text(original)
    with pytest.raises(ValueError, match="Duplicate"):
        load_ucagent_info(tmp_path)
    with pytest.raises(ValueError, match="Duplicate"):
        switch_progress_config(path, "job.yaml", launch_root=tmp_path)
    assert path.read_text() == original


@pytest.mark.parametrize("listed", [False, True])
def test_passing_check_guides_required_skill_before_journal(tmp_path, listed):
    stage = _make_precheck_gate_stage(tmp_path, [_RecordingChecker([], "check")])
    stage.force_use_skill = True
    stage.skill_list = {"ext/example": [listed, listed, False]}
    manager = _bare_manager()
    manager.stages = [stage]
    manager.stage_index = 0
    manager.last_check_info = None
    result = manager.check(30)
    assert result["check_pass"] and stage.check_pass
    assert "SetSkillUsage" in result["message"] and "SetCurrentStageJournal" not in result["message"]
    assert ("ListSkill" in result["message"]) is not listed
    assert result["skill_usage"]["incomplete_skills"]["ext/example"]["read"] is listed
