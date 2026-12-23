"""Verify public runtime commands, dispatch, API owners and source references."""

from __future__ import annotations

import ast
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import sysconfig

import pytest


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
CONTRACT_FILE = REPOSITORY_ROOT / "tests/fixtures/runtime/command_contract.json"


@pytest.fixture(scope="module")
def contract() -> dict:
    """Load the public command contract without constructing any agent."""
    return json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def _class_members(path: Path, class_name: str) -> dict[str, ast.AST]:
    """Read declared methods and assignment aliases from a class, without imports."""
    module = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    classes = [
        node for node in module.body
        if isinstance(node, ast.ClassDef) and node.name == class_name
    ]
    assert len(classes) == 1, f"Expected one {class_name} declaration in {path}"
    members = {}
    for node in classes[0].body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            members[node.name] = node
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    members[target.id] = node.value
    return members


def _assert_repository_path(relative: str) -> Path:
    """Require an existing file inside the repository."""
    path = Path(relative)
    assert not path.is_absolute() and ".." not in path.parts, relative
    resolved = (REPOSITORY_ROOT / path).resolve()
    assert resolved.is_relative_to(REPOSITORY_ROOT), relative
    assert resolved.is_file(), f"Inventory references missing file: {relative}"
    return resolved


def test_custom_command_inventory_matches_source(contract: dict) -> None:
    """Retain the frozen baseline decisions while verifying the retired source is absent."""
    recorded = [item["source_symbol"] for item in contract["commands"]]
    assert len(recorded) == len(set(recorded))
    assert recorded == contract["baseline"]["command_symbols"]
    assert not (REPOSITORY_ROOT / contract["baseline"]["source_file"]).exists()


def test_business_aliases_have_explicit_canonical_destinations(contract: dict) -> None:
    """Aliases cannot hide removed commands, create cycles, or lose their owner."""
    entries = {item["name"]: item for item in contract["commands"]}
    for item in contract["commands"] + contract["inherited_commands"]:
        if item["disposition"] == "remove":
            assert item["canonical_name"] is None and item["owner"] is None, item
            continue
        canonical = item["canonical_name"]
        assert canonical in entries, item["name"]
        target = entries[canonical]
        assert target["disposition"] != "remove", item["name"]
        assert target["canonical_name"] == canonical, f"Alias chain: {item['name']}"
        if "source_kind" in item:
            assert item["owner"] == target["owner"], item["name"]


def test_inherited_debugger_surface_is_classified(contract: dict) -> None:
    """Inherited commands must be removed or explicitly bound as business aliases."""
    stdlib_pdb = Path(sysconfig.get_path("stdlib")) / "pdb.py"
    members = _class_members(stdlib_pdb, "Pdb")
    custom = {item["name"] for item in contract["commands"]}
    actual = {name[3:] for name in members if name.startswith("do_")} - custom
    entries = {item["name"]: item for item in contract["inherited_commands"]}
    assert len(entries) == len(contract["inherited_commands"])
    # The inventory includes debugger-only names found in both Python 3.12 and
    # 3.13; an absent optional name must not become a required product command.
    assert not actual - entries.keys(), f"Unclassified inherited commands: {actual - entries.keys()}"
    aliases = {name: item["canonical_name"] for name, item in entries.items()
               if item["disposition"] != "remove"}
    assert aliases == {"c": "loop", "cont": "loop", "h": "help"}
    for alias, canonical in aliases.items():
        declaration = members["do_" + alias]
        assert isinstance(declaration, ast.Name) and declaration.id.startswith("do_")
        target = next(item for item in contract["commands"] if item["source_symbol"] == declaration.id)
        assert target["canonical_name"] == canonical
    assert entries["clear"]["disposition"] == "remove"


def test_frontend_clear_is_distinct_from_debugger_clear(contract: dict) -> None:
    """Keep TUI output clearing without retaining PDB breakpoint clearing."""
    entries = contract["frontend_commands"]
    keys = [(item["scope"], item["name"]) for item in entries]
    assert len(keys) == len(set(keys))
    assert ("tui", "clear") in keys
    for item in entries:
        members = _class_members(
            _assert_repository_path(item["source_file"]), "KeyHandler"
        )
        comparisons = [node for node in ast.walk(members["process_command"])
                       if isinstance(node, ast.Compare)]
        assert any(
            isinstance(node.left, ast.Name) and node.left.id == "name"
            and any(isinstance(value, ast.Constant) and value.value == item["name"]
                    for value in node.comparators)
            for node in comparisons
        ), item["name"]
        assert item["disposition"] == "preserve"


def test_python_api_inventory_matches_source(contract: dict) -> None:
    """Every retired API has a concrete method on its current owner."""
    assert [item["source_symbol"] for item in contract["python_api"]] == contract["baseline"]["api_symbols"]
    for item in contract["python_api"]:
        owner, method = item["target_symbol"].split(".")
        assert method in _class_members(REPOSITORY_ROOT / item["owner"], owner), item


