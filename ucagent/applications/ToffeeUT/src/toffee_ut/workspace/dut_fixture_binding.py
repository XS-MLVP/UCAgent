"""Trace whether a registered fixture can return the selected native DUT, without running it."""

import ast
from dataclasses import dataclass, field
from pathlib import Path

from .environment_sources import ModuleImports, bound_names, dotted_name, read_python
from .pytest_fixtures import constant_truth, local_module


def _local_function(path, name, root):
    """Follow project-local imports to the exact factory definition, stopping at an import cycle."""
    visited = set()
    while path is not None and (path, name) not in visited:
        visited.add((path, name))
        tree = read_python(path)
        imports = ModuleImports(tree)
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
                if imports.fixture_decorator(node) is not None:
                    return None
                return node, path
        imported = imports.symbols.get(name)
        if imported is None:
            break
        module, name, level = imported
        path = local_module(root, path, module, level)
    return None


def _module_selected(module, level, origin, layout):
    """Resolve an import path to the selected project's dut/<DUT> package."""
    dut = layout["dut"]
    package = (layout["root"] / "dut" / dut).resolve()
    if level:
        base = Path(origin).parent
        for _ in range(level - 1):
            base = base.parent
        target = base / Path(module.replace(".", "/")) if module else base
    else:
        parts = [layout["root"].name]
        parent = layout["root"].parent
        while (parent / "__init__.py").is_file():
            parts.insert(0, parent.name)
            parent = parent.parent
        if module in {f"dut.{dut}", f"{'.'.join(parts)}.dut.{dut}"}:
            return True
        target = layout["root"] / Path(module.replace(".", "/"))
    for candidate in (target.with_suffix(".py"), target / "__init__.py"):
        if candidate.is_file() and candidate.resolve().is_relative_to(package):
            return True
    return False


