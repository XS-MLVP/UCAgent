"""Application identity survives Global admission, workspace recovery and container transport."""
from dataclasses import replace
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from test_global_agent import runtime
from test_plugins import _write_local_app
from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.plugins import load_plugin, resolve_default_task_workflow
from ucagent.interfaces.server.api_master import MasterApiServer
from ucagent.util.config import Config
from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV


@pytest.fixture
def sample(tmp_path, monkeypatch):
    """Provide a local application with a declared sibling import root."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv(CONFIG_APPLICATION_SOURCES_ENV, raising=False)
    monkeypatch.delenv("UCAGENT_MASTER_SOURCE", raising=False)
    for name in list(sys.modules):
        if name == "sample_app" or name.startswith("sample_app."):
            monkeypatch.delitem(sys.modules, name)
    project = tmp_path / "provider"
    _write_local_app(project)
    (tmp_path / "shared/src").mkdir(parents=True)
    manifest = project / "ucagent-plugin.toml"
    manifest.write_text(manifest.read_text().replace('python_path = "src"',
                                                   'python_path = ["src", "../shared/src"]'))
    yield load_plugin(str(project), check_dependencies=False)
    for name in list(sys.modules):
        if name == "sample_app" or name.startswith("sample_app."):
            del sys.modules[name]


@pytest.mark.parametrize("applications", [
    ["sample-app:analyze", "toffee-ut"], ["toffee-ut", "sample-app:analyze"],
])
def test_global_payload_digest_matches_master_recomputation(runtime, sample, tmp_path, applications):
    """Master's continuation fingerprint agrees with Global for either application order."""
    helper = load_plugin("toffee-ut", check_dependencies=False)
    runtime.catalog.plugins = {"sample-app": sample, "toffee-ut": helper}
    runtime.catalog.entries["sample-app:analyze"] = SimpleNamespace(
        owner=sample, workflow=sample.plugin.workflows[0], unavailable=None)
    runtime.start_workflow(dict(workflow="sample-app:analyze", dut_name="dut",
        source_workspace=str(runtime.workspace), instruction="Verify"), applications=applications)
    req = next(body for _, path, body in runtime.client.calls if path == "/api/tasks")
    master = MasterApiServer(workspace=str(tmp_path / "master"), cfg=Config({}).freeze())
    try:
        assert req["applications"] == applications
        assert master._workflow_configuration_digest(
            req, req["source_workspace"], req["config"], req["override"]) == req["config_digest"]
    finally:
        master.stop()


@pytest.mark.parametrize("templated", [False, True])
@pytest.mark.parametrize("explicit_workspace", [False, True])
def test_default_workflow_helper_renders_workspace_search_path(sample, tmp_path, monkeypatch,
                                                               templated, explicit_workspace):
    """Selection-only and full task resolution agree for absolute and workspace-templated roots."""
    config = tmp_path / "config.yaml"
    search_path = "{WORKSPACE}/provider" if templated else str(tmp_path / "provider")
    config.write_text(f'applications: [sample-app]\nplugin:\n  search_paths: [{json.dumps(search_path)}]\n')
    monkeypatch.chdir(tmp_path)
    resolved = resolve_task_configuration(str(tmp_path), "dut", config_file=str(config))
    assert resolved.workflow_ref == "sample-app:analyze"
    assert resolve_default_task_workflow(str(config), workspace=str(tmp_path) if explicit_workspace else None
                                        ) == resolved.workflow_config_file


