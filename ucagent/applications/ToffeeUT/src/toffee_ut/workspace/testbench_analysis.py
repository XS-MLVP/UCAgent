"""Inspect test and coverage declarations without executing project code."""

import ast
import builtins
from configparser import ConfigParser, Error as ConfigError
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path
import re
import shlex
from typing import NamedTuple

from .paths import file_revision, local_path, verification_sources


# Public Toffee names that construct or declare functional coverage, plus the
# execution entry that owns a bound group.
_GROUP_CONSTRUCTORS = {"CoverGroupDef"}
_POINT_CONSTRUCTORS = {"CoverPointDef"}
_GROUP_BASES = {"CoverGroup", "SignalCoverGroup"}
_POINT_BASES = {"CoverPoint", "TemporalCoverPoint", "PatternCoverPoint"}
_DESCRIPTION_CALLS = {"CoverPointDef", "CoverGroupDef", "CoverPoint", "coverpoint", "covergroup"}
_COVERAGE_CLASSES = _GROUP_BASES | _POINT_BASES | {"covergroup", "coverpoint"}
# Dots and colons inside an ID are significant; trailing prose punctuation is not.
_CHECKPOINT_TOKEN = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9_]*(?:[.:-]+[A-Za-z0-9_]+)*")


def checkpoint_tokens(description):
    """Use the same exact identifiers in source declarations and recorded coverage schemas."""
    return _CHECKPOINT_TOKEN.findall(description)


class _Source(NamedTuple):
    """One parsed verification source with the imports it can resolve."""

    nodes: list
    model: bool
    toffee: dict
    modules: set
    coverage: dict
    packages: set
    star: bool


def _reference_name(node):
    """Read the plain name or final attribute of an expression."""
    if isinstance(node, (ast.Call, ast.Subscript)):
        node = node.func if isinstance(node, ast.Call) else node.value
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _toffee_symbol(node, source):
    """Resolve a reference to the Toffee public name it imports, or None for project code."""
    if isinstance(node, (ast.Call, ast.Subscript)):
        node = node.func if isinstance(node, ast.Call) else node.value
    if isinstance(node, ast.Name):
        if node.id in source.toffee:
            return source.toffee[node.id]
        return node.id if source.star else None
    if isinstance(node, ast.Attribute):
        root = node.value
        while isinstance(root, ast.Attribute):
            root = root.value
        if isinstance(root, ast.Name) and (root.id in source.modules or root.id in source.toffee):
            return node.attr
    return None


def _coverage_symbol(node, source):
    """Resolve a reference to a project name, following aliases of imported coverage symbols."""
    if isinstance(node, (ast.Call, ast.Subscript)):
        node = node.func if isinstance(node, ast.Call) else node.value
    if isinstance(node, ast.Name):
        return source.coverage.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _coverage_imports(nodes):
    """Map one file's Toffee symbols, module imports and coverage imports."""
    toffee, modules, coverage, packages, star = {}, set(), {}, set(), False
    for node in nodes:
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            toffee_module = not node.level and (module == "toffee" or module.startswith("toffee."))
            coverage_module = "coverage" in Path(module).parts
            for item in node.names:
                if item.name == "*":
                    star = star or toffee_module
                    continue
                local = item.asname or item.name
                if toffee_module:
                    toffee[local] = item.name
                elif coverage_module:
                    coverage[local] = item.name
        elif isinstance(node, ast.Import):
            for item in node.names:
                local = item.asname or item.name.split(".")[0]
                packages.add(local)
                if item.name == "toffee" or item.name.startswith("toffee."):
                    modules.add(local)
    return toffee, modules, coverage, packages, star


def _package_rooted(node, source):
    """Say whether an expression is rooted at an imported module rather than project code."""
    while isinstance(node, (ast.Call, ast.Subscript)):
        node = node.func if isinstance(node, ast.Call) else node.value
    while isinstance(node, ast.Attribute):
        node = node.value
    return isinstance(node, ast.Name) and node.id in source.packages


