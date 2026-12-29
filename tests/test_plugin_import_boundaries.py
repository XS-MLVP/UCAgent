"""Keep plugin dependencies within the documented Python extension interfaces."""

import ast
import importlib
from pathlib import Path

import pytest

from ucagent import __all__ as ROOT_API
from ucagent.api import _EXPORTS

ROOT = Path(__file__).resolve().parents[1]
# These are supported names, not permission to use arbitrary module attributes.
# Keep the public contract in docs/content/03_develop/09_plugins*.md synchronized.
MODULE_API = {
    "ucagent.core.checkers": {"Checker", "BatchTask", "BashScriptChecker"},
    "ucagent.core.checkers.base": {"format_stage_args_examples"},
    "ucagent.core.plugins": {"load_plugin"},
    "ucagent.core.workspace.preparation": {"rtl_source", "picker_export_command", "PICKER_SIMULATORS", "simulator_rw_mode"},
    "ucagent.util.config": {"get_config"},
    "ucagent.util.persistence": {"atomic_json", "DirectoryLease"},
    "ucagent.util.diff_ops": {
        "append_ignore_file", "get_current_branch", "get_dirty_files", "get_untracked_files",
        "git_add_and_commit", "has_untracked_files", "init_git_repo", "is_dirty", "new_branch",
    },
    "ucagent.util.file_policy": {
        "normalize_relative_path", "resolve_workspace_path",
        "deepest_matching_write_entry", "is_file_writeable", "wildcard_entry_overlaps", "write_entry_has_wildcards",
    },
    "ucagent.util.functions": {
        "dump_as_json", "find_files_by_glob", "find_files_by_pattern", "fmt_time_stamp",
        "import_class_from_str", "load_json_file", "load_ucagent_info", "make_llm_tool_ret",
        "match_pattern_list", "rm_workspace_prefix", "save_json_file",
    },
    "ucagent.util.log": {
        "debug", "echo", "echo_g", "echo_r", "echo_y", "error", "info", "log_msg",
        "str_error", "str_info", "warning",
    },
    "ucagent.util.markdown": {"ensure_markdown_file_heading_spacing", "ensure_markdown_heading_spacing"},
    "ucagent.util.test_tools": {"ucagent_lib_path"},
    "ucagent.util.waveform_viewer": {
        "WAVEFORM_METADATA_LOCK", "WAVEFORM_VIEWER_MARKER", "WaveformViewerProtocolError",
        "build_waveform_metadata", "build_waveform_viewer_markdown_link", "build_waveform_viewer_url",
        "load_waveform_metadata", "normalize_waveform_viewer_payload", "parse_waveform_viewer_markdown_link", "resolve_workspace_path",
        "serialize_waveform_metadata", "validate_waveform_metadata", "waveform_viewer_semantics", "write_waveform_metadata",
    },
}
ROOT_LOCATIONS = {module + "." + name for module, name in _EXPORTS.values()}


def plugin_import_errors(source):
    """Check explicit imports and module attributes used by maintained plugins."""
    tree = ast.parse(source)
    aliases = {}
    errors = []

    def check(module, name, line):
        """Accept only documented attributes, preferring roots for extension types."""
        if module == "ucagent":
            allowed = set(ROOT_API) | {"__file__", "__path__", "__name__"}
        else:
            allowed = MODULE_API.get(module, set())
        if name not in allowed or module + "." + name in ROOT_LOCATIONS:
            errors.append(f"{line}: unsupported interface {module}.{name}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "ucagent" or alias.name.startswith("ucagent."):
                    if alias.name != "ucagent" and alias.name not in MODULE_API:
                        errors.append(f"{node.lineno}: unsupported module {alias.name}")
                    aliases[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            if node.module == "ucagent" or node.module.startswith("ucagent."):
                for alias in node.names:
                    submodule = node.module + "." + alias.name
                    if submodule in MODULE_API:
                        aliases[alias.asname or alias.name] = submodule
                    else:
                        check(node.module, alias.name, node.lineno)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            module = aliases.get(ast.unparse(node.value))
            if module is not None:
                check(module, node.attr, node.lineno)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr" and node.args:
            module = aliases.get(ast.unparse(node.args[0]))
            if module is not None:
                name = node.args[1] if len(node.args) > 1 else None
                if isinstance(name, ast.Constant) and isinstance(name.value, str):
                    check(module, name.value, node.lineno)
                else:
                    errors.append(f"{node.lineno}: dynamic access to {module} requires an explicit interface")
    return errors


@pytest.mark.parametrize("source", [
    "from ucagent import Checker, Plugin",
    "from ucagent.util.log import info as log_info",
    "import ucagent.util.functions as fc\nfc.load_json_file('report.json')",
    "from ucagent.util import diff_ops\ndiff_ops.is_dirty('.')",
    "import ucagent\nucagent.__file__",
    "import ucagent.core.checkers\nresolve('Checker', ucagent.core.checkers)",
])
def test_documented_plugin_import_forms_are_allowed(source):
    """Supported symbols, module aliases and class resolution remain available."""
    assert not plugin_import_errors(source)


@pytest.mark.parametrize("source", [
    "from ucagent import RuntimeHost",
    "from ucagent.runtime.task_workspaces import prepare_new_task",
    "from ucagent.util.persistence import directory_scope",
    "from ucagent.core.checkers.base import Checker",
    "from ucagent.util.functions import an_internal_helper",
    "import ucagent.util.functions as fc\nfc.an_internal_helper()",
    "from ucagent.util import functions as fc\ngetattr(fc, 'an_internal_helper')",
    "import ucagent as framework\nframework.RuntimeHost",
    "from ucagent.interfaces.terminal.console import Console",
    "def register():\n    from ucagent.util.log import _LOG_LOCK",
    "from ucagent.util.functions import *",
])
def test_internal_plugin_dependencies_are_rejected(source):
    """Changing import spelling cannot grant access to an internal implementation."""
    assert plugin_import_errors(source)


@pytest.mark.parametrize('collection', ['ucagent/applications', 'ucagent/plugins', 'examples/ProcessPlugin'])
def test_maintained_plugin_sources_use_supported_interfaces(collection):
    """Plugin implementations and copied scripts use the same public contract."""
    failures = []
    folder = ROOT / collection
    for path in folder.rglob("*.py"):
        relative = path.relative_to(folder)
        if "tests" in relative.parts or path.is_symlink():
            continue
        source = path.read_text()
        try:
            errors = plugin_import_errors(source)
        except SyntaxError:
            # Rendered templates are exercised by the owning plugin's tests.
            assert "templates" in relative.parts and "{{" in source, path
            continue
        failures.extend(f"{path.relative_to(ROOT)}:{error}" for error in errors)
    assert not failures, "\n".join(failures)


def test_documented_specialized_names_exist():
    """The supported list cannot promise missing helpers or obsolete spellings."""
    for module_name, names in MODULE_API.items():
        module = importlib.import_module(module_name)
        for name in names:
            assert hasattr(module, name), (module_name, name)