@pytest.mark.parametrize("saved, explicit, expected", [
    (["formal", "toffee-ut:adopt"], None, ["formal", "toffee-ut:adopt"]),
    ([], None, []),
    (["toffee-ut:adopt"], ["formal", "toffee-ut:adopt"], ["formal", "toffee-ut:adopt"]),
    (["toffee-ut:adopt"], [], []),
])
def test_relaunch_recovers_saved_application_composition(tmp_path, monkeypatch, saved, explicit, expected):
    """Workspace-only relaunch preserves selection, including empty lists and explicit replacements."""
    server = MasterApiServer(workspace=str(tmp_path), cfg=Config({}).freeze())
    from ucagent.util.workspace_identity import allocate_task_workspace, write_workspace_identity
    task_id, original = allocate_task_workspace(tmp_path, "Adder", "toffee-ut:adopt")
    from toffee.project import init_project
    init_project(original / "ut_project")
    write_workspace_identity(original, "single", "Adder", task_id=task_id, workflow="toffee-ut:adopt", prepared=True,
                    launch={"applications": saved})
    (original / ".ucagent/ucagent_info.json").write_text(json.dumps({
        "dut_name": "Adder", "workflow_ref": "toffee-ut:adopt" if saved else None,
        "applications": saved, "stage_index": 1, "all_completed": False,
    }))
    ws = server._resolve_relaunch_target(sub_workspace=original.name)["workspace"]
    captured = []

    def capture(req):
        """Stop at process dispatch while retaining the real recovery and validation path."""
        captured.append(req)
        return server._create_task_record({"task_id": req["task_id"], "workspace_id": req["workspace_id"],
                                          "client_id": req["client_id"], "cli_args_structured": req})

    monkeypatch.setattr(server, "_run_task_launch", capture)
    request = {"task_id": ws["task_id"], "workspace_id": ws["workspace_id"]}
    if explicit is not None:
        request["applications"] = explicit
    try:
        if not expected:
            # Empty applications cannot silently change an allocated plugin workflow to YAML.
            with pytest.raises(ValueError, match="Select the task|workflow identity"):
                server._run_relaunch(request)
            assert not captured
            return
        server._run_relaunch(request)
        assert captured[0]["applications"] == expected
        command, _ = server._build_ucagent_command(captured[0],
            {"workspace_dir": str(original), "dut_name": "Adder"},
            {"host": "127.0.0.1", "port": 8765, "password": ""})
        from ucagent.interfaces.cli.arguments import get_args
        args = get_args(command[2:])
        assert args.applications == expected
    finally:
        server.stop()


@pytest.mark.parametrize("mode", ["docker", "docker_swarm", "k8s"])
@pytest.mark.parametrize("mounted", [False, True])
def test_cluster_preserves_local_providers_and_import_roots(sample, tmp_path, monkeypatch, mode, mounted):
    """Each container executor receives exact providers with visible project and sibling paths."""
    mounts = [{"source": str(tmp_path), "target": str(tmp_path)}] if mounted else []
    cfg = Config({'deployment': {'cluster': {'extra_mounts': mounts}}}).freeze()
    server = MasterApiServer(workspace=str(tmp_path / "master"), cfg=cfg)
    monkeypatch.setattr(server, "_append_cluster_launch_debug", lambda *args: None)
    try:
        req = server._normalized_launch_request({"applications": ["sample-app"],
            "application_sources": [sample.source], "use_zip_workspace": True})
        prepared = {"workspace_dir": str(tmp_path / "workspace"), "dut_name": "dut", "use_zip_workspace": True}
        command, env = server._build_ucagent_command(req, prepared,
            {"host": "127.0.0.1", "port": 8765, "password": ""})
        # A config-only provider supplied in requested env must not overwrite the merged selection.
        requested_env = {CONFIG_APPLICATION_SOURCES_ENV: "{}"}
        context = server._cluster_launch_context({"task_id": "test", "resolved_command": command,
            "env": requested_env}, env, prepared, mode)
        assert json.loads(context["env"][CONFIG_APPLICATION_SOURCES_ENV]) == {"sample-app": sample.source}
        assert sample.extra_python_import_roots == (tmp_path / "shared/src",)
        required = (Path(sample.source).parent, *sample.extra_python_import_roots)
        for root in required:
            assert any(root.is_relative_to(Path(target)) and
                       Path(source) / root.relative_to(target) == root for source, target in context["mounts"])
        assert len(context["mounts"]) == (1 if mounted else 2)
        assert "--app" in context["command"]
    finally:
        server.stop()