def _declared_classes(records):
    """Collect project classes that derive from or are decorated as Toffee coverage."""
    groups, points = set(), set()
    declarations = [(node, source) for source in records for node in source.nodes
                    if isinstance(node, ast.ClassDef)]
    changed = True
    while changed:
        changed = False
        for node, source in declarations:
            references = {_toffee_symbol(item, source) or _coverage_symbol(item, source)
                          for item in (*node.bases, *node.decorator_list)}
            if node.name not in groups and (references & (_GROUP_BASES | groups) or "covergroup" in references):
                groups.add(node.name)
                changed = True
            if node.name not in points and (references & (_POINT_BASES | points) or "coverpoint" in references):
                points.add(node.name)
                changed = True
    return groups, points


def _declared_group_values(records):
    """Collect names bound to a CoverGroupDef construction."""
    values = set()
    for source in records:
        for node in source.nodes:
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            value = node.value
            if isinstance(value, ast.Call) and _toffee_symbol(value.func, source) in _GROUP_CONSTRUCTORS:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                values.update(name for target in targets if (name := _reference_name(target)))
    return values


def _group_source(node, source, classes, values):
    """Say whether an expression denotes a declared coverage group or its constructor."""
    if isinstance(node, ast.Call):
        if _toffee_symbol(node.func, source) in _GROUP_CONSTRUCTORS:
            return True
        return (isinstance(node.func, ast.Attribute) and node.func.attr == "instantiate"
                and _group_source(node.func.value, source, classes, values))
    name = _coverage_symbol(node, source)
    return name in classes or name in values


def _group_instance(node, source, classes, values, handles):
    """Say whether an expression denotes one instantiated coverage group."""
    if isinstance(node, ast.Call):
        if _toffee_symbol(node.func, source) == "CoverGroup" and len(node.args) >= 2:
            return True
        name = _coverage_symbol(node.func, source)
        if name in classes and any(item.arg == "instance" for item in node.keywords):
            return True
        return (isinstance(node.func, ast.Attribute) and node.func.attr == "instantiate"
                and _group_source(node.func.value, source, classes, values))
    return _coverage_symbol(node, source) in handles


def _empty_literal(node):
    """Return whether a literal container is present but has no entries."""
    if isinstance(node, ast.Constant):
        return node.value is None or node.value == "" or node.value == () or node.value == [] or node.value == {}
    return isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict)) and not (
        node.keys if isinstance(node, ast.Dict) else node.elts)


def _definition_has_content(node, symbol):
    """Reject a literal definition with no bins or no coverage points."""
    if symbol in _POINT_CONSTRUCTORS:
        value = next((keyword.value for keyword in node.keywords
                      if keyword.arg in {"bins", "points"}), None)
        if value is None and len(node.args) > 1:
            value = node.args[1]
        return value is not None and not _empty_literal(value)
    if symbol in _GROUP_CONSTRUCTORS:
        value = next((keyword.value for keyword in node.keywords
                      if keyword.arg in {"points", "coverpoints", "definitions"}), None)
        if value is None and len(node.args) > 1:
            value = node.args[1]
        return value is not None and not _empty_literal(value)
    return True


def _bind_has_content(node):
    """Require a bind call to name at least one nonempty field, pin or sample binding."""
    if not isinstance(node, ast.Call):
        return False
    if any(keyword.arg is None for keyword in node.keywords):
        return bool(node.args or node.keywords)
    values = {keyword.arg: keyword.value for keyword in node.keywords}
    known = [name for name in ("fields", "pins", "sample") if name in values]
    if known:
        return any(not _empty_literal(values[name]) for name in known)
    return bool(node.args)


def _class_has_members(node):
    """Require a declarative coverage class to declare at least one field or point."""
    return any(isinstance(item, (ast.Assign, ast.AnnAssign))
               or isinstance(item, (ast.ClassDef,)) for item in node.body)


def _bound_group(node, source, classes, values, handles):
    """Say whether an expression is a group instance with a nonempty bind() already applied."""
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "bind" and _bind_has_content(node)
            and _group_instance(node.func.value, source, classes, values, handles))


