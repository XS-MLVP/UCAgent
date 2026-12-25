"""Web launch presets select plugin workflows rather than removed config aliases."""

from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from ucagent.core.plugins import load_plugin, resolve_workflow_ref
from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.interfaces.server.api_master import MasterApiServer
from ucagent.util.config import Config, load_yaml_with_env_vars
from ucagent.util.workspace_identity import allocate_task_workspace, write_workspace_identity


def task_workspace(parent, workflow="toffee-ut:ut"):
    """Declare a task before testing launch configuration against its identity."""
    task_id, root = allocate_task_workspace(parent, "DUT", workflow)
    write_workspace_identity(root, "single", "DUT", task_id=task_id, workflow=workflow, prepared=True)
    return root


@pytest.mark.parametrize("name,selector", [("UT", "toffee-ut:ut"), ("Formal", "formal:formal")])
def test_web_preset_resolves_to_real_workflow_ref(tmp_path, name, selector, monkeypatch):
    """API defaults survive child argv parsing without inheriting the default workflow."""
    root = Path(__file__).resolve().parents[1]
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "config.yaml").write_text("applications: []\n")
    config = Config(load_yaml_with_env_vars(str(root / "ucagent/setting.yaml"))).freeze()
    server = MasterApiServer(workspace=str(tmp_path), cfg=config)
    with TestClient(server._app) as client:
        result = client.get("/api/launch/workflows")
    assert result.status_code == 200
    selected = next(option for option in result.json()["workflows"] if option["workflow"] == selector)
    assert selected["purpose"]
    request = {"applications": [selected["workflow"]], "use_zip_workspace": False}
    command, _ = server._build_ucagent_command(request, {"workspace_dir": str(task_workspace(tmp_path)), "dut_name": "DUT"},
                                              {"host": "127.0.0.1", "port": 8765, "password": ""})
    options = parse_launch_options(get_args(command[2:]))
    assert options["task_options"]["applications"] == [selector]
    assert "--config" not in command and "--output" not in command
    plugin = load_plugin(request["applications"][0].split(":")[0], check_dependencies=False)
    owner, workflow = resolve_workflow_ref([plugin], selector)
    assert owner is plugin and workflow.config_file.is_file()


@pytest.mark.parametrize("field", ["workflow_ref", "plugin_workflow", "workflow"])
def test_launch_rejects_obsolete_workflow_key(tmp_path, field):
    """A stale request must fail before it can launch the default workflow."""
    settings = Path(__file__).resolve().parents[1] / "ucagent/setting.yaml"
    server = MasterApiServer(workspace=str(tmp_path), cfg=Config(load_yaml_with_env_vars(str(settings))).freeze())
    with pytest.raises(ValueError, match="applications"):
        server._normalized_launch_request({field: "toffee-ut:adopt"})


@pytest.mark.parametrize("applications, expected", [
    (["toffee-ut"], ["toffee-ut:ut"]),
    (["formal", "toffee-ut:ut"], ["formal", "toffee-ut:ut"]),
    ([], []),
])
def test_master_normalizes_application_selection(tmp_path, applications, expected):
    """Master uses the same default and unique-workflow rules as direct startup."""
    server = MasterApiServer(workspace=str(tmp_path), cfg=Config({}).freeze())
    request = server._normalized_launch_request({"applications": applications})
    assert request["applications"] == expected
    assert request.get("workflow") == ("toffee-ut:ut" if expected else None)


@pytest.mark.parametrize("applications", [["toffee-ut", "formal"], ["toffee-ut:ut", "formal:formal"], ["toffee-ut:"], "toffee-ut", None])
def test_master_rejects_ambiguous_or_malformed_selection(tmp_path, applications):
    """Admission cannot postpone malformed application selection to a child process."""
    server = MasterApiServer(workspace=str(tmp_path), cfg=Config({}).freeze())
    with pytest.raises(ValueError):
        server._normalized_launch_request({"applications": applications})


def test_master_empty_selection_suppresses_child_defaults(tmp_path):
    """Empty application and plugin lists survive conversion to child CLI arguments."""
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch
    server = MasterApiServer(workspace=str(tmp_path), cfg=Config({}).freeze())
    request = {"applications": [], "plugin": [], "use_zip_workspace": False}
    command, _ = server._build_ucagent_command(request, {"workspace_dir": str(task_workspace(tmp_path)), "dut_name": "DUT"},
        {"host": "127.0.0.1", "port": 8765, "password": ""})
    prepared, _, _ = prepare_launch(LaunchRequest(**parse_launch_options(get_args(command[2:]))))
    assert prepared.workflow_ref is None
    assert prepared.plugins == ()


def test_master_pins_exact_manifest_source(tmp_path, monkeypatch):
    """A pinned manifest reaches the child as an exact provider, not a discovery hint."""
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch
    root = Path(__file__).resolve().parents[1]
    manifest = root / "ucagent/applications/ToffeeUT/ucagent-plugin.toml"
    server = MasterApiServer(workspace=str(tmp_path), cfg=Config({}).freeze())
    request = {"applications": ["toffee-ut:ut"], "application_sources": [str(manifest)], "use_zip_workspace": False}
    command, env = server._build_ucagent_command(request, {"workspace_dir": str(task_workspace(tmp_path)), "dut_name": "DUT"},
        {"host": "127.0.0.1", "port": 8765, "password": ""})
    from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV
    monkeypatch.setenv(CONFIG_APPLICATION_SOURCES_ENV, env[CONFIG_APPLICATION_SOURCES_ENV])
    prepared, _, _ = prepare_launch(LaunchRequest(**parse_launch_options(get_args(command[2:]))))
    assert prepared.workflow_ref == "toffee-ut:ut"
    owner, = (item for item in prepared.plugins if item.plugin.kind == "application")
    assert Path(owner.selector).resolve() == manifest


@pytest.mark.parametrize("installed_collision", [False, True])
def test_master_local_provider_reaches_child(tmp_path, monkeypatch, installed_collision):
    """Master search paths and explicit provider pins survive a child working-directory change."""
    import sys
    from types import SimpleNamespace
    from test_plugins import _write_local_app
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "provider"
    for name in list(sys.modules):
        if name == "sample_app" or name.startswith("sample_app."):
            monkeypatch.delitem(sys.modules, name)
    _write_local_app(project)
    settings = {"plugin": {"search_paths": [str(project)]}}
    request = {"applications": ["sample-app"], "use_zip_workspace": False}
    if installed_collision:
        monkeypatch.setattr("ucagent.core.plugins._entry_points", lambda: [
            SimpleNamespace(name="sample-app", value="installed.provider:get_plugin")])
        request["application_sources"] = [str(project)]
    server = MasterApiServer(workspace=str(tmp_path), cfg=Config(settings).freeze())
    try:
        request = server._normalized_launch_request(request)
        child = task_workspace(tmp_path, "sample-app:analyze")
        command, env = server._build_ucagent_command(request,
            {"workspace_dir": str(child), "dut_name": "DUT"},
            {"host": "127.0.0.1", "port": 8765, "password": ""})
        monkeypatch.chdir(child)
        monkeypatch.setenv(CONFIG_APPLICATION_SOURCES_ENV, env[CONFIG_APPLICATION_SOURCES_ENV])
        prepared, _, _ = prepare_launch(LaunchRequest(**parse_launch_options(get_args(command[2:]))))
        assert prepared.workflow_ref == "sample-app:analyze"
        owner, = (item for item in prepared.plugins if item.plugin.kind == "application")
        assert Path(owner.source) == project / "ucagent-plugin.toml"
    finally:
        server.stop()