def test_cluster_maps_running_source_to_daemon_host(tmp_path, monkeypatch):
    """A containerized Master uses the configured host checkout for automatic provider mounts."""
    source = Path(__file__).resolve().parents[1]
    plugin = load_plugin(str(source / "ucagent/applications/ToffeeUT"), check_dependencies=False)
    host = Path("/host/ucagent-checkout")
    monkeypatch.setenv("UCAGENT_MASTER_SOURCE", str(host))
    server = MasterApiServer(workspace=str(tmp_path), cfg=Config({}).freeze())
    monkeypatch.setattr(server, "_append_cluster_launch_debug", lambda *args: None)
    try:
        context = server._cluster_launch_context({"task_id": "test", "resolved_command": ["python", "ucagent.py"]},
            {CONFIG_APPLICATION_SOURCES_ENV: json.dumps({"toffee-ut": plugin.source})},
            {"workspace_dir": str(tmp_path), "use_zip_workspace": True}, "docker")
        project = Path(plugin.source).parent
        assert (str(host / project.relative_to(source)), str(project)) in context["mounts"]
        assert (str(host), "/UCAgent") in context["mounts"]
    finally:
        server.stop()


def test_cluster_keeps_installed_provider_without_host_mount(sample, tmp_path, monkeypatch):
    """Installed application IDs remain image-resolved selectors without source-tree bind mounts."""
    plugin = replace(sample.plugin, name="installed-app")
    monkeypatch.setattr("ucagent.core.plugins._entry_points", lambda: [SimpleNamespace(
        name="installed-app", value="installed.provider:get_plugin", load=lambda: plugin)])
    server = MasterApiServer(workspace=str(tmp_path / "master"), cfg=Config({}).freeze())
    monkeypatch.setattr(server, "_append_cluster_launch_debug", lambda *args: None)
    try:
        context = server._cluster_launch_context({"task_id": "test", "resolved_command": ["python", "ucagent.py"]},
            {CONFIG_APPLICATION_SOURCES_ENV: json.dumps({"installed-app": "installed-app"})},
            {"workspace_dir": str(tmp_path), "use_zip_workspace": True}, "docker")
        assert json.loads(context["env"][CONFIG_APPLICATION_SOURCES_ENV]) == {"installed-app": "installed-app"}
        assert context["mounts"] == []
    finally:
        server.stop()


@pytest.mark.parametrize("mode", ["docker", "docker_swarm", "k8s"])
def test_cluster_worker_grant_stays_out_of_commands_and_diagnostics(tmp_path, mode):
    server = MasterApiServer(workspace=str(tmp_path / "master"), cfg=Config({}).freeze())
    try:
        workspace = tmp_path / "task"
        workspace.mkdir()
        grant = {"task_id": "task-1", "client_id": "run-1", "agent_role": "single",
                 "master": "master:8000 fixture-grant", "workspace": str(workspace),
                 "launch_config": {"layers": [], "overrides": [{"skill.enabled": False}]}}
        log = tmp_path / "diagnostic.txt"
        task = {"task_id": "task-1", "cli_args_structured": {"worker": grant},
                "stdout_log_path": str(log), "resolved_command": [
                    "python", "ucagent.py", "run", str(workspace), "--dut", "DUT",
                    "--connect-master", "observer:8765", "--override", "agent.api_key=fixture-observer"]}
        context = server._cluster_launch_context(task, {}, {"workspace_dir": str(workspace)}, mode)
        assert json.loads(context["env"]["UCAGENT_CLUSTER_WORKER"]) == grant
        assert "fixture-grant" not in str(context["command"])
        assert "observer:8765" in str(context["command"])
        assert "fixture-grant" not in log.read_text() and "fixture-observer" not in log.read_text()
    finally:
        server.stop()