def coverage_implementation(layout, *, check_sampling=True):
    """Find declared coverage definitions, their checkpoint links and the declared sampling entry."""
    root = layout["root"]
    records = []
    for path in verification_sources(root, layout["bench"]):
        relative = path.relative_to(root)
        if "tests" in relative.parts or any(relative.is_relative_to(test) for test in layout["tests"]):
            continue
        model = path.stem == "coverage" or "coverage" in relative.parts
        if not model and not check_sampling:
            continue
        nodes = list(ast.walk(ast.parse(path.read_bytes(), filename=str(relative))))
        records.append(_Source(nodes, model, *_coverage_imports(nodes)))
    classes, point_classes = _declared_classes(records)
    values = _declared_group_values(records)
    checkpoints = set()
    groups = points = False
    confirmed = False
    unresolved_bound, unresolved_registered, unresolved_manual = set(), set(), set()
    for source in records:
        if source.model:
            # A definition is a real constructor call or a coverage class/decorator,
            # never an annotation or another bare mention of the class name.
            for node in source.nodes:
                if isinstance(node, ast.Call):
                    symbol = _toffee_symbol(node.func, source)
                    groups |= symbol in _GROUP_CONSTRUCTORS and _definition_has_content(node, symbol)
                    points |= symbol in _POINT_CONSTRUCTORS and _definition_has_content(node, symbol)
                elif isinstance(node, ast.ClassDef):
                    groups |= node.name in classes and _class_has_members(node)
                    points |= node.name in point_classes and _class_has_members(node)
            # A checkpoint belongs to a cover point or coverage class, not to any
            # incidental string in the model. Keep only the declared description
            # and declarative coverage class docstring identities.
            for node in source.nodes:
                if isinstance(node, ast.Call) and _toffee_symbol(node.func, source) in _DESCRIPTION_CALLS:
                    for keyword in node.keywords:
                        if (keyword.arg == "description" and isinstance(keyword.value, ast.Constant)
                                and isinstance(keyword.value.value, str)):
                            checkpoints.update(checkpoint_tokens(keyword.value.value))
                elif isinstance(node, ast.ClassDef):
                    symbols = {_toffee_symbol(item, source) for item in (*node.bases, *node.decorator_list)}
                    if symbols & _COVERAGE_CLASSES and (docstring := ast.get_docstring(node)):
                        checkpoints.update(checkpoint_tokens(docstring))
        if not check_sampling:
            continue
        handles = set()
        tainted = set()
        bound, registered = set(), set()
        inline_bound = False
        # Instances are recognized only through a coverage declaration, a
        # declarative class construction with an instance name, or a typed
        # parameter. A bare name is not evidence.
        assignments = sorted((node for node in source.nodes if isinstance(node, (ast.Assign, ast.AnnAssign))),
                             key=lambda item: (item.lineno, item.col_offset))
        for node in assignments:
            value = node.value
            if value is None:
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = {name for target in targets if (name := _reference_name(target))}
            if _group_instance(value, source, classes, values, handles) or \
                    _bound_group(value, source, classes, values, handles):
                handles |= names
                if (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
                        and value.func.attr == "bind"):
                    bound |= names
            elif _package_rooted(value, source) or (isinstance(value, ast.Name) and value.id in tainted):
                # Module-derived values are known not to be coverage groups;
                # sampling them later is not even an interface.
                tainted |= names
            elif isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
                # A project factory can return a real group, but its body may be in
                # another module. Treat the assigned name as a declared interface;
                # the current recorded run still has to prove actual sampling.
                unresolved_bound |= names
        parameters = set()
        for node in source.nodes:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            arguments = (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
            parameters |= {item.arg for item in arguments} - {"self", "cls"}
            for argument in arguments:
                annotation = argument.annotation
                if annotation is not None and (
                        _coverage_symbol(annotation, source) in classes
                        or _toffee_symbol(annotation, source) in _GROUP_BASES):
                    handles.add(argument.arg)
        for node in source.nodes:
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Attribute) and node.func.attr == "bind":
                receiver = node.func.value
                if _group_instance(receiver, source, classes, values, handles):
                    if _bind_has_content(node):
                        bound.add(_reference_name(receiver))
                elif {"trigger", "fields"} <= {item.arg for item in node.keywords} \
                        or {"pins", "sample"} <= {item.arg for item in node.keywords}:
                    unresolved_bound.add(_reference_name(receiver))
            if _toffee_symbol(node.func, source) != "Execution":
                continue
            coverage = next((item.value for item in node.keywords if item.arg == "coverage"), None)
            if isinstance(coverage, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
                elements = coverage.keys if isinstance(coverage, ast.Dict) else coverage.elts
            elif coverage is not None and not isinstance(coverage, ast.Constant):
                elements = [coverage]
            else:
                elements = []
            for element in elements:
                if _bound_group(element, source, classes, values, handles):
                    inline_bound = True
                    continue
                target = element.value if isinstance(element, ast.Attribute) and element.attr == "runtime" else element
                name = _reference_name(target)
                if name in handles:
                    registered.add(name)
                elif name:
                    unresolved_registered.add(name)
        sampled_calls = {id(node.func) for node in source.nodes
                         if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                         and node.func.attr == "sample"}
        for node in source.nodes:
            # Manual sampling and callback references count only on a coverage
            # group handle, a typed parameter, or a self/cls attribute. An
            # unrelated attribute named "sample" is not a sampling entry.
            if isinstance(node, ast.Call) and id(node.func) in sampled_calls:
                receiver, sample_args = node.func.value, node.args
            elif isinstance(node, ast.Attribute) and node.attr == "sample":
                if id(node) in sampled_calls or not isinstance(node.ctx, ast.Load):
                    continue
                receiver, sample_args = node.value, ()
            else:
                continue
            name = _reference_name(receiver)
            if name in handles:
                confirmed = True
            elif (isinstance(receiver, ast.Attribute) and isinstance(receiver.value, ast.Name)
                  and receiver.value.id in {"self", "cls"}):
                if name not in tainted:
                    unresolved_manual.add(name)
            elif isinstance(receiver, ast.Name) and (receiver.id in parameters or receiver.id in source.coverage):
                # A callback reference is an interface by itself; a call must
                # carry one non-scalar snapshot instead of an unrelated count.
                if not sample_args or (len(sample_args) == 1 and not isinstance(sample_args[0], ast.Constant)):
                    unresolved_manual.add(name)
        confirmed |= inline_bound or bool(bound & registered)
    unconfirmed = unresolved_manual | (unresolved_bound & unresolved_registered)
    if not check_sampling:
        state = "unchecked"
    elif confirmed:
        state = "confirmed"
    elif unconfirmed - {None}:
        state = "declared"
    else:
        state = "missing"
    return {
        "groups": groups,
        "points": points,
        # This is a declaration-shape gate: RunToffee still proves which samples executed.
        "sampling_state": state,
        "unconfirmed": sorted(unconfirmed - {None}) if state == "declared" else [],
        "checkpoints": checkpoints,
    }


def collection_patterns(project=None):
    """Read declared pytest naming options without loading plugins or collecting tests."""
    config = ConfigParser(interpolation=None)
    if project is not None and (Path(project) / "pytest.ini").is_file():
        try:
            config.read(Path(project) / "pytest.ini")
        except ConfigError as error:
            raise ValueError(f"无法解析 {Path(project) / 'pytest.ini'} 中的收集配置，请核对 [pytest] 段的写法和取值：{error}") from error
    return {name: shlex.split(config.get("pytest", name, fallback=default)) for name, default in (
        ("python_files", "test_*.py *_test.py"), ("python_classes", "Test"), ("python_functions", "test"))}


def collect_test_files(project, locations):
    """Enumerate declared files and directory candidates with the project's pytest patterns."""
    patterns = collection_patterns(project)["python_files"]
    files = set()
    for relative in locations:
        path = Path(project) / relative
        if path.is_dir():
            files.update(candidate for candidate in path.rglob("*.py")
                         if any(fnmatchcase(candidate.name, pattern) for pattern in patterns))
        elif path.suffix == ".py":
            files.add(path)
    return sorted(files)


@lru_cache(maxsize=2048)
def _python_references(path, revision):
    """Keep module names and literal references, including imports in test bodies."""
    text = path.read_text(encoding="utf-8")
    if file_revision(path) != revision:
        raise ValueError(f"读取依赖文件时，文件内容发生了变化：{path}。请等文件保存完整后重试。")
    words = frozenset(re.findall(r"\b\w+\b", text))
    dynamic = not words.isdisjoint({"__import__", "import_module", "run_module", "run_path", "exec", "eval",
                                    "iter_modules", "walk_packages", "pytest_generate_tests",
                                    "pytest_collect_file", "pytest_pycollect_makeitem", "pytest_collection_modifyitems"})
    return words, dynamic


def case_input_changes(root, workspace, previous, current, test_files):
    """Return changed test files and their dependants, or None for a shared change."""
    changed = {name for name in previous.keys() | current.keys() if previous.get(name) != current.get(name)}
    if not changed:
        return set()
    if not changed <= test_files or any(root / name != (root / name).resolve() for name in changed):
        return None
    references = {}
    for name in current:
        if not name.endswith(".py"):
            continue
        external = name.startswith("workspace:")
        path = local_path(workspace if external else root, name.removeprefix("workspace:"))
        words, dynamic = _python_references(path, file_revision(path))
        # Generated DUT wrappers are bound separately by the native build identity.
        if dynamic and not Path(name).is_relative_to("dut"):
            return None
        references[name] = words
    # An imported test module can be a helper for another test or for a shared fixture.
    # Match module names conservatively even when they occur in a string or a comment.
    while True:
        modules = {Path(name).stem for name in changed}
        affected = {name for name, words in references.items() if name not in changed and not words.isdisjoint(modules)}
        if not affected:
            return changed
        if not affected <= test_files:
            return None
        changed.update(affected)


def _final_assignment(body, name, *, owner=None):
    """Read the last direct assignment RHS, without evaluating it or binding bare annotations."""
    value = None
    for node in body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None and any(
                isinstance(target, ast.Name) and target.id == name if owner is None else
                isinstance(target, ast.Attribute) and target.attr == name
                and isinstance(target.value, ast.Name) and target.value.id == owner
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target])):
            value = node.value
    return value


