#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plugin manager tools, runtime snapshot hooks, and framework neutrality."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from ucagent.core.plugins import (
    LoadedPlugin,
    Plugin,
    PluginError,
    create_plugin_manager_tools_registry,
    create_plugin_runtime_hooks,
    plugin_summary,
)
from ucagent.core.stage.vmanager import ManagerTool
from ucagent.util.config import (
    Config,
    build_runtime_config,
    load_runtime_config,
    save_runtime_config,
    validate_runtime_config,
)


def _loaded(name: str, **fields) -> LoadedPlugin:
    """Build one selected plugin contributing the given fields."""

    plugin = Plugin(
        name=name,
        version="1.0.0",
        description="test plugin",
        root=Path("."),
        **fields,
    )
    return LoadedPlugin(plugin=plugin, selector=name, source="test")


class _ExampleManagerTool(ManagerTool):
    """A minimal manager tool for registry validation."""

    name: str = "ExampleCheck"
    description: str = "Collision probe."

    def _run(self) -> str:
        """Return the probe result."""

        return "probe"


class _SilentManagerTool(_ExampleManagerTool):
    """A distinct provider trying to register the same name."""


class _ReservedKeyHook:
    """Contribute a framework-reserved snapshot key to prove rejection."""

    def snapshot_sections(self, cfg):
        """Return a section colliding with the framework namespace."""

        return {"runtime_options": {"injected": True}}


class _BadSectionHook:
    """Contribute a non-mapping snapshot section."""

    def snapshot_sections(self, cfg):
        """Return an invalid section shape."""

        return ["not", "a", "mapping"]


class _UnsafeValueHook:
    """Contribute a value the JSON snapshot cannot round-trip."""

    def snapshot_sections(self, cfg):
        """Return a section holding a non-JSON-safe set."""

        return {"probe_section": {"tags": {"a", "b"}}}


class _ProbeSectionHook:
    """Contribute one plain section for duplicate-key probing."""

    def snapshot_sections(self, cfg):
        """Return a JSON-safe probe section."""

        return {"probe_section": "value"}


def test_manager_tool_registry_dedupes_the_same_class():
    registry = create_plugin_manager_tools_registry(
        [
            _loaded("one", manager_tools=(_ExampleManagerTool,)),
            _loaded("two", manager_tools=(_ExampleManagerTool,)),
        ]
    )
    assert registry == {"ExampleCheck": _ExampleManagerTool}


def test_manager_tool_registry_rejects_name_collision():
    with pytest.raises(PluginError, match="Duplicate plugin manager tool name"):
        create_plugin_manager_tools_registry(
            [
                _loaded("one", manager_tools=(_ExampleManagerTool,)),
                _loaded("two", manager_tools=(_SilentManagerTool,)),
            ]
        )


def test_manager_tool_registry_rejects_non_class_contribution():
    with pytest.raises(PluginError, match="manager_tools must be classes"):
        create_plugin_manager_tools_registry(
            [_loaded("one", manager_tools=(_ExampleManagerTool(),))]
        )


def test_plugin_summary_and_registry_validate_manager_tools():
    """Plugin validation and task startup must reject the same invalid declarations."""
    class RequiresArgument(_ExampleManagerTool):
        """A required Pydantic field prevents unbound construction."""

        required: str

    class PaddedName(_ExampleManagerTool):
        """A name with surrounding spaces cannot be looked up reliably."""

        name: str = ' ExampleCheck '

    for cls, message in [(object, 'subclass ManagerTool'), (RequiresArgument, 'without arguments'),
                         (PaddedName, 'surrounding whitespace')]:
        loaded = _loaded('invalid', manager_tools=(cls,))
        with pytest.raises(PluginError, match=message):
            plugin_summary(loaded)
        with pytest.raises(PluginError, match=message):
            create_plugin_manager_tools_registry([loaded])


