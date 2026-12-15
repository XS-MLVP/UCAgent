"""Read structural evidence from the registered Python testbench without importing its code."""

import ast
from pathlib import Path

from .paths import verification_sources


_LIFECYCLE = frozenset({
    "reset", "step", "finish", "close", "start", "stop", "setup", "teardown",
    "__enter__", "__exit__", "__aenter__", "__aexit__",
})
_NON_ENVIRONMENT = frozenset({"model", "checker", "coverage", "mock"})
_INTERACTION = frozenset({
    "Execution", "Agent", "Driver", "SignalDriver", "AcceptedDriver", "Monitor", "SamplingMonitor", "Scoreboard",
    "AsyncDriver", "AsyncSingleCycleDriver", "AsyncMultiCycleDriver",
    "SyncDriver", "SyncSingleCycleDriver", "SyncMultiCycleDriver",
    "ReadyValidMonitor", "CombStable",
})


def read_python(path):
    """Parse one Python source, reporting unreadable input as a stage input error."""
    try:
        return ast.parse(Path(path).read_text(encoding="utf-8"), filename=str(path))
    except (SyntaxError, UnicodeDecodeError) as error:
        raise ValueError(f"无法解析 Python 源文件 {path}：{error}") from error


def _pytest_module(module):
    """Accept pytest itself or its submodules, never a look-alike helper module."""
    return module == "pytest" or module.startswith("pytest.")