def _explicitly_disabled(body, name=None):
    """Recognize a final literal False, not an overwritten collection opt-out."""
    value = _final_assignment(body, "__test__", owner=name)
    return isinstance(value, ast.Constant) and value.value is False


def _matches(name, patterns):
    """Follow pytest's prefix-or-glob naming rule for ordinary classes and functions."""
    return any(name.startswith(pattern) or fnmatchcase(name, pattern) for pattern in patterns)


def _collected_tests(tree, patterns):
    """Yield named function/method declarations and their enclosing collected classes."""
    if _explicitly_disabled(tree.body):
        return
    pending = [(tree.body, ())]
    while pending:
        statements, parents = pending.pop()
        for node in statements:
            if isinstance(node, ast.ClassDef):
                if (_matches(node.name, patterns["python_classes"]) and not _explicitly_disabled(node.body)
                        and not any(isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                                    and member.name in {"__init__", "__new__"} for member in node.body)):
                    pending.append((node.body, (*parents, node)))
                continue
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _matches(node.name, patterns["python_functions"]):
                yield node, parents


def _pytest_bindings(body):
    """Identify direct pytest names without trusting a local rebinding of them."""
    modules, failures, rebound = set(), set(), set()
    params, marks = set(), set()
    for node in body:
        if isinstance(node, ast.Import):
            modules.update(alias.asname or alias.name for alias in node.names if alias.name == "pytest")
            rebound.update(alias.asname or alias.name.split(".")[0] for alias in node.names if alias.name != "pytest")
        elif isinstance(node, ast.ImportFrom):
            if node.module == "pytest":
                for alias in node.names:
                    local = alias.asname or alias.name
                    if alias.name == "fail":
                        failures.add(local)
                    elif alias.name == "param":
                        params.add(local)
                    elif alias.name == "mark":
                        marks.add(local)
            rebound.update(alias.asname or alias.name for alias in node.names if node.module != "pytest")
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            rebound.update(item.id for target in targets for item in ast.walk(target) if isinstance(item, ast.Name))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            rebound.add(node.name)
    modules -= rebound
    failures -= rebound
    params -= rebound
    marks -= rebound
    return modules, failures, rebound, (params, marks)


