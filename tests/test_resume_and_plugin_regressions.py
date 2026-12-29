"""Regression tests for resume/continuation, Lemmas plugin options, MCP tools, and Global consoles."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.agent.settings import resolve_agent_config
from ucagent.core.plugins import LoadedPlugin, PluginError, collect_plugin_resources, load_plugin
from ucagent.core.task.profiles import ManagementPolicy, WorkflowLaunchProfile
from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import _append_override
from ucagent.interfaces.server.api_master.managed import ManagedWorkflowMixin
from ucagent.interfaces.server.api_mcp import _collect_mcp_tools
from ucagent.interfaces.terminal.console import Console
from ucagent.interfaces.terminal.remote import GlobalConnection
from ucagent.runtime.global_session.sessions import GlobalSession
from ucagent.runtime.management.continuation import continuation_preview, continuation_request
from ucagent.runtime.management.resume import _merge_settings, prepare_resume
from ucagent.runtime.management.settings import child_launch_context
from ucagent.runtime.management.service import WorkflowAdmission
from ucagent.runtime.workflow_evidence import WorkflowEvidence
from ucagent.util.config import Config, get_config
from ucagent.util.workspace_identity import write_workspace_identity


def test_super_resume_model_override_supersedes_native_provider_when_model_type_inherited():
    """--model on Super resume must override anthropic/google_genai even if model_type is on common.agent."""
    patch = {"multi.super.agent.anthropic.model_name": "claude-3-7"}
    _merge_settings(patch, {"multi.super.agent.connection.model_name": "claude-4"})
    cfg = get_config(cfg_override=[{"common.agent.model_type": "anthropic"}, patch])
    resolved = resolve_agent_config(cfg, "super")
    assert resolved.get_value("agent.anthropic.model_name") == "claude-4"


def test_super_resume_path_does_not_double_escape_at_in_model(tmp_path):
    """Literal '@' in --model via resume --path must round-trip as a single '@'."""
    from ucagent.util.progress import runtime_progress_path
    import json

    workspace = tmp_path / "task-1@Adder@toffee-ut@ut"
    write_workspace_identity(workspace, "super", "Adder", task_id="task-1", workflow="toffee-ut:ut", prepared=True)
    progress = Path(runtime_progress_path(workspace))
    progress.parent.mkdir(parents=True, exist_ok=True)
    progress.write_text(json.dumps({"stage_index": 0, "all_completed": False, "stages_info": {}, "multi_agent": {}}))

    cfg = get_config(cfg_override=[{"runtime_options.agent_mode": "multi"}])
    resolved = resolve_agent_config(cfg, "super")
    from ucagent.runtime.management.resume import snapshot
    state = snapshot(resolved, {"output": "ut_project", "output_logs": {}})
    original = {
        "task_id": "task-1",
        "client_id": "c1",
        "dut_name": "Adder",
        "cli_args_structured": {
            "agent_role": "super",
            "applications": ["toffee-ut:ut"],
            "effective_settings": {"output": "ut_project"},
            "resume_state": state,
            "resume_fixed": [],
        },
    }
    overrides = _append_override([], "multi.super.agent.connection.model_name", "my@model")
    body = {
        "client_launch": {
            "applications": ["toffee-ut:ut"],
            "task_options": {"cfg_override": overrides},
        }
    }
    prepare_resume(body, original, workspace, {}, cfg=cfg)
    assert body["resume_patch"]["multi.super.agent.connection.model_name"] == "my@model"
    ctx = child_launch_context({
        "agent_role": "super",
        "profile": WorkflowLaunchProfile().model_dump(exclude_unset=True),
        "resume_state": state,
        "resume_patch": body["resume_patch"],
        "resume_fixed": body["resume_fixed"],
    })
    cfg2 = get_config(cfg_override=ctx["overrides"])
    assert cfg2.get_value("multi.super.agent.connection.model_name") == "my@model"


def test_single_resume_by_task_id_preserves_client_launch_backend(tmp_path):
    """Resuming a Single application task by task ID retains saved CLI backend and overrides."""
    root = tmp_path / "ws"
    task_dir = root / "task-1@Mini@toffee-ut@ut"
    (task_dir / "Mini").mkdir(parents=True)
    (task_dir / "Mini/Mini.v").write_text("module Mini(input a, output b); assign b=a; endmodule\n")
    (task_dir / "Mini/README.md").write_text("# Mini\n")
    write_workspace_identity(task_dir, "single", "Mini", task_id="task-1", workflow="toffee-ut:ut", prepared=True)

    cfg = get_config()
    admission = WorkflowAdmission(root, cfg)
    original = {
        "task_id": "task-1",
        "client_id": "c1",
        "agent_role": "single",
        "cli_args_structured": {
            "agent_role": "single",
            "dut_name": "Mini",
            "workflow": "toffee-ut:ut",
            "applications": ["toffee-ut:ut"],
            "launch_mode": "process",
            "client_launch": {
                "interface": "none",
                "services": [],
                "applications": ["toffee-ut:ut"],
                "task_options": {
                    "dut_name": "Mini",
                    "output": "ut_project",
                    "cfg_override": [{"single.agent.backend.key_name": "langchain"}],
                },
            },
        },
    }
    status = {"task_id": "task-1", "workspace_id": "task-1", "workspace": {"workspace_dir": str(task_dir)}}
    req, _ = continuation_request(admission, {"task_id": "task-1", "expected_client_id": "c1"}, status, original, original)
    preview = continuation_preview(req, task_dir)
    assert preview["backend"] == "langchain"

    req_override, _ = continuation_request(
        admission, {"task_id": "task-1", "expected_client_id": "c1", "backend": "opencode"}, status, original, original
    )
    assert continuation_preview(req_override, task_dir)["backend"] == "opencode"


def test_auxiliary_workflow_preserves_managed_defaults_without_receipt(tmp_path):
    """In-place auxiliary Single workflows retain management.task_defaults while omitting result_path."""
    mixin = ManagedWorkflowMixin()
    mixin._db_dir = str(tmp_path / "db")
    req = {
        "agent_role": "single",
        "task_id": "task-1",
        "workspace_id": "task-1",
        "client_id": "c-aux",
        "workflow": "toffee-ut:ut",
        "auxiliary_workflow": "toffee-ut:review",
        "managed_defaults": {"single": {"agent": {"backend": {"key_name": "opencode"}}}},
    }
    out = mixin._managed_launch_request(dict(req))
    lc = out["launch_config"]
    assert any(layer["source"] == "management.task_defaults" for layer in lc["layers"])
    assert any(item.get("agent_run.client_id") == "c-aux" for item in lc["overrides"])
    assert not any("agent_run.result_path" in item for item in lc["overrides"])


def test_global_single_relaunch_does_not_overwrite_saved_initial_profile(tmp_path):
    """Global relaunching a stopped Single must not overwrite the task's pinned profile/config."""
    captured = {}

    class FakeClient:
        def workspaces(self, workspace_id=""):
            return [{"workspace_id": workspace_id, "workflow_preparation": {"status": "ready"}}]

        def relaunch(self, payload):
            captured.update(payload)
            return {"task_id": "task-1", "client_id": "c2", "agent_role": "single",
                    "process_status": "starting", "workspace_id": "task-1", "workflow": "toffee-ut:ut"}

    session = object.__new__(GlobalSession)
    session.closed = False
    session.root = tmp_path
    session.client = FakeClient()
    session.cfg = get_config()
    session.settings = ManagementPolicy()
    session.references = {"task-1": {"workflow": "toffee-ut:ut", "continuation_id": "k1"}}
    session.controls = {"k1": {"control_id": "ctl1", "task_id": "task-1", "request_id": "req1",
                               "client_id": "c1", "intent": "continue", "relaunched": False, "status": "pending",
                               "message": ""}}
    session._session_status = lambda row: row
    session.save = lambda: None
    row = {"task_id": "task-1", "client_id": "c1", "workspace_id": "task-1", "agent_role": "single",
           "workflow": "toffee-ut:ut", "process_status": "stopped", "launch_profile": "standard"}
    session._advance_continuation("task-1", row)
    assert "profile" not in captured
    assert "config" not in captured
    assert "resources" not in captured
    assert "execution_config" in captured and "execution_policy" in captured