def _string_value(expr, constants):
    """Resolve a literal or name-constant f-string exactly, or return None when unresolved."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    if not isinstance(expr, ast.JoinedStr):
        return None
    parts = []
    for part in expr.values:
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            parts.append(part.value)
        elif isinstance(part, ast.FormattedValue) and isinstance(part.value, ast.Name) \
                and isinstance(constants.get(part.value.id), str):
            parts.append(constants[part.value.id])
        elif isinstance(part, ast.FormattedValue) and isinstance(part.value, ast.Constant) \
                and isinstance(part.value.value, str):
            parts.append(part.value.value)
        else:
            return None
    return "".join(parts)


_DUT = frozenset({'dut'})
_CLASS = frozenset({'class'})
_OTHER = frozenset({'other'})


@dataclass
class _Bindings:
    """Possible object identities and known string values at one point in a function."""

    tags: dict[str, frozenset[str]] = field(default_factory=dict)
    strings: dict[str, str] = field(default_factory=dict)

    def bind(self, name, tags, string=None):
        """Rebinding a name replaces both its object identity and any known string value."""
        self.tags[name] = tags
        if string is None:
            self.strings.pop(name, None)
        else:
            self.strings[name] = string

    def fork(self):
        """Start an independent branch with the same immutable values."""
        return _Bindings(self.tags.copy(), self.strings.copy())

    @classmethod
    def merge(cls, first, *others):
        """Union possible identities, but keep a string only if all branches agree on it."""
        merged = first.fork()
        for branch in others:
            for name in merged.tags.keys() | branch.tags.keys():
                merged.tags[name] = merged.tags.get(name, _OTHER) | branch.tags.get(name, _OTHER)
            merged.strings = {name: value for name, value in merged.strings.items()
                              if branch.strings.get(name) == value}
        return merged


class _FixtureFlow:
    """Follow statements inside one function; imports, factories and the selected export stay fixed."""

    def __init__(self, path, layout, fn, trace_function):
        """Resolve this source's imported DUT class before following local assignments."""
        self.path = path
        self.layout = layout
        self.trace_function = trace_function
        self.export = 'DUT' + layout['export_name']
        self.exposes_dut = False
        tree = read_python(path)
        tree.body.extend(node for node in fn.body if isinstance(node, (ast.Import, ast.ImportFrom)))
        self.imports = ModuleImports(tree)
        self.selected = {name for name, (module, original, level) in self.imports.symbols.items()
                         if original == self.export and name not in self.imports.shadowed
                         and _module_selected(module, level, path, layout)}

    def _selected_module_expr(self, expr, strings):
        """Resolve the module operand of a dynamic getattr, including literal import_module calls."""
        if (isinstance(expr, ast.Call) and expr.args
                and self.imports.qualified_name(expr.func) == 'importlib.import_module'):
            module = _string_value(expr.args[0], strings)
            return module is not None and _module_selected(module, 0, None, self.layout)
        module = self.imports.qualified_name(expr)
        return bool(module and _module_selected(module, 0, None, self.layout))

    def _class_reference(self, expr, bindings):
        """Recognize the selected package class, including resolvable getattr and local aliases."""
        if isinstance(expr, ast.Name):
            return bindings.tags.get(expr.id) == _CLASS
        if isinstance(expr, ast.Attribute):
            head = (dotted_name(expr.value) or '').partition('.')[0]
            if head in bindings.tags or head in self.imports.shadowed:
                return False
            module = self.imports.qualified_name(expr.value)
            return expr.attr == self.export and bool(module and _module_selected(module, 0, None, self.layout))
        if not isinstance(expr, ast.Call) or len(expr.args) < 2:
            return False
        return (dotted_name(expr.func) == 'getattr' and 'getattr' not in self.imports.shadowed
                and 'getattr' not in bindings.tags
                and _string_value(expr.args[1], bindings.strings) == self.export
                and self._selected_module_expr(expr.args[0], bindings.strings))

    def expression_tags(self, expr, bindings):
        """Identify a value as a DUT instance, its class or another/unknown object."""
        while isinstance(expr, ast.Await):
            expr = expr.value
        if isinstance(expr, ast.Name):
            return bindings.tags.get(expr.id, _OTHER)
        if self._class_reference(expr, bindings):
            return _CLASS
        if isinstance(expr, ast.Call):
            if self._class_reference(expr.func, bindings):
                return _DUT
            factory = None
            if isinstance(expr.func, ast.Name) and expr.func.id not in bindings.tags:
                factory = _local_function(self.path, expr.func.id, self.layout['root'])
            elif isinstance(expr.func, ast.Attribute):
                module = self.imports.qualified_name(expr.func.value)
                if module:
                    path = local_module(self.layout['root'], self.path, module, 0)
                    factory = _local_function(path, expr.func.attr, self.layout['root'])
            if factory:
                fn, path = factory
                args = (*fn.args.posonlyargs, *fn.args.args)
                supplied = {param.arg: self.expression_tags(value, bindings) for param, value in zip(args, expr.args)}
                supplied.update({kw.arg: self.expression_tags(kw.value, bindings) for kw in expr.keywords if kw.arg})
                if self.trace_function(fn, path, supplied):
                    return _DUT
        return _OTHER

    def walk(self, statements, bindings):
        """Trace reachable returns and yields; return the bindings and whether the block terminated."""
        for statement in statements:
            yielding = isinstance(statement, ast.Expr) and isinstance(statement.value, (ast.Yield, ast.YieldFrom))
            if isinstance(statement, ast.Return) or yielding:
                value = statement.value.value if yielding else statement.value
                if value is not None:
                    tags = self.expression_tags(value, bindings)
                    self.exposes_dut |= 'dut' in tags and 'other' not in tags
                if not yielding:
                    return bindings, True
            elif isinstance(statement, ast.Raise):
                return bindings, True
            elif isinstance(statement, (ast.Assign, ast.AnnAssign)):
                targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                value = statement.value
                if value is None or not all(isinstance(target, ast.Name) for target in targets):
                    for name in bound_names(targets):
                        bindings.bind(name, _OTHER)
                else:
                    tags = self.expression_tags(value, bindings)
                    string = value.value if isinstance(value, ast.Constant) and isinstance(value.value, str) else None
                    for target in targets:
                        bindings.bind(target.id, tags, string)
            elif isinstance(statement, ast.If):
                truth = constant_truth(statement.test)
                if truth is None:
                    body, body_ends = self.walk(statement.body, bindings.fork())
                    other, other_ends = self.walk(statement.orelse, bindings.fork())
                    bindings = _Bindings.merge(body, other)
                    if body_ends and other_ends:
                        return bindings, True
                else:
                    bindings, ends = self.walk(statement.body if truth else statement.orelse, bindings)
                    if ends:
                        return bindings, True
            elif isinstance(statement, (ast.For, ast.AsyncFor, ast.While)):
                if isinstance(statement, ast.While) and constant_truth(statement.test) is False:
                    bindings, ends = self.walk(statement.orelse, bindings)
                    if ends:
                        return bindings, True
                else:
                    body, _ = self.walk(statement.body, bindings.fork())
                    # A loop may run zero times; a body-only name is then ambiguous.
                    bindings = _Bindings.merge(bindings, body)
                    bindings, _ = self.walk(statement.orelse, bindings)
            elif isinstance(statement, (ast.With, ast.AsyncWith)):
                for entry in statement.items:
                    tags = self.expression_tags(entry.context_expr, bindings)
                    for name in bound_names([entry.optional_vars]):
                        bindings.bind(name, _DUT if tags <= {'dut', 'class'} else _OTHER)
                bindings, ends = self.walk(statement.body, bindings)
                if ends:
                    return bindings, True
            elif isinstance(statement, ast.Try):
                body, _ = self.walk(statement.body, bindings.fork())
                tail, _ = self.walk(statement.orelse, body)
                endings = [tail]
                # An exception can be raised before or after an assignment in the try block.
                handler_start = _Bindings.merge(bindings, body)
                for handler in statement.handlers:
                    branch = handler_start.fork()
                    if isinstance(handler.name, str):
                        branch.bind(handler.name, _OTHER, branch.strings.get(handler.name))
                    handled, _ = self.walk(handler.body, branch)
                    endings.append(handled)
                bindings, ends = self.walk(statement.finalbody, _Bindings.merge(*endings))
                if ends:
                    return bindings, True
            elif isinstance(statement, (ast.Delete, ast.AugAssign)):
                targets = statement.targets if isinstance(statement, ast.Delete) else [statement.target]
                for name in bound_names(targets):
                    bindings.bind(name, _OTHER)
        return bindings, False


def fixture_returns_dut(selected, catalog, layout):
    """Check for a reachable path from this fixture to the registered export, following local factories."""
    fixtures = {fixture.name: fixture for fixture in catalog}
    visited = set()

    def trace_function(fn, path, supplied=None):
        """Trace dependencies in this proof only; recursive factories cannot establish ownership."""
        key = (path.resolve(), fn.name, fn.lineno)
        if key in visited:
            return False
        visited.add(key)
        flow = _FixtureFlow(path, layout, fn, trace_function)
        bindings = _Bindings({name: _CLASS for name in flow.selected})
        for argument in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs):
            # Pytest injects dependencies into fixtures, never ordinary Python factory calls.
            if supplied is not None:
                bindings.bind(argument.arg, supplied.get(argument.arg, _OTHER))
            else:
                dependency = fixtures.get(argument.arg)
                bound = dependency and trace_function(dependency.node, dependency.path)
                bindings.bind(argument.arg, _DUT if bound else _OTHER)
        flow.walk(fn.body, bindings)
        visited.remove(key)
        return flow.exposes_dut

    return trace_function(selected.node, selected.path)
