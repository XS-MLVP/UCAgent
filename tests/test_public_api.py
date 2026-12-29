"""The package root exposes a small, lazy framework API."""

import importlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
import ucagent
import sys

from ucagent import (
    Argument,
    BaseReadWrite,
    BatchTask,
    Checker,
    CommandRequirement,
    CommandSpec,
    Config,
    ManagerTool,
    Plugin,
    PluginContext,
    PluginError,
    PluginLaunchContext,
    PluginLaunchHooks,
    PluginWorkflow,
    PreparationOptions,
    UCTool,
    WorkspacePreparation,
    load_runtime_config,
    prepare_new_task,
    read_workspace_identity,
    runtime_progress_path,
    stop_task_execution,
    task_directory,
    to_mcp_tool,
)
from ucagent.core.checkers.base import Checker as CheckerImplementation
from ucagent.core.tools.uctool import UCTool as ToolImplementation


# Child interpreters do not inherit the sys.path setup from conftest.py.
REPO_ROOT = Path(__file__).resolve().parents[1]


def test_root_exports_stable_extension_contract():
    """Public names resolve to the existing implementations."""
    assert Checker is CheckerImplementation
    assert UCTool is ToolImplementation
    assert issubclass(ManagerTool, UCTool)
    assert all(callable(value) for value in (
        Argument, BaseReadWrite, BatchTask, CommandRequirement, CommandSpec, Config,
        Plugin, PluginContext, PluginError, PluginLaunchContext, PluginLaunchHooks,
        PluginWorkflow, PreparationOptions,
        WorkspacePreparation, load_runtime_config, prepare_new_task, read_workspace_identity, runtime_progress_path, stop_task_execution, task_directory, to_mcp_tool,
    ))


def test_importing_ucagent_does_not_eagerly_load_agent_execution():
    """The convenience facade keeps package import lightweight."""
    subprocess.run(
        [sys.executable, "-c",
         "import sys, ucagent; assert 'ucagent.core.agent.execution' not in sys.modules"],
        check=True,
        cwd=REPO_ROOT,
    )


@pytest.mark.parametrize("generated_version", [None, "2.3.2.dev1"])
def test_source_tree_runtime_is_independent_of_generated_version(tmp_path, generated_version):
    """Version metadata left by a local build must not classify the checkout as a wheel."""
    package = tmp_path / "ucagent"
    package.mkdir()
    (package / "__init__.py").touch()
    shutil.copyfile(REPO_ROOT / "ucagent/version.py", package / "version.py")
    for name in ("ucagent.py", "pyproject.toml"):
        (tmp_path / name).touch()
    if generated_version:
        (package / "_version.py").write_text(f"__version__ = {generated_version!r}\n")
    subprocess.run(
        [sys.executable, "-ES", "-c", "from ucagent import version; assert version.SOURCE_TREE_RUNTIME; "
         f"assert version.__version__ == {generated_version or '2.0.0+source.code'!r}"],
        check=True, cwd=tmp_path,
    )


def test_root_api_contains_only_declared_extension_types_and_metadata():
    """Users see the supported contract without internal UI/runtime aliases."""
    expected = {
        "VerifyAgent", "AgentBackendBase", "Argument", "BaseReadWrite",
        "BatchTask", "Checker", "CommandRequirement", "CommandSpec", "Config",
        "EmptyArgs", "ExecutionRequest", "ExecutionResult", "LocalExecutor",
        "ManagerTool", "OperationCancelled", "OperationFailure", "ProcessDispatcher", "ProcessExecutor",
        "PLUGIN_API_VERSION", "Plugin", "PluginContext", "PluginError", "PluginWorkflow",
        "PluginLaunchContext", "PluginLaunchHooks",
        "PreparationOptions", "UCTool", "WorkspacePreparation", "load_runtime_config", "to_mcp_tool",
        "resolve_agent_config", "explain_agent_config", "prepare_new_task", "read_workspace_identity", "runtime_progress_path", "stop_task_execution", "task_directory",
        "__version__", "__author__", "__email__", "__description__", "banner", "SOURCE_TREE_RUNTIME",
    }
    assert set(ucagent.__all__) == expected
    assert expected <= set(dir(ucagent))
    for name in ("RuntimeHost", "Console", "_XpraRoute", "ApplicationWorkspaceArchiveError", "info"):
        with pytest.raises(AttributeError, match=name):
            getattr(ucagent, name)


def test_public_exports_resolve_in_fresh_process_in_both_orders():
    """Cold imports cannot rely on cached symbols or one fortunate import order."""
    for order in (ucagent.__all__, list(reversed(ucagent.__all__))):
        subprocess.run([sys.executable, "-c", """
import json
import sys
import ucagent
for name in json.loads(sys.argv[1]):
    value = getattr(ucagent, name)
    assert getattr(ucagent, name) is value
""", json.dumps(order)], check=True, timeout=30, cwd=REPO_ROOT)


def test_extension_errors_and_backend_keep_implementation_identity():
    """Plugin cancellation and failure must be caught by the runtime's exact types."""
    from ucagent import AgentBackendBase, OperationCancelled, OperationFailure
    from ucagent.runtime.operations import OperationCancelled as Cancelled, OperationFailure as Failure
    from ucagent.core.backends.base import AgentBackendBase as Implementation

    assert AgentBackendBase is Implementation
    assert OperationCancelled is Cancelled
    assert OperationFailure is Failure
    with pytest.raises(Cancelled):
        raise OperationCancelled()


@pytest.mark.parametrize("error", [ImportError("missing dependency"), AttributeError("broken export"), KeyError("broken module")])
def test_public_resolution_preserves_implementation_errors(monkeypatch, error):
    """An existing export's load failure must not masquerade as an unknown name."""
    api = importlib.import_module("ucagent.api")
    monkeypatch.delitem(vars(ucagent), "Checker", raising=False)

    def fail_import(module_name):
        """Represent a failure inside the implementing module."""
        raise error

    monkeypatch.setattr(api, "import_module", fail_import)
    with pytest.raises(type(error)) as caught:
        ucagent.Checker
    assert caught.value is error


def test_public_basic_extensions_do_not_load_application_or_model_providers():
    """Plugin declarations and ordinary tools are usable without launch/model stacks."""
    subprocess.run([sys.executable, "-c", """
import sys
from ucagent import Checker, UCTool, Plugin, PluginLaunchContext, PluginLaunchHooks, PluginWorkflow, Config, ManagerTool
assert issubclass(ManagerTool, UCTool)
for name in sys.modules:
    assert not name.startswith(('ucagent.launcher', 'ucagent.interfaces', 'langchain_openai', 'torch', 'transformers')), name
"""], check=True, timeout=30, cwd=REPO_ROOT)
