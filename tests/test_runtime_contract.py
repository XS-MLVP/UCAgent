"""Verify public runtime commands, dispatch, help, completion and API owners."""

from __future__ import annotations

import ast
from functools import lru_cache
import json
from pathlib import Path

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



def test_tui_clear_is_handled_in_the_view(contract):
    """The TUI must handle visible console clearing locally."""
    assert contract["commands"]["clear"]["owner"] == "view"
    methods = _class_members(_assert_repository_path("ucagent/interfaces/terminal/tui/handlers.py"), "KeyHandler")
    assert any(isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "name"
               and any(isinstance(value, ast.Constant) and value.value == "clear" for value in node.comparators)
               for node in ast.walk(methods["process_command"]))


def test_python_api_owners(contract):
    """Every documented runtime operation is implemented by its declared owner."""
    for path, methods in contract["python_api"].items():
        for symbol in methods:
            owner, method = symbol.split(".")
            assert method in _class_members(_assert_repository_path(path), owner), symbol


@pytest.fixture
def registry():
    """Construct the product command registry without launching an agent."""
    from types import SimpleNamespace

    from ucagent.runtime.control.commands import create_registry
    from ucagent.runtime.control.controller import Controller

    return create_registry(Controller(SimpleNamespace(workspace=str(REPOSITORY_ROOT))))


def test_public_command_contract(contract, registry, tmp_path):
    """Help, completion and dispatch must expose the same independent catalog."""
    from ucagent.runtime.control.commands import CommandSession

    expected = contract["commands"]
    session = CommandSession(tmp_path)
    rows = registry.execute("help", session).data
    assert len(rows) == len(expected)
    assert {row["name"]: {"owner": row["owner"], "aliases": sorted(row["aliases"])}
            for row in rows} == expected
    names = sorted(name for canonical, entry in expected.items() for name in [canonical, *entry["aliases"]])
    assert len(names) == len(set(names))
    assert registry.complete("") == names
    for row in rows:
        canonical = row["name"]
        spec = registry.resolve(canonical)
        assert row["summary"] and row["usage"].split()[0] == canonical
        assert spec.owner == expected[canonical]["owner"]
        if spec.owner in {"control", "registry"}:
            assert callable(spec.handler), canonical
        else:
            assert spec.owner in {"operations", "services", "stages", "host", "session", "view"}
        for name in [canonical, *row["aliases"]]:
            assert registry.resolve(name) is spec
            assert registry.execute("help " + name, session).data == row
