"""Public entrypoints and architectural dependency boundaries for the package layout."""

from ucagent.launcher.plan import LaunchRequest
import ast
from contextlib import ExitStack
import importlib
import os
from pathlib import Path
import subprocess
import sys
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_public_agent_export_is_the_execution_class():
    """Python callers receive the sole Agent implementation from the public package."""
    from ucagent import VerifyAgent
    from ucagent.core.agent.execution import VerifyAgent as Implementation
    assert VerifyAgent is Implementation
    assert VerifyAgent.__module__ == "ucagent.core.agent.execution"


@pytest.mark.parametrize("entry", ["module", "source", "package_file"])
def test_launch_entrypoints_work_outside_repository(tmp_path, entry):
    """Module, source-script and Master child entrypoints reach the same argument parser."""
    suffix = {"module": ["-m", "ucagent"], "source": [str(ROOT / "ucagent.py")],
              "package_file": [str(ROOT / "ucagent/__main__.py")]}[entry]
    result = subprocess.run([sys.executable, *suffix, "--help"], cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(ROOT)}, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert "Configuration and workflows" in result.stdout
    assert "MCP and HTTP services" in result.stdout


def test_console_script_metadata_resolves_to_the_public_cli():
    """Installed console scripts have an importable destination in the entrypoint package."""
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text())
    path, symbol = metadata["project"]["scripts"]["ucagent"].split(":")
    assert path == "ucagent.launcher.entry"
    assert callable(getattr(importlib.import_module(path), symbol))


def test_shared_application_and_workspace_do_not_depend_on_cli():
    """Workspace and shared task preparation do not know argparse or CLI adapters."""
    paths = [*ROOT.joinpath("ucagent/launcher").glob("*.py"),
             *ROOT.joinpath("ucagent/core/workspace").glob("*.py")]
    for path in paths:
        if path.name == "entry.py":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            assert not any(name == "argparse" or name.startswith("ucagent.interfaces.cli")
                           for name in names), (path, names)


def test_command_backend_assets_follow_the_package_root(tmp_path, monkeypatch):
    """Moving a backend or changing cwd cannot change the installed asset directory."""
    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    from ucagent.util.config import Config

    monkeypatch.chdir(tmp_path)
    backend = UCAgentCmdLineBackend(None, Config({}), client_config="config_opencode.yaml")
    assert backend.executable == "opencode"
    assert "mcp.json" in backend.files


def test_workspace_source_lifetime_is_entrypoint_independent():
    """A Python caller can acquire and release a temporary DUT workspace without CLI state."""
    from ucagent.launcher.workspace import prepare_workspace
    with ExitStack() as cleanup:
        workspace = Path(prepare_workspace(None, "DUT", temporary_prefix="ucagent-layout-",
                                           create_dut=True, cleanup=cleanup))
        assert (workspace / "DUT/__init__.py").is_file()
    assert not workspace.exists()


def test_self_check_uses_package_resource_paths(capsys):
    """CLI self-check locates settings under the package rather than its nested adapter directory."""
    from ucagent.interfaces.cli.actions import do_check
    with pytest.raises(SystemExit) as result:
        do_check()
    assert result.value.code == 0
    assert str(ROOT / "ucagent/setting.yaml") in capsys.readouterr().out


