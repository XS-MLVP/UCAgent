"""Public entrypoints and architectural dependency boundaries for the package layout."""

from ucagent.launcher.plan import LaunchRequest
import ast
from contextlib import ExitStack
import importlib
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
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
    assert "run SOURCE" in result.stdout
    assert "config" in result.stdout and "doctor" in result.stdout


def test_console_script_metadata_resolves_to_the_public_cli():
    """Installed console scripts have an importable destination in the entrypoint package."""
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text())
    path, symbol = metadata["project"]["scripts"]["ucagent"].split(":")
    assert path == "ucagent.launcher.entry"
    assert callable(getattr(importlib.import_module(path), symbol))


def test_installed_help_matches_checkout_outside_repository(tmp_path):
    """Exercise the installed executable without letting PYTHONPATH mask a stale package."""
    executable = Path(sysconfig.get_path("scripts")) / ("ucagent.exe" if os.name == "nt" else "ucagent")
    if not executable.is_file():
        pytest.skip("Console entrypoint comparison requires an installed UCAgent")
    env = dict(os.environ, COLUMNS="100", NO_COLOR="1")
    env.pop("PYTHONPATH", None)
    for args in (["--help"], ["run", "--help"], ["master", "--help"]):
        source = subprocess.run([sys.executable, ROOT / "ucagent.py", *args], cwd=tmp_path,
                                env=env, capture_output=True, text=True, timeout=30, check=True)
        installed = subprocess.run([executable, *args], cwd=tmp_path, env=env,
                                   capture_output=True, text=True, timeout=30, check=True)
        assert installed.stdout == source.stdout, f"Help from {executable} differs from {ROOT / 'ucagent.py'}"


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
    assert do_check() == 0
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
    from master_workspace_fixture import yaml_worker_workspace
    workspace = yaml_worker_workspace(tmp_path)
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("output: generated\n")

    def template_context(cfg, values):
        """Provide a workflow-specific value from the final task context."""
        return {"TASK_LABEL": values["DUT"]}

    request = LaunchRequest(task_options={"workspace": str(workspace), "dut_name": "DUT", "output": None,
        "config_file": str(Path(__file__).parent / "fixtures/runtime/framework.yaml"), "cfg_override": [{"common.agent.backend.key_name": "langchain", "single.execution.embed_tools": "off"}],
        "workflow_config_file": str(workflow), "template_context_factory": template_context,
        "template_target": "rendered"})
    prepared, plan, options = prepare_launch(request)
    assert prepared.workflow_config_file == str(workflow)
    assert prepared.template_context == {"TASK_LABEL": "DUT"}
    assert options["template_target"] == "rendered"
    assert options["_task_configuration"] is prepared
    assert plan.backend == "langchain"


def test_master_rejects_workflow_mode():
    from ucagent.interfaces.cli.arguments import get_args
    with pytest.raises(SystemExit):
        get_args(["master", "--single"])


def test_launch_logging_opens_after_workspace_source_is_ready(tmp_path, monkeypatch):
    """A configuration test creates its temporary workspace before opening logs there."""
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
    config = tmp_path / "launch.yaml"
    config.write_text("applications: []\nstage: [{name: inspect, desc: inspect, task: check}]\n")
    request = LaunchRequest(task_options={"workspace": str(workspace), "dut_name": "empty", "output": None,
        "config_file": str(config), "cfg_override": [{"common.agent.backend.key_name": "langchain", "single.execution.embed_tools": "off"}]},
        create_workspace=True, emulate_config=True, log=True)
    prepare_launch(request)
    assert events == ["log", "log"]


def test_core_locale_precedes_user_config(tmp_path, monkeypatch):
    from ucagent.util.config import get_config
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    config = tmp_path / "user.yaml"
    config.write_text("applications: []\nstage: []\n")
    cfg = get_config(str(config), [], str(tmp_path))
    loaded = cfg.__dict__["_loaded_config_files"]
    assert loaded.index(str(ROOT / "ucagent/core/locales/zh.yaml")) < loaded.index(str(config))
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
    from ucagent.interfaces.cli.arguments import get_args
    arguments = ["run", "DUT", "--app", "toffee-ut", "--ui", "web"]
    command = shlex.split(_build_web_console_command(arguments))
    assert command[3] == str(ROOT / "ucagent/__main__.py")
    assert Path(command[3]).is_file()
    assert command[4:] == arguments
    assert get_args(command[4:]).applications == ["toffee-ut"]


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
    assert config.resolve_user_config_file(config_name) is None


def test_user_config_search_preserves_user_files(tmp_path, monkeypatch):
    """Local configuration wins over home settings."""
    from ucagent.util.config import resolve_user_config_file
    monkeypatch.chdir(tmp_path)
    home = tmp_path / "home"
    (home / ".ucagent").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    user = home / ".ucagent/config.yaml"
    user.write_text("{}\n")
    assert resolve_user_config_file(None) is None
    local = tmp_path / "config.yaml"
    local.write_text("{}\n")
    assert Path(resolve_user_config_file(None)) == local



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
    server.cfg = Config({'management': {'file_browser_roots': roots}})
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
    server.cfg = Config({'management': {'file_browser_roots': [{'name': 'RTL', 'path': str(root)}]}})
    roots = server._resolve_launch_roots()
    assert [(item["name"], item["path"]) for item in roots] == [
        ("examples", str(ROOT / "examples")), ("RTL", str(root))]
    assert len({item["id"] for item in roots}) == 2
    # A stale browser must never address a different source at the same position after restart.
    server.cfg = Config({'management': {'file_browser_roots': [str(tmp_path)]}})
    assert {item["id"] for item in roots}.isdisjoint(item["id"] for item in server._resolve_launch_roots())


def test_runtime_import_root_handles_ancestor_named_ucagent(tmp_path, monkeypatch):
    """Repository and virtualenv directory names cannot truncate the running package root."""
    from ucagent.util import test_tools
    root = tmp_path / "ucagent" / "venv" / "site-packages"
    monkeypatch.setattr(test_tools, "__file__", str(root / "ucagent/util/test_tools.py"))
    assert test_tools.ucagent_lib_path() == str(root)