def dotted_name(node):
    """Return a dotted expression name for plain names and attribute chains."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = dotted_name(node.value)
        return f"{base}.{node.attr}" if base else None
    return None


def bound_names(targets):
    """Return simple names bound by assignment targets, excluding attribute/subscript bases."""
    names = set()
    for target in targets:
        if isinstance(target, ast.Name):
            names.add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            names.update(bound_names(target.elts))
        elif isinstance(target, ast.Starred):
            names.update(bound_names([target.value]))
    return names


class ModuleImports:
    """Resolve source expressions against their imports without importing the project."""

    def __init__(self, tree):
        """Index import aliases and distinguish names rebound at module scope."""
        self.modules = {}
        self.symbols = {}
        self.stars = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.name if alias.asname else alias.name.split('.')[0]
                    self.modules[alias.asname or name] = name
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ''
                for alias in node.names:
                    if alias.name == '*':
                        self.stars.add(module)
                    else:
                        self.symbols[alias.asname or alias.name] = (module, alias.name, node.level)

        self.shadowed = set()
        for node in tree.body:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                self.shadowed.add(node.name)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                self.shadowed.update(bound_names(targets))

    def toffee_symbol(self, node):
        """Return the Toffee export referred to by a name or qualified attribute."""
        if (dotted_name(node) or '').partition('.')[0] in self.shadowed:
            return None
        if isinstance(node, ast.Name) and node.id in self.symbols:
            module, name, level = self.symbols[node.id]
            if level == 0 and (module == 'toffee' or module.startswith('toffee.')):
                return name
        name = dotted_name(node) or ''
        head, _, rest = name.partition('.')
        module = self.modules.get(head, '')
        if module == 'toffee' or module.startswith('toffee.'):
            return rest.rsplit('.', 1)[-1] if rest else 'toffee'
        return None

    def fixture_decorator(self, node):
        """Find an unshadowed pytest.fixture decorator, including aliases and star imports."""
        for decorator in node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            head, _, rest = (dotted_name(target) or '').partition('.')
            if head in self.shadowed:
                continue
            if isinstance(target, ast.Name):
                if head in self.symbols:
                    module, name, level = self.symbols[head]
                    if level == 0 and name == 'fixture' and _pytest_module(module):
                        return decorator
                elif head == 'fixture' and any(_pytest_module(module) for module in self.stars):
                    return decorator
            elif rest == 'fixture' and _pytest_module(self.modules.get(head, '')):
                return decorator
        return None

    def qualified_name(self, node):
        """Expand a bound module or imported symbol at the head of an attribute chain."""
        head, _, rest = (dotted_name(node) or '').partition('.')
        if head in self.modules:
            prefix = self.modules[head]
        elif head in self.symbols:
            module, symbol, _ = self.symbols[head]
            prefix = f'{module}.{symbol}' if module else symbol
        else:
            return None
        return f'{prefix}.{rest}' if rest else prefix


def _body(node):
    """Strip a docstring from a function or class body for empty-artifact checks."""
    body = list(node.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        body = body[1:]
    return body


def _abstract(node):
    """Recognize abstract methods without inheriting the decorator into nested scopes."""
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
        (isinstance(item, ast.Name) and item.id == 'abstractmethod')
        or (isinstance(item, ast.Attribute) and item.attr == 'abstractmethod')
        for item in node.decorator_list)


def _placeholder(statement):
    """Recognize pass, ellipsis, None-only return/yield and NotImplementedError statements."""
    if isinstance(statement, ast.Pass):
        return True
    if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant):
        return statement.value.value is Ellipsis
    if isinstance(statement, ast.Return):
        return statement.value is None or isinstance(statement.value, ast.Constant) and statement.value.value is None
    if isinstance(statement, ast.Expr) and isinstance(statement.value, (ast.Yield, ast.YieldFrom)):
        value = statement.value.value
        return value is None or isinstance(value, ast.Constant) and value.value is None
    if isinstance(statement, ast.Raise):
        exc = statement.exc.func if isinstance(statement.exc, ast.Call) else statement.exc
        return ((isinstance(exc, ast.Name) and exc.id == 'NotImplementedError')
                or (isinstance(exc, ast.Attribute) and exc.attr == 'NotImplementedError'))
    return False


def empty_definition(node):
    """Reject a fixture or method whose whole body is a known placeholder."""
    return _abstract(node) or all(_placeholder(statement) for statement in _body(node))


def module_exports(path):
    """Collect module-level definitions, imports and __all__ entries as exported names."""
    names = set()
    for node in read_python(path).body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name != "*":
                    names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                names.update(item.id for item in ast.walk(target) if isinstance(item, ast.Name))
                if any(isinstance(item, ast.Name) and item.id == "__all__" for item in ast.walk(target)):
                    names.update(item.value for item in ast.walk(node.value)
                                 if isinstance(item, ast.Constant) and isinstance(item.value, str))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def _bench_sources(layout):
    """Enumerate declared verification sources without native assets or test bodies."""
    for path in verification_sources(layout["root"], layout["bench"]):
        relative = path.relative_to(layout["root"])
        if relative.parts and relative.parts[0] == "dut":
            continue
        if "tests" in relative.parts or any(relative.is_relative_to(Path(test)) for test in layout["tests"]):
            continue
        yield path


def environment_paths(layout):
    """Read only env/transaction sources, excluding fixtures and other stage responsibilities."""
    declared = layout["root"] / layout["environment"]
    package = declared.parent if declared.name == "__init__.py" else None
    for path in _bench_sources(layout):
        if path == declared or (package is not None and path.is_relative_to(package)):
            yield path
            continue
        relative = path.relative_to(layout["root"])
        if relative.name == "conftest.py" or "fixture" in relative.stem.lower():
            continue
        if relative.stem in _NON_ENVIRONMENT or any(
                part in _NON_ENVIRONMENT or "mock" in part.lower() for part in relative.parts):
            continue
        yield path


def width_review_points(tree, artifact):
    """Flag conflicting static port-width tables for review, not as proof of a defect."""
    seen = {}
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target = statement.targets[0]
        elif isinstance(statement, ast.AnnAssign):
            target = statement.target
        else:
            continue
        if not isinstance(target, ast.Name) or not isinstance(statement.value, ast.Dict):
            continue
        if not {'width', 'widths', 'bits'} & set(target.id.lower().split('_')):
            continue
        for key, value in zip(statement.value.keys, statement.value.values):
            if not (isinstance(key, ast.Constant) and isinstance(key.value, str)
                    and isinstance(value, ast.Constant) and type(value.value) is int and value.value > 0):
                continue
            item = {'table': target.id, 'line': statement.lineno, 'width': value.value}
            previous = seen.setdefault(key.value, item)
            if previous['table'] != target.id and previous['width'] != value.value:
                yield {'artifact': artifact, 'field': key.value, 'declarations': [previous, item]}


def placeholder_lines(node, *, in_abstract=False):
    """Yield concrete NotImplementedError raises and unconditional-false markers by line."""
    if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        in_abstract = _abstract(node)
    if isinstance(node, ast.Raise) and not in_abstract and _placeholder(node):
        yield node.lineno, 'NotImplementedError'
    if isinstance(node, ast.Assert) and isinstance(node.test, ast.Constant) and node.test.value is False:
        yield node.lineno, 'assert False'
    for child in ast.iter_child_nodes(node):
        yield from placeholder_lines(child, in_abstract=in_abstract)


def _bundle_fields(call, *, skip_self=False):
    """Recognize a field mapping, live view, or named fields, excluding the path option."""
    args = call.args[1:] if skip_self else call.args
    if args and not isinstance(args[0], ast.Constant) and not (isinstance(args[0], ast.Dict) and not args[0].keys):
        return True
    return any(kw.arg != 'path' and not (kw.arg is None and isinstance(kw.value, ast.Dict) and not kw.value.keys)
               for kw in call.keywords)


def bundle_binding(sources):
    """Require populated Bundle construction, including initialization through a subclass."""
    binding = None
    for path in sources:
        tree = read_python(path)
        imports = ModuleImports(tree)
        subclasses = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef) or not any(imports.toffee_symbol(base) == 'Bundle' for base in node.bases):
                continue
            binding = 'empty'
            subclasses.add(node.name)
            for method in node.body:
                if not isinstance(method, ast.FunctionDef) or method.name != '__init__':
                    continue
                for call in ast.walk(method):
                    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute) or call.func.attr != '__init__':
                        continue
                    owner = call.func.value
                    if isinstance(owner, ast.Call) and dotted_name(owner.func) == 'super' and _bundle_fields(call):
                        return 'subclass'
                    if imports.toffee_symbol(owner) == 'Bundle' and _bundle_fields(call, skip_self=True):
                        return 'subclass'
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if (isinstance(node.func, ast.Attribute) and node.func.attr == 'bind'
                    and imports.toffee_symbol(node.func.value) == 'Bundle'):
                # Bundle.bind(root, schema) declares fields in the schema, not the DUT root.
                kwargs = {kw.arg: kw.value for kw in node.keywords}
                root = node.args[0] if node.args else kwargs.get('root')
                schema = node.args[1] if len(node.args) > 1 else kwargs.get('schema')
                if (root is not None and not isinstance(root, ast.Constant)
                        and isinstance(schema, (ast.Dict, ast.Name, ast.Attribute, ast.Call, ast.Subscript))
                        and (not isinstance(schema, ast.Dict) or schema.keys)):
                    return 'constructor'
                binding = 'empty'
                continue
            subclass = dotted_name(node.func) in subclasses
            if subclass or imports.toffee_symbol(node.func) == 'Bundle':
                if _bundle_fields(node):
                    return 'subclass' if subclass else 'constructor'
                binding = 'empty'
    return binding


def component_definitions(layout, names):
    """Yield (project-relative path, definition name) for implemented Mock or model components."""
    for path in _bench_sources(layout):
        relative = path.relative_to(layout['root']).as_posix()
        named_file = any(name in relative.lower() for name in names)
        for node in read_python(path).body:
            if not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not named_file and not any(name in node.name.lower() for name in names):
                continue
            if isinstance(node, ast.ClassDef):
                implemented = any(isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                                  and member.name not in {'__init__', '__new__'} and not empty_definition(member)
                                  for member in _body(node))
            else:
                implemented = not empty_definition(node)
            if implemented:
                yield relative, node.name


def has_interaction(sources):
    """Check whether the environment refers to a Toffee drive, sample or comparison component."""
    for path in sources:
        tree = read_python(path)
        imports = ModuleImports(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and imports.toffee_symbol(node.func) in _INTERACTION:
                return True
            if isinstance(node, ast.ClassDef) and any(imports.toffee_symbol(base) in _INTERACTION for base in node.bases):
                return True
    return False


def transaction_methods(root, sources):
    """List implemented public transaction methods, excluding lifecycle methods and pytest fixtures."""
    methods = set()
    for path in sources:
        relative = path.relative_to(root)
        if relative.stem in _NON_ENVIRONMENT or any(
                part in _NON_ENVIRONMENT or 'mock' in part.lower() for part in relative.parts):
            continue
        tree = read_python(path)
        imports = ModuleImports(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                candidates = node.body
            elif relative.stem in {'transactions', 'env'}:
                candidates = (node,)
            else:
                continue
            for method in candidates:
                if (isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and method.name not in _LIFECYCLE and not method.name.startswith('_')
                        and not empty_definition(method) and imports.fixture_decorator(method) is None):
                    methods.add(method.name)
    return sorted(methods)
