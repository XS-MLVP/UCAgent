"""Verify that orchestration stays optional for every direct workflow entry."""
import subprocess
import sys
from pathlib import Path

import pytest

from ucagent.core.agent.settings import child_launch_config, resolve_agent_config
from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.launcher.plan import LaunchRequest
from ucagent.launcher.preparation import prepare_launch
from ucagent.util.config import get_config


def test_global_connection_is_not_a_worker_default(tmp_path, monkeypatch):
    """Changing a planner-only connection must not select a worker's provider or credentials."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GLOBAL_MODEL_NAME", "planner-only")
    monkeypatch.setenv("GLOBAL_API_BASE", "https://planner.invalid")
    cfg = get_config(workspace=str(tmp_path))
    assert resolve_agent_config(cfg, "global").agent.openai.model_name == "planner-only"
    for role in ("single", "super", "sub"):
        agent = resolve_agent_config(cfg, role).agent
        assert agent.openai.model_name != "planner-only"
        assert agent.openai.openai_api_base != "https://planner.invalid"
    for mode in ("single", "multi"):
        assert "planner-only" not in str(child_launch_config(cfg, mode))


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_global_has_no_workflow_mode(tmp_path, monkeypatch, mode):
    """The optional initial workflow selection must never set the session's own mode."""
    monkeypatch.setenv("HOME", str(tmp_path))
    req = LaunchRequest(**parse_launch_options(get_args(["global", "--root", str(tmp_path), "--ui", "tui", "--start", "DUT", "--" + mode])))
    assert req.initial_agent_mode == mode
    assert not any("runtime_options.agent_mode" in override for override in req.task_options["cfg_override"])
    prepared, _, _ = prepare_launch(req)
    assert prepared.cfg.get_value("runtime_options.agent_mode") is None
    assert prepared.cfg.get_value("agent_run.agent_role") == "global"
    assert prepared.initial_workflow is not None


def test_direct_imports_do_not_pull_in_orchestration():
    """Importing launch, management and Web adapters in a clean interpreter must not load Global."""
    code = """
import sys
import ucagent.launcher.launch
import ucagent.interfaces.server.api_master.manual_launch
import ucagent.runtime.management.service
forbidden = ('ucagent.core.orchestration', 'ucagent.runtime.global_session')
assert not [name for name in sys.modules if name.startswith(forbidden)]
"""
    subprocess.run([sys.executable, "-c", code], check=True, cwd=Path(__file__).resolve().parents[1])


def test_catalog_intersection_does_not_reopen_a_disjoint_session():
    from ucagent.core.task.catalog import WorkflowCatalog
    from ucagent.util.config import Config

    cfg = Config({'management': {'catalog': {'allowed_workflows': ['toffee-ut:ut']}}})
    shared = WorkflowCatalog(cfg)
    assert set(shared.entries) == {"toffee-ut:ut"}
    restricted = WorkflowCatalog(cfg, allowed_workflows=["toffee-ut:adopt"])
    assert not restricted.entries
    with pytest.raises(ValueError, match="outside"):
        restricted.resolve("toffee-ut:ut")
    assert WorkflowCatalog(cfg, allowed_workflows=[]).resolve("toffee-ut:ut").ref == "toffee-ut:ut"


def test_default_global_super_capacity(tmp_path, monkeypatch):
    """The shipped policy admits ten Supers in a session and queues the next one."""
    from ucagent.core.orchestration.session_contracts import load_global_settings
    from ucagent.runtime.management.service import WorkflowAdmission
    from ucagent.runtime.task_queue import TaskQueue

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    options = parse_launch_options(get_args(["global", "--root", str(tmp_path), "--ui", "tui"]))
    prepared, _, _ = prepare_launch(LaunchRequest(**options))
    cfg = prepared.cfg
    request = {"agent_role": "super", "owner_session_id": "session",
               "execution_policy": load_global_settings(cfg).execution_policy()}
    WorkflowAdmission(tmp_path, cfg).apply_policy(request)
    running = [{**request, "task_id": f"task-{i}", "process_status": "running"} for i in range(1, 10)]
    assert TaskQueue.capacity(running, request)
    running.append({**request, "task_id": "task-10", "process_status": "preparing"})
    assert not TaskQueue.capacity(running, request)
    assert TaskQueue.capacity(running, {**request, "owner_session_id": "other"})