def test_public_package_import_does_not_load_execution_for_management():
    """Importing the package or control registry never imports the Agent implementation eagerly."""
    result = subprocess.run([sys.executable, "-c",
        "import sys; import ucagent; import ucagent.runtime.control.commands; "
        "assert 'ucagent.core.agent.execution' not in sys.modules; "
        "from ucagent import VerifyAgent; assert 'ucagent.core.agent.execution' in sys.modules"],
        cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_python_launch_request_preserves_explicit_workflow_input(tmp_path):
    """A non-CLI caller's workflow and template context reach the shared resolver unchanged."""
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("output: generated\n")

    def template_context(cfg, values):
        """Provide a workflow-specific value from the final task context."""
        return {"TASK_LABEL": values["DUT"]}

    request = LaunchRequest(task_options={"workspace": str(tmp_path), "dut_name": "DUT", "output": None,
        "config_file": "master.yaml", "cfg_override": [{"common.agent.backend.key_name": "blank"}],
        "workflow_config_file": str(workflow), "template_context_factory": template_context,
        "template_target": "rendered", "no_embed_tools": True})
    prepared, plan, options = prepare_launch(request)
    assert prepared.workflow_config_file == str(workflow)
    assert prepared.template_context == {"TASK_LABEL": "DUT"}
    assert options["template_target"] == "rendered"
    assert options["_task_configuration"] is prepared
    assert plan.backend == "blank"


def test_master_and_config_emulation_remain_independent_options():
    """Normalizing a request preserves both Master role and configuration-check intent."""
    from ucagent.interfaces.cli.arguments import get_args
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.preparation import prepare_launch
    args = get_args(["--as-master", "--emulate-config", "--config", "master.yaml"])
    request = LaunchRequest(**parse_launch_options(args))
    assert request.master and request.emulate_config
    with ExitStack() as cleanup:
        prepared, plan, options = prepare_launch(request, cleanup=cleanup)
        assert plan.mode == "master" and "master" in plan.services
        assert not plan.default_model and not plan.model_requested
        assert prepared.cfg.agent.backend.key_name == "blank"
        assert options["dut_name"] == "DUT_TEST"
        project = Path(prepared.project_root)
        assert Path(options["workspace"]) == project / ".ucagent/master"
        assert (project / "DUT_TEST/__init__.py").is_file()
    assert not project.exists()


def test_launch_logging_opens_after_workspace_source_is_ready(tmp_path, monkeypatch):
    """Workspace creation/extraction precedes opening logs that may live in that workspace."""
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch
    workspace = tmp_path / "new-workspace"
    events = []

    def open_log(**options):
        """Observe source readiness at each logging initialization boundary."""
        assert workspace.is_dir()
        events.append("log")

    monkeypatch.setattr("ucagent.launcher.preparation.init_log_logger", open_log)
    monkeypatch.setattr("ucagent.launcher.preparation.init_msg_logger", open_log)
    request = LaunchRequest(task_options={"workspace": str(workspace), "dut_name": "empty", "output": None,
        "config_file": "master.yaml", "cfg_override": [{"common.agent.backend.key_name": "blank"}], "no_embed_tools": True},
        create_workspace=True, log=True)
    prepare_launch(request)
    assert events == ["log", "log"]


def test_core_locale_and_application_preset_have_distinct_owners(tmp_path, monkeypatch):
    """Locale loading and named launch presets retain their precedence at canonical paths."""
    from ucagent.util.config import get_config
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    cfg = get_config("master.yaml", [{"common.agent.backend.key_name": "blank"}], str(tmp_path))
    loaded = cfg.__dict__["_loaded_config_files"]
    locale = str(ROOT / "ucagent/core/locales/zh.yaml")
    preset = str(ROOT / "ucagent/launcher/presets/zh/master.yaml")
    assert locale in loaded and preset in loaded
    assert loaded.index(locale) < loaded.index(preset)
    assert cfg.applications == [] and cfg.stage == []


def test_master_child_entrypoint_exists_in_current_package(tmp_path):
    """Moving server modules deeper does not mislocate the package launcher."""
    from ucagent.interfaces.server.api_master import MasterApiServer
    server = MasterApiServer(workspace=str(tmp_path))
    command, _ = server._build_ucagent_command({"use_zip_workspace": False},
        {"workspace_dir": str(tmp_path), "dut_name": "DUT"},
        {"host": "127.0.0.1", "port": 8765, "password": ""})
    assert Path(command[1]) == ROOT / "ucagent/__main__.py"
    assert Path(command[1]).is_file()


def test_web_console_child_entrypoint_exists_in_current_package():
    """Web terminal subprocesses use the same public package file as Master children."""
    import shlex
    from ucagent.interfaces.server.api_terminal import _build_web_console_command
    command = shlex.split(_build_web_console_command(["toffee-ut", "workspace", "DUT"]))
    assert command[3] == str(ROOT / "ucagent/__main__.py")
    assert Path(command[3]).is_file()
    assert command[4:] == ["toffee-ut", "workspace", "DUT"]


def test_plugin_discovery_group_is_independent_of_loader_module():
    """Moving the loader into core preserves the installed plugin entry-point protocol."""
    from ucagent.core.plugins import PLUGIN_ENTRY_POINT_GROUP
    assert PLUGIN_ENTRY_POINT_GROUP == "ucagent.plugins"
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert "ucagent.applications" in metadata["tool"]["setuptools"]["package-data"]


@pytest.mark.parametrize("config_name", [None, "only-in-package-parent.yaml"])
def test_user_config_does_not_search_package_parent(tmp_path, monkeypatch, config_name):
    """A checkout example or unrelated site-packages YAML cannot become task configuration."""
    from ucagent.util import config
    package = tmp_path / "installation" / "ucagent"
    (package / "util").mkdir(parents=True)
    (package.parent / (config_name or "config.yaml")).write_text("output: unexpected\n")
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(config, "__file__", str(package / "util/config.py"))
    assert config.resolve_user_config_file(config_name, str(tmp_path / "home"), "zh") is None


def test_user_config_search_preserves_user_files_and_bundled_presets(tmp_path, monkeypatch):
    """Local configuration wins over home settings, followed by a packaged named preset."""
    from ucagent.util.config import resolve_user_config_file
    monkeypatch.chdir(tmp_path)
    home = tmp_path / "home"
    (home / ".ucagent").mkdir(parents=True)
    user = home / ".ucagent/config.yaml"
    user.write_text("{}\n")
    assert Path(resolve_user_config_file(None, str(home), "zh")) == user
    local = tmp_path / "config.yaml"
    local.write_text("{}\n")
    assert Path(resolve_user_config_file(None, str(home), "zh")) == local
    preset = Path(resolve_user_config_file("master.yaml", str(home), "zh")).resolve()
    assert preset == ROOT / "ucagent/launcher/presets/zh/master.yaml"


@pytest.mark.parametrize("roots", [None, [], ["missing-directory"]])
def test_master_default_browser_root_is_repository_examples(tmp_path, monkeypatch, roots):
    """Master never creates browsing roots in its package installation."""
    from ucagent.interfaces.server.api_master.server import MasterApiServer
    from ucagent.util.config import Config
    import ucagent
    monkeypatch.chdir(tmp_path)
    installation = tmp_path / "read-only-installation"
    monkeypatch.setattr(ucagent, "__file__", str(installation / "ucagent/__init__.py"))
    server = object.__new__(MasterApiServer)
    server.workspace = str(tmp_path / "management")
    Path(server.workspace).mkdir()
    server.cfg = Config({"launch": {"file_browser_roots": roots}})
    root, = server._resolve_launch_roots()
    assert root["name"] == "examples" and root["path"] == str(ROOT / "examples")
    assert root["id"].startswith("root-") and root["id"] != server._resolve_launch_roots()[0]["id"]
    assert not installation.exists()


def test_master_explicit_browser_roots_are_preserved(tmp_path):
    """Operators can expose source examples or other input directories explicitly."""
    from ucagent.interfaces.server.api_master.server import MasterApiServer
    from ucagent.util.config import Config
    root = tmp_path / "inputs"
    root.mkdir()
    server = object.__new__(MasterApiServer)
    server.workspace = str(tmp_path / "management")
    server.cfg = Config({"launch": {"file_browser_roots": [{"name": "RTL", "path": str(root)}]}})
    roots = server._resolve_launch_roots()
    assert [(item["name"], item["path"]) for item in roots] == [
        ("examples", str(ROOT / "examples")), ("RTL", str(root))]
    assert len({item["id"] for item in roots}) == 2
    # A stale browser must never address a different source at the same position after restart.
    server.cfg = Config({"launch": {"file_browser_roots": [str(tmp_path)]}})
    assert {item["id"] for item in roots}.isdisjoint(item["id"] for item in server._resolve_launch_roots())


def test_runtime_import_root_handles_ancestor_named_ucagent(tmp_path, monkeypatch):
    """Repository and virtualenv directory names cannot truncate the running package root."""
    from ucagent.util import test_tools
    root = tmp_path / "ucagent" / "venv" / "site-packages"
    monkeypatch.setattr(test_tools, "__file__", str(root / "ucagent/util/test_tools.py"))
    assert test_tools.ucagent_lib_path() == str(root)