def _param_scenarios(call, modules, aliases):
    """Read literal scenario IDs from pytest.param(marks=...) inside one parametrize call."""
    if not isinstance(call, ast.Call):
        return set()
    params, marks = aliases
    found = set()
    for node in ast.walk(call):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name) and node.func.id in params:
            is_param = True
        else:
            is_param = (isinstance(node.func, ast.Attribute) and node.func.attr == "param"
                        and isinstance(node.func.value, ast.Name) and node.func.value.id in modules)
        if not is_param:
            continue
        mark_value = next((keyword.value for keyword in node.keywords if keyword.arg == "marks"), None)
        if mark_value is None:
            continue
        items = mark_value.elts if isinstance(mark_value, (ast.List, ast.Tuple, ast.Set)) else [mark_value]
        selftest, values = False, set()
        for item in items:
            target = item.func if isinstance(item, ast.Call) else item
            mark_name = None
            if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                    and target.value.id in marks):
                mark_name = target.attr
            elif (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Attribute)
                    and target.value.attr == "mark" and isinstance(target.value.value, ast.Name)
                    and target.value.value.id in modules):
                mark_name = target.attr
            if mark_name is None:
                continue
            if mark_name == "selftest":
                selftest = True
            if mark_name != "scenario":
                continue
            if (not isinstance(item, ast.Call) or item.keywords or not item.args
                    or any(not isinstance(arg, ast.Constant) or not isinstance(arg.value, str) or not arg.value
                           for arg in item.args)):
                continue
            values.update(arg.value for arg in item.args)
        if not selftest:
            found.update(values)
    return found