def test_session_limits_are_bounded_without_changing_root_limits(tmp_path):
    from ucagent.core.orchestration.session_contracts import load_global_settings
    from ucagent.runtime.management.service import WorkflowAdmission
    from ucagent.util.config import Config

    cfg = Config({'agent_run': {'agent_role': 'global'}, 'management': {'max_parallel_supers': 4, 'max_runs_per_request': 6, 'resources': {'sim': 1}, 'profiles': {'standard': {'resources': ['sim']}}}, 'global': {'policy': {'max_parallel_supers': 1, 'max_runs_per_request': 30}}})
    session = load_global_settings(cfg)
    assert session.execution_policy() == {"max_parallel_supers": 1, "max_runs_per_request": 6,
                                          "resources": {"sim": 1}}
    master = WorkflowAdmission(tmp_path, cfg)
    direct = {"resources": ["sim"], "execution_policy": {"max_parallel_supers": 20, "resources": {"sim": 3}}}
    master.apply_policy(direct)
    assert direct["execution_policy"] == {"max_parallel_supers": 4, "max_runs_per_request": 6, "resources": {"sim": 1}}


def test_config_discovery_does_not_create_user_files(tmp_path, monkeypatch):
    """Cold discovery must work without an existing or writable user configuration."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    get_config(workspace=str(tmp_path / "workspace"), discovery=True)
    assert not (tmp_path / "home").exists()


@pytest.mark.parametrize("key", ["multi.unknown", "services.master.unrecognized", "runtime_options.agent_mdoe", "management.task_defaults.unknown"])
def test_unknown_settings_fail_in_task_configuration(tmp_path, key):
    from ucagent.core.agent.configuration import resolve_task_configuration
    with pytest.raises(ValueError, match=key.partition(".")[0]):
        resolve_task_configuration(tmp_path, "DUT", cfg_override={key: 2})


@pytest.mark.parametrize("key", ["global.agent.connection.api_key", "management.max_task_count",
                                  "management.profiles.standard.task", "agent_run.result_path", "runtime_options.agent_mode"])
def test_private_declarations_and_workflow_settings_cannot_replace_operator_policy(key):
    from ucagent.core.task.profiles import WorkflowLaunchProfile
    from ucagent.runtime.management.settings import child_launch_context

    with pytest.raises(ValueError):
        WorkflowLaunchProfile(task={key: "test-value"})
    req = {"agent_role": "single", "execution_config": {"layers": [], "overrides": [{key: "test-value"}]}}
    with pytest.raises(ValueError, match="worker declarations"):
        child_launch_context(req)


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_preview_and_dispatch_project_the_same_worker_settings(tmp_path, monkeypatch, mode):
    from ucagent.runtime.management.settings import child_launch_context, resolve_child_settings
    from ucagent.util.config import LAUNCH_CONFIG

    monkeypatch.setenv("HOME", str(tmp_path))
    role = "super" if mode == "multi" else "single"
    req = {"agent_role": role, "owner_session_id": "planner", "request_id": "req", "task_id": "task-1",
           "client_id": "execution", "workspace_id": "task-1",
           "profile": {"task": {"skill.enabled": False}, "super": {"agent": {"cmd_timeout": 97}}},
           "execution_config": {"layers": [], "overrides": [{"multi.super.agent.cmd_timeout": 11}] if mode == "multi" else []}}
    _, preview = resolve_child_settings(str(tmp_path), {}, None, req, {})
    token = LAUNCH_CONFIG.set(child_launch_context(req, result_path=tmp_path / "receipt"))
    try:
        worker = resolve_agent_config(get_config(workspace=str(tmp_path)))
    finally:
        LAUNCH_CONFIG.reset(token)
    assert preview.agent.cmd_timeout == worker.agent.cmd_timeout
    assert (worker.agent.cmd_timeout == 11) == (mode == "multi")
    assert preview.skill.enabled is worker.skill.enabled is False
    assert worker.agent_run.client_id == "execution"
    assert preview.get_value("agent_run.client_id") is None


def test_role_cannot_be_forged_by_a_file_or_cli_override(tmp_path):
    file = tmp_path / "user.yaml"
    file.write_text("agent_run:\n  agent_role: global\n")
    for flags in (["--config", str(file)], ["--override", "agent_run.agent_role=global"]):
        with pytest.raises(ValueError, match="agent_run"):
            parse_launch_options(get_args(["run", "DUT", "--root", str(tmp_path), "--dut", "DUT", *flags]))


def test_workspace_identities_and_controller_locks_are_independent(tmp_path):
    from ucagent.util.workspace_identity import (
        controller_lock, read_workspace_identity, task_directory, write_workspace_identity,
    )
    root = tmp_path / "project"
    launch = {"workspace_roots": [str(tmp_path)]}
    write_workspace_identity(root, "global", launch=launch)
    assert read_workspace_identity(root) == {"kind": "global", "version": 3, "workspace": str(root), "launch": launch}
    assert controller_lock(root, "global") == root / "global/.ucagent/controller.lock"
    for i, (role, mode) in enumerate([("single", "single"), ("super", "multi")], 1):
        task_id = f"task-{i}"
        path = task_directory(root, task_id, "DUT", "toffee-ut:ut")
        write_workspace_identity(path, role, "DUT", task_id=task_id, workflow="toffee-ut:ut", prepared=True)
        identity = read_workspace_identity(path)
        assert identity["kind"] == "workflow" and identity["agent_mode"] == mode
        assert identity["version"] == 3 and identity["prepared"]
        assert controller_lock(path, role) == path / ".ucagent/controller.lock"


@pytest.mark.parametrize("damage", ["version", "unknown", "role", "override", "symlink", "missing_mode"])
def test_master_rejects_invalid_identities_before_opening_store(tmp_path, damage):
    import json
    from ucagent.runtime.management.service import MasterManagement
    from ucagent.util.config import Config
    from ucagent.util.workspace_identity import task_directory, write_workspace_identity

    root = tmp_path / "project"
    path = task_directory(root, "task-1", "DUT", "toffee-ut:ut")
    write_workspace_identity(root, "global")
    write_workspace_identity(path, "super", "DUT", task_id="task-1", workflow="toffee-ut:ut")
    marker = (path / ".ucagent/workspace.json" if damage in {"unknown", "missing_mode"}
              else root / "global/.ucagent/global.json")
    data = json.loads(marker.read_text())
    if damage == "version":
        data["version"] = -1
    elif damage == "unknown":
        data["unexpected"] = True
    elif damage == "role":
        data.update(agent_mode="multi")
    elif damage == "missing_mode":
        del data["agent_mode"]
    elif damage == "override":
        data["launch"] = {"override": {}}
    elif damage == "symlink":
        target = tmp_path / "outside"
        marker.rename(target)
        marker.symlink_to(target)
    if damage != "symlink":
        marker.write_text(json.dumps(data))
    before = marker.read_bytes()
    with pytest.raises(ValueError, match="identity|launch settings|symlink"):
        MasterManagement(root, Config())
    assert marker.read_bytes() == before
    assert not (root / ".ucagent/master_db").exists()


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_separate_target_gets_only_its_own_explicit_role_settings(tmp_path, monkeypatch, mode):
    """A separate Single config retains its own file defaults and explicit Single CLI edits."""
    from ucagent.runtime.management.settings import child_launch_context
    from ucagent.util.config import LAUNCH_CONFIG

    monkeypatch.setenv("HOME", str(tmp_path))
    parent = tmp_path / "parent.yaml"
    parent.write_text("single:\n  agent: {cmd_timeout: 97}\nmulti:\n  super:\n    agent: {cmd_timeout: 84}\n")
    cfg = get_config(str(parent), [{"single.agent.connection.model_name": "single-only"},
        {"multi.super.agent.connection.model_name": "super-only"}, {"multi.sub.agent.cmd_timeout": 12},
        {"global.agent.connection.model_name": "planner-only"}], str(tmp_path))
    inherited = child_launch_config(resolve_agent_config(cfg, "global"), mode)
    assert "planner-only" not in str(inherited)
    assert ("super-only" if mode == "single" else "single-only") not in str(inherited)
    role = "single" if mode == "single" else "super"
    token = LAUNCH_CONFIG.set(child_launch_context({"agent_role": role, "profile": {}, "execution_config": inherited}))
    try:
        child = resolve_agent_config(get_config(workspace=str(tmp_path)), role)
    finally:
        LAUNCH_CONFIG.reset(token)
    assert child.agent.openai.model_name == role + "-only"
    if mode == "single":
        assert child.agent.cmd_timeout != 97
    else:
        assert child.agent.cmd_timeout == 84 and child.multi.sub.agent.cmd_timeout == 12


def test_master_preserves_profile_task_keys_without_session_flags(tmp_path, monkeypatch):
    from ucagent.launcher.master import management_settings

    monkeypatch.setenv("HOME", str(tmp_path))
    file = tmp_path / "launch.yaml"
    file.write_text("management:\n  profiles:\n    standard:\n      task: {runtime_options.ut_workers: 3}\n"
                    "  target_configs: {'toffee-ut:ut': target.yaml}\n  resources: {'sim.a': 2}\n")
    request = LaunchRequest(**parse_launch_options(get_args([
        "global", "--root", str(tmp_path / "project"), "--start", "DUT", "--config", str(file), "--output", "custom", "--max-subs", "4"])))
    prepared, _, _ = prepare_launch(request)
    settings = management_settings(request, prepared.cfg)
    profile = settings["management.profiles"]["standard"]
    assert profile["task"] == {"runtime_options.ut_workers": 3}
    assert "super" not in profile and "global" not in settings
    assert settings["management.target_configs"] == {"toffee-ut:ut": str(tmp_path / "target.yaml")}
    assert settings["management.resources"] == {"sim.a": 2}
    assert request.initial_options["output"] == "custom"
    assert prepared.cfg.get_value("management.profiles.standard.task.output") is None


@pytest.mark.parametrize("version", [None, -1])
def test_corrupt_queued_task_without_a_directory_cannot_acquire_a_new_identity(tmp_path, monkeypatch, version):
    from ucagent.runtime.task_store import TaskStore
    from ucagent.util.record_store import RecordDatabase

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "project"
    path = root / ".ucagent/master_db/management.sqlite3"
    database = RecordDatabase(path)
    database.collection("tasks")["task-1"] = {"task_id": "task-1", "process_status": "waiting", "queue_seq": 1}
    if version:
        database.collection("metadata")["workspace_identity"] = {"version": version}
    database.close()
    before = path.read_bytes()
    with pytest.raises(ValueError, match="workspace identity"):
        TaskStore(path.parent)
    with pytest.raises(ValueError, match="workspace identity"):
        prepare_launch(LaunchRequest(**parse_launch_options(get_args(["global", "--root", str(root), "--ui", "tui"]))))
    assert not (root / "global").exists()
    assert path.read_bytes() == before


def test_resume_preserves_ownership_and_requires_a_paired_request():
    from ucagent.runtime.management.service import MasterManagement

    check = MasterManagement.validate_resume_fields
    task = {"agent_role": "single", "cli_args_structured": {}}
    with pytest.raises(ValueError, match="owner_session_id"):
        check(task, {"owner_session_id": "forged", "request_id": "new"})
    with pytest.raises(ValueError, match="both"):
        check(task, {"request_id": "unpaired"})
    task["cli_args_structured"].update(owner_session_id="session", request_id="old")
    check(task, {"request_id": "new"})
    with pytest.raises(ValueError, match="owner_session_id"):
        check(task, {"owner_session_id": None})


def test_master_catalog_is_inherited_even_without_the_operator_config(tmp_path, monkeypatch):
    from ucagent.launcher.master import ensure_master

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "project"
    client = ensure_master(root, settings={"management.catalog.allowed_workflows": ["toffee-ut:ut"]})
    try:
        prepared, _, _ = prepare_launch(LaunchRequest(**parse_launch_options(get_args(["global", "--root", str(root), "--ui", "tui"]))))
        assert set(prepared.global_catalog.entries) == {"toffee-ut:ut"}
    finally:
        client.local("stop")


def test_global_sources_do_not_reconfigure_the_master(tmp_path, monkeypatch):
    """File-relative declarations stay stable across CLI, Master and Global launch preparation."""
    from ucagent.launcher.master import management_settings, ensure_master

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "root"
    source = tmp_path / "inputs" / "DUT"
    source.mkdir(parents=True)
    file = tmp_path / "policy.yaml"
    file.write_text("management: {workspace_roots: ['../inputs']}\n")
    flags = [str(root), "--config", str(file)]
    request = LaunchRequest(**parse_launch_options(get_args(["global", "--root", *flags, "--start", str(source)])))
    prepared, _, _ = prepare_launch(request)
    settings = management_settings(request, prepared.cfg)
    assert settings["management.workspace_roots"] == ["../inputs"]
    client = ensure_master(root, settings=settings)
    try:
        request = LaunchRequest(**parse_launch_options(get_args(["global", "--root", str(root), "--ui", "tui"])))
        inherited, _, _ = prepare_launch(request)
        assert inherited.cfg.get_value("management.workspace_roots") == [str(source.parent)]
        from ucagent.launcher.management import management_request
        request = management_request(get_args(["master", *flags]))
        assert ensure_master(root, settings=request.settings).generation == client.generation
        request = LaunchRequest(**parse_launch_options(get_args([
            "global", "--root", str(root), "--start", str(tmp_path / "outside")])))
        with pytest.raises(ValueError, match="outside"):
            prepare_launch(request)
    finally:
        client.local("stop")


def test_direct_preparation_rejects_invalid_identity_before_reserving_an_id(tmp_path):
    """Application-specific and archive preparation cannot append a task to a damaged root."""
    from types import SimpleNamespace
    from ucagent.runtime.task_workspaces import prepare_new_task

    marker = tmp_path / "task-1@DUT@app@verify/.ucagent/workspace.json"
    marker.parent.mkdir(parents=True)
    marker.write_text('{"kind":"workflow"}')
    workflow = SimpleNamespace(prepare_workspace=None, preparation_schema=None)
    with pytest.raises(ValueError, match="identity"):
        prepare_new_task(workspace_root=tmp_path, source=tmp_path, dut="DUT",
                         workflow_ref="app:verify", workflow=workflow)
    assert not (tmp_path / ".ucagent").exists()
    assert not list(tmp_path.glob("task-2@*"))


def test_global_identity_cannot_store_workflow_metadata(tmp_path):
    from ucagent.util.workspace_identity import write_workspace_identity

    with pytest.raises(ValueError, match="Global"):
        write_workspace_identity(tmp_path, "global", prepared=True)
    assert not (tmp_path / "global").exists()


def test_sparse_policy_matches_shipped_defaults(tmp_path, monkeypatch):
    from ucagent.core.agent.settings import AgentSettings, LoopSettings, ServiceSettings, SkillSettings
    from ucagent.core.multi_agent.super_agent.contracts import DelegationSettings, Limits
    from ucagent.core.task.profiles import ManagementPolicy

    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = get_config(workspace=str(tmp_path), discovery=True)
    services = ServiceSettings()
    for prefix, model, keys in (
        ("services.mcp", services.mcp, ("port",)),
        ("services.cmd", services.cmd, ("port",)),
        ("services.master", services.master, ("port",)),
        ("common.agent", AgentSettings(), ("cmd_timeout",)),
        ("common.agent.loop_settings", LoopSettings(), tuple(LoopSettings.model_fields)),
        ("management", ManagementPolicy(), ("max_parallel_supers", "max_runs_per_request")),
        ("multi.super.delegation", DelegationSettings(), ("max_parallel_subs",)),
        ("multi.super.delegation.limits", Limits(), ("task_max_attempts", "backend_error_streak")),
        ("skill", SkillSettings(), ("enabled", "max_skill_list_count")),
    ):
        for key in keys:
            assert cfg.get_value(f"{prefix}.{key}") == getattr(model, key)


@pytest.mark.parametrize("parallel,runs", [(3, 4), (14, 17)])
def test_management_limits_follow_admitted_policy(tmp_path, parallel, runs, request):
    from ucagent.runtime.management.service import WorkflowAdmission
    from ucagent.runtime.task_queue import TaskQueue
    from ucagent.runtime.task_store import TaskStore
    from ucagent.util.config import Config

    cfg = Config({"management": {"max_parallel_supers": parallel, "max_runs_per_request": runs}})
    store = TaskStore(tmp_path / "db")
    request.addfinalizer(store.db.close)
    launch = dict(agent_role="super", owner_session_id="session", request_id="request", profile={})
    WorkflowAdmission(str(tmp_path), cfg).apply_policy(launch)
    active = [dict(task_id=str(i), agent_role="super", process_status="running", owner_session_id="session")
              for i in range(parallel)]
    assert TaskQueue.capacity(active[:-1], launch)
    assert not TaskQueue.capacity(active, launch)
    for limit in (None, 0, True, "3"):
        invalid = dict(launch, execution_policy={"max_parallel_supers": limit, "max_runs_per_request": limit})
        with pytest.raises(ValueError, match="max_parallel_supers"):
            TaskQueue.capacity([], invalid)
        with pytest.raises(ValueError, match="max_runs_per_request"):
            store.charge(dict(invalid, submission_key="invalid"))
    for index in range(runs):
        store.charge(dict(launch, submission_key=str(index)))
    assert store.charge(dict(launch, submission_key="0")) == 0
    with pytest.raises(ValueError, match="persistent launch budget"):
        store.charge(dict(launch, submission_key="excess"))