def test_inventory_destinations_and_references_are_actionable(contract: dict) -> None:
    """Check the live entrypoints, implementation paths and test files."""
    assert contract["schema_version"] == 2
    for entry in contract["entrypoints"].values():
        _assert_repository_path(entry["file"])
    for item in contract["additional_commands"]:
        _assert_repository_path(item["owner"])
        assert item["contract"].strip()
        for target in item.get("target_tests", []):
            assert _assert_repository_path(target).match("test_*.py")
    for section in ["commands", "inherited_commands", "frontend_commands", "python_api"]:
        for item in contract[section]:
            identity = item.get("name", item.get("source_symbol"))
            assert item["contract"].strip(), identity
            assert item["target_tests"], identity
            if "disposition" in item:
                assert item["disposition"] in {"preserve", "remap", "remove"}, identity
            if item["owner"] is not None:
                _assert_repository_path(item["owner"])
                assert item["owner"].startswith("ucagent/"), identity
            for target in item["target_tests"]:
                assert _assert_repository_path(target).match("test_*.py"), identity
            for entrypoint in item.get("entrypoints", []):
                assert entrypoint in contract["entrypoints"], identity
            for relative in item.get("symbol_reference_files", []):
                path = _assert_repository_path(relative)
                assert re.search(
                    r"(?<!\w)" + re.escape(item["source_symbol"]) + r"(?!\w)",
                    path.read_text(encoding="utf-8"),
                ), (identity, relative)


def test_reference_audit_has_no_unassigned_consumers(contract: dict) -> None:
    """Find new PDB/command references across code, clients, docs and examples."""
    scan = contract["reference_scan"]
    patterns = {
        name: re.compile(pattern, re.I if name == "pdb_mention" else 0)
        for name, pattern in scan["patterns"].items()
    }
    suffixes = set(scan["suffixes"])
    excluded_dirs = set(scan["excluded_directory_names"])
    excluded_paths = {REPOSITORY_ROOT / name for name in scan["excluded_directories"]}
    excluded_files = set(scan["excluded_files"])
    paths = set()
    for relative in scan["roots"]:
        root = REPOSITORY_ROOT / relative
        assert root.exists(), relative
        if root.is_file():
            paths.add(root)
            continue
        for directory, dirs, files in os.walk(root):
            folder = Path(directory)
            dirs[:] = sorted(name for name in dirs if name not in excluded_dirs
                             and folder / name not in excluded_paths
                             and not (folder / name).is_symlink())
            paths.update(folder / name for name in files
                         if Path(name).suffix in suffixes or name == "Makefile")
    recorded = {item["path"]: item for item in contract["reference_files"]}
    assert len(recorded) == len(contract["reference_files"])
    unassigned = {}
    for path in sorted(paths):
        relative = path.relative_to(REPOSITORY_ROOT).as_posix()
        if path.is_symlink() or relative in excluded_files:
            continue
        content = path.read_text(encoding="utf-8")
        markers = {name for name, pattern in patterns.items() if pattern.search(content)}
        missing = markers - set(recorded.get(relative, {}).get("markers", []))
        if missing:
            unassigned[relative] = sorted(missing)
    assert not unassigned, f"Review new command references and update reference_files: {unassigned}"
    for relative, item in recorded.items():
        _assert_repository_path(relative)
        assert item["markers"] and set(item["markers"]) <= patterns.keys(), relative
        assert item["review_scope"] in {
            "inspect_command_usage", "migrate_dependency_or_documentation"
        }, relative
    for connection in contract["additional_connections"]:
        assert connection["file"] in recorded
        assert connection["contract"].strip()
        for target in connection["tests"]:
            _assert_repository_path(target)


def test_retired_commands_are_unresolvable(contract: dict, registry) -> None:
    """Removed commands must fail lookup even when omitted from help."""
    from ucagent.runtime.control.controller import ControlError

    commands = {item["name"]: item for item in contract["commands"]}
    removed = {name for name, item in commands.items() if item["disposition"] == "remove"}
    assert removed == {"export_agent", "export_stage_manager", "export_checker", "exit_unset"}
    for name in ["quit", "q", "exit", "continue", "tui"]:
        assert commands[name]["disposition"] == "remap", name
    for name in removed:
        with pytest.raises(ControlError) as caught:
            registry.resolve(name)
        assert caught.value.code == "unknown_command"


@pytest.fixture
def registry():
    """Construct the product command registry without launching an agent."""
    from types import SimpleNamespace

    from ucagent.runtime.control.commands import create_registry
    from ucagent.runtime.control.controller import Controller

    return create_registry(Controller(SimpleNamespace(workspace=str(REPOSITORY_ROOT))))


def test_explicit_registry_covers_retained_commands_and_aliases(contract: dict, registry) -> None:
    """Verify every public name, its canonical destination and its dispatch owner."""
    entries = [entry for section in ("commands", "inherited_commands", "frontend_commands")
               for entry in contract[section] if entry["disposition"] != "remove"]
    entries.extend(contract["additional_commands"])
    expected = {entry["name"]: entry["canonical_name"] for entry in entries}
    assert len(expected) == len(entries)
    actual = {name: row["name"] for row in registry.describe() for name in [row["name"], *row["aliases"]]}
    assert actual == expected
    dispatch = {entry["name"]: entry["dispatch"] for entry in entries
                if entry["canonical_name"] == entry["name"]}
    for name, canonical in expected.items():
        spec = registry.resolve(name)
        assert spec is registry.resolve(canonical)
        assert spec.owner == dispatch[canonical], name
        if spec.owner in {"control", "registry"}:
            assert callable(spec.handler), name
        else:
            assert spec.owner in {"operations", "services", "stages", "host", "session", "view"}