def collected_scenarios(path, *, project=None):
    """Read scenario IDs declared literally on collected non-selftest entries and their classes."""
    tree = ast.parse(Path(path).read_text(), filename=str(path))
    modules, _, _, aliases = _pytest_bindings(tree.body)
    result = set()
    for node, parents in _collected_tests(tree, collection_patterns(project)):
        flags = [_final_assignment(scope.body, "__test__") for scope in (tree, *parents)]
        flags.append(_final_assignment(parents[-1].body if parents else tree.body,
                                       "__test__", owner=node.name))
        # Unknown flags do not prove functional membership, but must not disable
        # the separate failure-only detector's conservative body inspection.
        if any(value is not None and not (isinstance(value, ast.Constant) and value.value is True)
               for value in flags):
            continue
        names, excluded = set(), False
        for scope in (tree, *parents, node):
            decorators = list(getattr(scope, "decorator_list", ()))
            marks = []
            # Literal pytestmark declarations inherit just like class decorators;
            # only the final binding survives, and an empty list clears its marks.
            if not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                value = _final_assignment(scope.body, "pytestmark")
                if value is not None:
                    marks = value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]
                    decorators.extend(marks)
            for decorator in decorators:
                target = decorator.func if isinstance(decorator, ast.Call) else decorator
                if not isinstance(target, ast.Attribute):
                    excluded = excluded or decorator in marks
                    continue
                mark_alias = isinstance(target.value, ast.Name) and target.value.id in aliases[1]
                pytest_mark = (isinstance(target.value, ast.Attribute) and target.value.attr == "mark"
                               and isinstance(target.value.value, ast.Name) and target.value.value.id in modules)
                if target.attr == "fixture" and isinstance(target.value, ast.Name) \
                        and target.value.id in modules:
                    excluded = True
                if not (mark_alias or pytest_mark):
                    excluded = excluded or decorator in marks
                    continue
                if target.attr == "selftest":
                    excluded = True
                if target.attr == "scenario":
                    if (isinstance(decorator, ast.Call) and not decorator.keywords and decorator.args
                            and all(isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value
                                    for arg in decorator.args)):
                        names.update(arg.value for arg in decorator.args)
                    elif decorator in marks:
                        excluded = True
                elif target.attr == "parametrize":
                    # pytest.param(marks=...) is a static declaration on this collected entry.
                    names.update(_param_scenarios(decorator, modules, aliases))
        if not excluded:
            result.update(names)
    return result


def non_verifying_tests(path, *, project=None, tree=None, allow_failure_only=False):
    """Locate empty/literal bodies; the template stage may keep explicit failure placeholders."""
    if tree is None:
        tree = ast.parse(Path(path).read_text(), filename=str(path))
    empty, explicit = _placeholder_lines(tree, collection_patterns(project))
    return empty if allow_failure_only else empty | explicit