def test_lemmas_plugin_runtime_options_pass_scope_validation(tmp_path, monkeypatch):
    """Plugin-declared runtime_options.* keys (e.g. Lemmas) are accepted by validate_scopes."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    formal = load_plugin("formal", check_dependencies=False)
    lemmas = load_plugin("lemmas", check_dependencies=False)
    resolved = resolve_task_configuration(
        str(tmp_path), "Mini", plugins=[formal, lemmas], applications=["formal:formal"],
        cfg_override=[{
            "runtime_options.lemma_packs": ["core-rtl"],
            "runtime_options.lemma_layers": ["ut", "formal"],
            "runtime_options.lemma_auto_hint": False,
        }],
    )
    assert resolved.cfg.runtime_options.lemma_packs == ["core-rtl"]
    assert resolved.cfg.runtime_options.lemma_auto_hint is False


def test_collect_mcp_tools_includes_planning_and_context_tools():
    """Restricted MCP mode must keep planning_tools (TODO) and context_tools alongside business tools."""
    make_tool = lambda name: SimpleNamespace(name=name)
    agent = SimpleNamespace(
        global_service=None,
        multi_agent=None,
        tool_list_base=[make_tool("RoleInfo")],
        tool_list_task=[make_tool("Check")],
        tool_list_ext=[],
        tool_list_plugin=[],
        tool_list_file=[make_tool("EditTextFile")],
        planning_tools=[make_tool("CreateToDo")],
        context_tools=[make_tool("CompactContext")],
        cfg=SimpleNamespace(tools=None, runtime_options={}),
    )
    restricted = [t.name for t in _collect_mcp_tools(agent, no_file_ops=True)]
    full = [t.name for t in _collect_mcp_tools(agent, no_file_ops=False)]
    assert "CreateToDo" in restricted and "CompactContext" in restricted
    assert "EditTextFile" not in restricted
    assert "CreateToDo" in full and "EditTextFile" in full


def test_entry_point_skill_top_level_symlink_is_rejected(tmp_path, monkeypatch):
    """A top-level symlinked skill root from an entry point must be caught before resolve()."""
    from ucagent.core import plugins as plugin_module
    from ucagent.core.plugins import Plugin, PluginWorkflow, validate_plugin

    real_skills = tmp_path / "real_skills"
    skill_md = real_skills / "demo-skill/SKILL.md"
    skill_md.parent.mkdir(parents=True)
    skill_md.write_text("---\nname: demo-skill\ndescription: Demo.\n---\n", encoding="utf-8")
    link_skills = tmp_path / "linked_skills"
    link_skills.symlink_to(real_skills)

    cfg_file = tmp_path / "wf.yaml"
    cfg_file.write_text('template: ""\n')
    wf = PluginWorkflow("demo", cfg_file, skill_entry_point_groups=("ucagent.test_skills",))
    plugin = validate_plugin(Plugin("demo", "1.0", "Demo.", tmp_path, workflows=(wf,)), check_dependencies=False)
    loaded = LoadedPlugin(plugin, "demo", "test")

    class FakeEP:
        name = "demo-ep"
        def load(self):
            return lambda: link_skills

    monkeypatch.setattr(plugin_module.metadata, "entry_points", lambda group=None: [FakeEP()] if group == "ucagent.test_skills" else [])
    with pytest.raises(PluginError, match="Unexpected symlink"):
        collect_plugin_resources([loaded], (loaded, plugin.workflows[0]))


def test_global_consoles_handle_pause_continue_resume_and_multi_space():
    """Both local and attached Global Consoles support /pause, /continue, /stop and /resume."""
    calls = []

    class FakeSessions:
        views = SimpleNamespace(tasks=lambda: [])
        def agent_status(self, task_id, live=False):
            return {"task_id": task_id, "client_id": "c1"}
        def pause_workflow(self, task_id, expected_client_id=None):
            calls.append(("local_pause", task_id, expected_client_id)); return {"ok": True}
        def cancel_workflow(self, task_id, expected_client_id=None):
            calls.append(("local_stop", task_id, expected_client_id)); return {"ok": True}
        def continue_workflow(self, task_id, expected_client_id=None):
            calls.append(("local_continue", task_id, expected_client_id)); return {"ok": True}
        def resume_workflow(self, task_id, expected_client_id=None, options=None):
            calls.append(("local_resume", task_id, expected_client_id, options)); return {"ok": True}

    host = SimpleNamespace(agent_sessions=FakeSessions())
    frontend = SimpleNamespace(prompt="> ", session=SimpleNamespace(id="s1"))
    console = Console(host, session=frontend)
    console.execute_line("/pause   task-1")
    console.execute_line("/stop   task-1")
    console.execute_line("/continue   task-1")
    console.execute_line("/resume task-1 --max-subs 4")

    class FakeRemoteClient:
        views = SimpleNamespace(tasks=lambda: [])
        def initial_snapshot(self, task_id):
            return {"task_id": task_id, "client_id": "c9"}
        def control(self, action, task_id, client_id, options=None):
            calls.append(("remote_" + action, task_id, client_id, options)); return {"ok": True}

    conn = object.__new__(GlobalConnection)
    conn.client = FakeRemoteClient()
    conn.record_cmd_history = lambda line: None
    conn.execute_line("/pause   task-2")
    conn.execute_line("/stop   task-2")
    conn.execute_line("/resume task-2 --from-stage 0")

    assert ("local_pause", "task-1", "c1") in calls
    assert ("local_stop", "task-1", "c1") in calls
    assert ("local_continue", "task-1", "c1") in calls
    assert ("local_resume", "task-1", "c1", {"max_subs": 4}) in calls
    assert ("remote_pause", "task-2", "c9", None) in calls
    assert ("remote_stop", "task-2", "c9", None) in calls
    assert ("remote_resume", "task-2", "c9", {"force_stage_index": 0}) in calls


def test_global_plugin_without_start_is_rejected():
    """ucagent global --plugin ID requires --start SOURCE."""
    with pytest.raises(SystemExit) as exc:
        get_args(["global", "--plugin", "lemmas"])
    assert exc.value.code == 2


def test_workflow_evidence_cancelled_message_does_not_claim_failure(tmp_path):
    """User-stopped tasks report clean stop guidance instead of workflow failure guidance."""
    evidence = WorkflowEvidence(tmp_path)
    hist = tmp_path / "task_history/task-1/c1"
    hist.mkdir(parents=True)
    from ucagent.core.task.contracts import WorkflowRunResult
    receipt = WorkflowRunResult(
        task_id="task-1", client_id="c1", workspace_id="task-1",
        workflow="toffee-ut:ut", status="cancelled", error="shutdown",
    )
    (hist / "reported_result.json").write_text(receipt.model_dump_json())
    out = evidence.finalize({"task_id": "task-1", "client_id": "c1", "workspace_id": "task-1"}, {}, {})
    assert out["task_outcome"] == "cancelled"
    assert "stopped before completion" in out["failure"]["next_action"]
    assert "Inspect the workflow failure" not in out["failure"]["next_action"]


def test_stage_manager_rewind_preserves_saved_skip_selection_and_rejects_skipped_target(tmp_path):
    """Rewinding clears completion from force_stage_index onward while preserving saved is_skipped flags."""
    from ucagent.core.stage.vmanager import StageManager
    from ucagent.core.agent.stages import validate_stage_selection

    cfg = get_config(cfg_override=[{
        "stage": [
            {"name": "stage_zero", "desc": "Stage 0", "task": ["Do 0"], "checker": []},
            {"name": "stage_one", "desc": "Stage 1", "skip": True, "task": ["Do 1"], "checker": []},
            {"name": "stage_two", "desc": "Stage 2", "skip": False, "task": ["Do 2"], "checker": []},
        ],
    }])
    cfg.un_freeze()
    cfg.set_value("_temp_cfg", {"OUT": "out", "DUT": "DUT", "WORKSPACE": str(tmp_path)})
    cfg.freeze()
    # Saved progress reflects initial --unskip 1 --skip 2 after all runnable stages completed.
    completed_record = lambda name: {
        "name": name, "is_completed": True, "is_skipped": False,
        "reached": True, "check_pass": True, "approved": True,
        "meta_data": {"journal": "Completed stage"},
    }
    saved = {
        "stage_index": 3,
        "all_completed": True,
        "stages_info": {
            "0": completed_record("stage_zero"),
            "1": completed_record("stage_one"),
            "2": {"name": "stage_two", "is_completed": False, "is_skipped": True},
        },
    }
    agent = SimpleNamespace(cfg=cfg, _single=False, is_break=lambda: False)
    tool_read = SimpleNamespace(append_callback=lambda *a, **kw: None)

    for target in (1, 0):
        mgr = StageManager(str(tmp_path), cfg, agent, tool_read, saved,
                           force_stage_index=target, force_stage_index_explicit=True, tool_inspect_file=[])
        mgr.load_stages()
        assert mgr.stage_index == target
        assert mgr.all_completed is False
        assert [s.is_skipped() for s in mgr.stages] == [False, False, True]
        assert mgr.stages[1].is_completed() is False
        assert mgr.stages[0].is_completed() is (target == 1)

    # Explicitly targeting skipped stage 2 must fail loudly in both StageManager and validate_stage_selection.
    with pytest.raises(ValueError, match="is skipped and cannot run"):
        mgr = StageManager(str(tmp_path), cfg, agent, tool_read, saved,
                           force_stage_index=2, force_stage_index_explicit=True, tool_inspect_file=[])
        mgr.load_stages()
    with pytest.raises(ValueError, match="is skipped and cannot run"):
        validate_stage_selection(cfg, start=2, saved_skips={0: False, 1: False, 2: True})
    # While stage 1 is runnable because saved_skips overrides YAML skip: true.
    validate_stage_selection(cfg, start=1, saved_skips={0: False, 1: False, 2: True})