def test_runtime_hooks_instantiate_once_per_class():
    hooks = create_plugin_runtime_hooks(
        [
            _loaded("one", runtime_hooks=(_ProbeSectionHook,)),
            _loaded("two", runtime_hooks=(_ProbeSectionHook,)),
        ]
    )
    assert [type(hook) for hook in hooks] == [_ProbeSectionHook]


def test_runtime_hooks_reject_same_name_different_class():
    first = type("SameHookName", (), {})
    second = type("SameHookName", (), {})
    with pytest.raises(PluginError, match="Duplicate plugin runtime hook name"):
        create_plugin_runtime_hooks(
            [
                _loaded("one", runtime_hooks=(first,)),
                _loaded("two", runtime_hooks=(second,)),
            ]
        )


def test_plugin_summary_lists_manager_tools_and_hooks():
    summary = plugin_summary(
        _loaded(
            "one",
            manager_tools=(_ExampleManagerTool,),
            runtime_hooks=(_ProbeSectionHook,),
        )
    )
    assert summary["manager_tools"] == ["ExampleCheck"]
    assert summary["runtime_hooks"] == ["_ProbeSectionHook"]


def _runtime_cfg():
    """Provide the framework inputs needed to publish a runtime snapshot."""
    cfg = Config({})
    cfg._temp_cfg = {"DUT": "Adder", "OUT": "output"}
    return cfg


def test_runtime_config_merges_hook_sections(tmp_path):
    hooks = [_ProbeSectionHook()]
    snapshot = build_runtime_config(_runtime_cfg(), snapshot_hooks=hooks)
    assert snapshot["probe_section"] == "value"
    validate_runtime_config(snapshot, snapshot_hooks=hooks)
    path = save_runtime_config(str(tmp_path), _runtime_cfg(), snapshot_hooks=hooks)
    assert load_runtime_config(str(tmp_path)) == json.loads(path.read_text(encoding="utf-8"))


def test_runtime_config_rejects_hook_reserved_key():
    with pytest.raises(ValueError, match="reserved or duplicate key"):
        build_runtime_config(
            _runtime_cfg(), snapshot_hooks=[_ReservedKeyHook()]
        )


def test_runtime_config_rejects_hook_duplicate_section_key():
    with pytest.raises(ValueError, match="reserved or duplicate key"):
        build_runtime_config(
            _runtime_cfg(),
            snapshot_hooks=[_ProbeSectionHook(), _ProbeSectionHook()],
        )


def test_runtime_config_rejects_hook_bad_section_shape():
    with pytest.raises(ValueError, match="non-empty string keys"):
        build_runtime_config(_runtime_cfg(), snapshot_hooks=[_BadSectionHook()])


def test_runtime_config_rejects_hook_non_json_safe_value():
    with pytest.raises(ValueError, match="non-JSON-safe"):
        build_runtime_config(_runtime_cfg(), snapshot_hooks=[_UnsafeValueHook()])


def test_framework_core_stays_test_domain_neutral():
    """No pytest/test-report protocol token may re-enter the framework core."""

    forbidden = (
        "runtestcases",
        "runpytest",
        "classify_pytest_execution",
        "current_test_report",
        "test_output_dir",
    )
    offenders = []
    # Bundled workflow trees under ucagent/applications/ legitimately own the
    # pytest protocol; this guard covers the framework core only.
    package = REPO_ROOT / "ucagent"
    paths = sorted(path for root in package.iterdir() if root.name not in {"applications", "plugins"}
                   for path in (root.rglob("*.py") if root.is_dir() else (root,)) if path.suffix == ".py")
    for path in paths:
        text = path.read_text(encoding="utf-8").lower()
        offenders.extend(
            f"{path.relative_to(REPO_ROOT)}:{token}"
            for token in forbidden
            if token in text
        )
        # Removing the repository test runner cache is not a task/report protocol.
        if "pytest" in text.replace(".pytest_cache", ""):
            offenders.append(f"{path.relative_to(REPO_ROOT)}:pytest")
    assert offenders == []