def non_verifying_cases(workspace, project, nodeids):
    """Match recorded pytest identities to known empty bodies, parsing each source once."""
    root = local_path(workspace, project, allow_root=True)
    files, rejected = {}, []
    for nodeid in nodeids:
        filename, _, identity = nodeid.partition("::")
        if filename not in files:
            path = local_path(workspace, (Path(project) / filename).as_posix())
            files[filename] = non_verifying_tests(path, project=root)
        if identity.split("[", 1)[0] in files[filename]:
            rejected.append(nodeid)
    return rejected


def failure_only_tests(path, *, project=None):
    """Locate immediate failures, leaving final diagnostic callbacks to semantic review."""
    tree = ast.parse(Path(path).read_text(), filename=str(path))
    return _placeholder_lines(tree, collection_patterns(project))[1]


def _has_callback(expressions, formatters):
    """Recognize possible test work inside messages and returns, excluding pure formatting."""
    for expression in expressions:
        for item in ast.walk(expression):
            if isinstance(item, (ast.Await, ast.Yield, ast.YieldFrom)):
                return True
            if not isinstance(item, ast.Call):
                continue
            # Visit nested arguments too: str(env.check()) can perform a comparison.
            if isinstance(item.func, ast.Name) and item.func.id in formatters:
                continue
            if (isinstance(item.func, ast.Attribute) and item.func.attr in {'format', 'format_map'}
                    and isinstance(item.func.value, ast.Constant) and isinstance(item.func.value.value, str)):
                continue
            return True
    return False


def _placeholder_lines(tree, patterns):
    """Separate inert test bodies from explicit failures before any observable test work."""
    modules, failures, rebound, _ = _pytest_bindings(tree.body)
    literal_nodes = (ast.Constant, ast.List, ast.Tuple, ast.Set, ast.Dict, ast.Load,
                     ast.Compare, ast.cmpop, ast.BoolOp, ast.boolop, ast.UnaryOp, ast.unaryop,
                     ast.BinOp, ast.operator)
    empty, explicit = {}, {}
    for node, parents in _collected_tests(tree, patterns):
        name = "::".join((*[parent.name for parent in parents], node.name))
        arguments = {arg.arg for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)}
        arguments.update(arg.arg for arg in (node.args.vararg, node.args.kwarg) if arg is not None)
        formatters = {'str', 'repr', 'ascii', 'format'} - arguments - rebound
        for statement in node.body:
            if isinstance(statement, ast.Pass):
                continue
            call = statement.value if isinstance(statement, (ast.Expr, ast.Return)) else None
            direct_fail = (isinstance(call, ast.Call) and (
                isinstance(call.func, ast.Attribute) and call.func.attr == "fail"
                and isinstance(call.func.value, ast.Name) and call.func.value.id in modules - arguments
                or isinstance(call.func, ast.Name) and call.func.id in failures - arguments))
            if direct_fail:
                expressions = [*call.args, *(keyword.value for keyword in call.keywords)]
            elif (isinstance(statement, ast.Assert) and isinstance(statement.test, ast.Constant)
                  and statement.test.value is False):
                expressions = [statement.msg] if statement.msg is not None else []
            elif isinstance(statement, ast.Raise):
                exc = statement.exc
                if exc is not None:
                    target = exc.func if isinstance(exc, ast.Call) else exc
                    if not isinstance(target, ast.Name) or target.id in arguments | rebound:
                        break
                    exception = vars(builtins).get(target.id)
                    if not isinstance(exception, type) or not issubclass(exception, Exception):
                        break
                expressions = [*exc.args, *(kw.value for kw in exc.keywords)] if isinstance(exc, ast.Call) else []
                if statement.cause is not None:
                    expressions.append(statement.cause)
            elif (isinstance(call, (ast.Call, ast.JoinedStr)) and not _has_callback([call], formatters)
                  or isinstance(statement, (ast.Assert, ast.Expr, ast.Return)) and all(
                      isinstance(item, literal_nodes) for expr in ast.iter_child_nodes(statement) for item in ast.walk(expr))):
                if isinstance(statement, ast.Return):
                    empty[name] = node.lineno
                    break
                continue
            else:
                break
            # A final diagnostic callback might exercise the DUT. If the test still
            # has statements after this failure, its remaining work is unreachable.
            if statement is not node.body[-1] or not _has_callback(expressions, formatters):
                explicit[name] = statement.lineno
            break
        else:
            empty[name] = node.lineno
    return empty, explicit
