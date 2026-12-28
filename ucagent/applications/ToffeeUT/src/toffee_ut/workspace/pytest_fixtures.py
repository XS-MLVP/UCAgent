"""Discover root pytest fixtures and the values they declare without loading conftest.py."""

import ast
from dataclasses import dataclass
from pathlib import Path

from .environment_sources import ModuleImports, dotted_name, empty_definition, read_python
from .project_setup import package_root


def local_module(root, origin, module, level):
    """Resolve a project-local Python module path without leaving the registered root."""
    base = Path(origin).parent
    for _ in range(level - 1):
        base = base.parent
    if not level:
        package = '.'.join(root.resolve().relative_to(package_root(root)).parts)
        module = '' if module == package else module.removeprefix(package + '.')
    target = (base if level else root) / Path(module.replace(".", "/"))
    for candidate in (target.with_suffix(".py"), target / "__init__.py"):
        if candidate.is_file() and candidate.resolve().is_relative_to(root.resolve()):
            return candidate
    return None


@dataclass(frozen=True)
class FixtureDefinition:
    """The public fixture name, the defining function and its source file."""

    name: str
    node: ast.FunctionDef | ast.AsyncFunctionDef
    path: Path

    @property
    def empty(self):
        """Report whether the fixture contains only placeholder statements."""
        return empty_definition(self.node)

    @property
    def exposes_value(self):
        """Look for a reachable return or yield in this function's own scope."""
        for statement in _reachable_scope_nodes(self.node.body):
            if isinstance(statement, ast.Return) and statement.value is not None:
                value = statement.value
            elif isinstance(statement, ast.Expr) and isinstance(statement.value, (ast.Yield, ast.YieldFrom)):
                value = statement.value.value
            else:
                continue
            if not (isinstance(value, ast.Constant) and value.value is None):
                return True
        return False


def registered_fixtures(root):
    """Read root fixtures plus explicit pytest_plugins and imported project-local fixtures.

    Only module-level conftest definitions, explicit pytest_plugins modules and
    names actually imported into the conftest namespace are root registrations.
    Importing a helper module does not register its other fixtures, a nested
    function is not a root fixture, and a non-pytest module that happens to
    export ``fixture`` or a look-alike ``pytest_*`` module is not pytest.
    """
    conftest = root / 'conftest.py'
    if not conftest.is_file():
        return []
    tree = read_python(conftest)
    # None admits all definitions; an explicit import admits only the names it lists.
    providers = {conftest: None}
    plugins = None
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(target, ast.Name) and target.id == 'pytest_plugins' for target in targets):
                plugins = node.value
    if plugins is not None:
        if isinstance(plugins, ast.Constant) and isinstance(plugins.value, str):
            names = [plugins.value]
        elif isinstance(plugins, (ast.List, ast.Tuple)) and all(
                isinstance(item, ast.Constant) and isinstance(item.value, str) for item in plugins.elts):
            names = [item.value for item in plugins.elts]
        else:
            raise ValueError("pytest_plugins 必须是字符串字面量或字符串列表。")
        for name in names:
            candidate = local_module(root, conftest, name.lstrip('.'), 0)
            if candidate is not None:
                providers[candidate] = None

    catalog = []

    def collect(path, allowed, ancestors):
        """Follow only symbols actually re-exported into a root fixture provider."""
        if path.resolve() in ancestors:
            return
        tree = read_python(path)
        imports = ModuleImports(tree)
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module:
                candidate = local_module(root, path, node.module, node.level)
                if candidate is None:
                    continue
                selected = {}
                for alias in node.names:
                    name = alias.asname or alias.name
                    if name == '*':
                        selected = allowed
                        break
                    if allowed is None or name in allowed:
                        selected[alias.name] = name if allowed is None else allowed[name]
                if selected is None or selected:
                    collect(candidate, selected, ancestors | {path.resolve()})
                continue
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if allowed is not None and node.name not in allowed:
                continue
            decorator = imports.fixture_decorator(node)
            if decorator is None:
                continue
            public_name = node.name if allowed is None else allowed[node.name]
            if isinstance(decorator, ast.Call):
                for keyword in decorator.keywords:
                    if (keyword.arg == 'name' and isinstance(keyword.value, ast.Constant)
                            and isinstance(keyword.value.value, str) and keyword.value.value.strip()):
                        public_name = keyword.value.value
                        break
            catalog.append(FixtureDefinition(public_name, node, path))

    for path, allowed in providers.items():
        collect(path, allowed, set())
    return catalog


def constant_truth(node):
    """Return a literal condition's truth value, or None when execution must branch."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (bool, int, float, str, type(None))):
        return bool(node.value)
    return None


def _reachable_scope_nodes(statements):
    """Walk statements that can execute, stopping after a terminator and skipping constant-false blocks."""
    for statement in statements:
        yield statement
        if isinstance(statement, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
            return
        if isinstance(statement, (ast.If, ast.While)):
            truth = constant_truth(statement.test)
            if truth is not False:
                yield from _reachable_scope_nodes(statement.body)
            if truth is not True or isinstance(statement, ast.While):
                yield from _reachable_scope_nodes(statement.orelse)
            continue
        if isinstance(statement, (ast.For, ast.AsyncFor)):
            yield from _reachable_scope_nodes(statement.body)
            yield from _reachable_scope_nodes(statement.orelse)
            continue
        if isinstance(statement, (ast.With, ast.AsyncWith)):
            yield from _reachable_scope_nodes(statement.body)
            continue
        if isinstance(statement, ast.Try):
            yield from _reachable_scope_nodes(statement.body)
            for handler in statement.handlers:
                yield from _reachable_scope_nodes(handler.body)
            yield from _reachable_scope_nodes(statement.orelse)
            yield from _reachable_scope_nodes(statement.finalbody)


def select_dut_fixture(catalog):
    """Select the root DUT fixture without judging its body or its dependencies."""
    for fixture in catalog:
        if fixture.name == 'native_dut':
            return fixture
    # Older testbenches may use another public name. Inspect only the fixture's own scope.
    for fixture in catalog:
        pending = list(fixture.node.body)
        while pending:
            item = pending.pop()
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            if isinstance(item, ast.Call):
                target = dotted_name(item.func) or ""
                if "dut" in target.lower() or target.endswith(".Finish"):
                    return fixture
            pending.extend(ast.iter_child_nodes(item))
    return None
