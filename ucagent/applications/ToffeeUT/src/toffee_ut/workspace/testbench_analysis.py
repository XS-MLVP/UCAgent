"""Inspect test and coverage declarations without executing project code."""

import ast
import builtins
from configparser import ConfigParser, Error as ConfigError
from copy import deepcopy
from fnmatch import fnmatchcase
from functools import lru_cache
from itertools import islice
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
_DESCRIPTION_CALLS = {"CoverPointDef", "CrossDef", "CoverPoint", "coverpoint", "Cross"}


def checkpoint_links(description):
    """Read only the leading [CK-A, CK-B=bin] declaration, never IDs mentioned in prose."""
    prefix = re.match(r'^\[([^\[\]\r\n]+)\](?=\s|$)', description)
    links = []
    if prefix:
        for item in prefix[1].split(','):
            link = re.fullmatch(r'([^\s=,]+)(?:=([^\s=,]+))?', item.strip())
            if not link:
                return []
            links.append(link.groups())
    return links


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
            # Only point/cross descriptions survive into the corresponding Toffee item.
            for node in source.nodes:
                if isinstance(node, ast.Call) and _toffee_symbol(node.func, source) in _DESCRIPTION_CALLS:
                    if any(k.arg == 'weight' and isinstance(k.value, ast.Constant) and k.value.value == 0
                           for k in node.keywords):
                        continue
                    for keyword in node.keywords:
                        if (keyword.arg == "description" and isinstance(keyword.value, ast.Constant)
                                and isinstance(keyword.value.value, str)):
                            checkpoints.update(key for key, _ in checkpoint_links(keyword.value.value))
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


_PURE_EXPR_NODES = (
    ast.Name, ast.Attribute, ast.Constant, ast.Subscript, ast.Slice,
    ast.Tuple, ast.List, ast.Set, ast.Dict, ast.UnaryOp, ast.BinOp,
    ast.Load, ast.unaryop, ast.operator, ast.Compare, ast.cmpop, ast.BoolOp, ast.boolop,
)
_ASSERT_EXC_NAMES = {"AssertionError", "ScoreboardMismatch", "Exception", "BaseException"}
_COLLECTION_METHODS = {"append", "extend", "add", "update", "setdefault"}
_MANAGED_CHECKS = {'ut_check', 'ut_contract_check'}


def _is_pure_expr(node):
    """Compare stable reads, including len(seq), without collapsing two calls to a sampler."""
    return all(isinstance(item, _PURE_EXPR_NODES) or _is_len_call(item) for item in ast.walk(node))


def _eval_pure_literal(node):
    """Safely evaluate literal-only AST expressions without executing code."""
    if isinstance(node, ast.Constant):
        return True, node.value
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        vals = []
        for elt in node.elts:
            ok, val = _eval_pure_literal(elt)
            if not ok:
                return False, None
            vals.append(val)
        if isinstance(node, ast.List):
            return True, vals
        if isinstance(node, ast.Tuple):
            return True, tuple(vals)
        try:
            return True, set(vals)
        except TypeError:
            return False, None
    if isinstance(node, ast.Dict):
        out = {}
        for k, v in zip(node.keys, node.values):
            if k is None:
                return False, None
            ok_k, kv = _eval_pure_literal(k)
            ok_v, vv = _eval_pure_literal(v)
            if not (ok_k and ok_v):
                return False, None
            try:
                out[kv] = vv
            except TypeError:
                return False, None
        return True, out
    if isinstance(node, ast.UnaryOp):
        ok, val = _eval_pure_literal(node.operand)
        if not ok:
            return False, None
        if isinstance(node.op, ast.Not):
            return True, not val
        if isinstance(node.op, ast.UAdd) and isinstance(val, (int, float)):
            return True, +val
        if isinstance(node.op, ast.USub) and isinstance(val, (int, float)):
            return True, -val
        if isinstance(node.op, ast.Invert) and type(val) is int:
            return True, ~val
        return False, None
    if isinstance(node, ast.BinOp):
        ok_l, left = _eval_pure_literal(node.left)
        ok_r, right = _eval_pure_literal(node.right)
        if not (ok_l and ok_r):
            return False, None
        try:
            if isinstance(node.op, ast.Add):
                return True, left + right
            if isinstance(node.op, ast.Sub):
                return True, left - right
            if isinstance(node.op, ast.Mult) and not (
                isinstance(left, (str, bytes, list, tuple)) and isinstance(right, int) and right > 64
                or isinstance(right, (str, bytes, list, tuple)) and isinstance(left, int) and left > 64
            ):
                return True, left * right
        except (TypeError, ValueError, OverflowError):
            return False, None
        return False, None
    if isinstance(node, ast.BoolOp):
        vals = []
        for item in node.values:
            ok, val = _eval_pure_literal(item)
            if not ok:
                return False, None
            vals.append(val)
        if isinstance(node.op, ast.And):
            res = vals[0]
            for v in vals[1:]:
                res = res and v
            return True, res
        if isinstance(node.op, ast.Or):
            res = vals[0]
            for v in vals[1:]:
                res = res or v
            return True, res
        return False, None
    if isinstance(node, ast.Compare):
        ok_l, left = _eval_pure_literal(node.left)
        if not ok_l:
            return False, None
        for op, comp in zip(node.ops, node.comparators):
            ok_r, right = _eval_pure_literal(comp)
            if not ok_r:
                return False, None
            try:
                if isinstance(op, ast.Eq):
                    hit = left == right
                elif isinstance(op, ast.NotEq):
                    hit = left != right
                elif isinstance(op, ast.Lt):
                    hit = left < right
                elif isinstance(op, ast.LtE):
                    hit = left <= right
                elif isinstance(op, ast.Gt):
                    hit = left > right
                elif isinstance(op, ast.GtE):
                    hit = left >= right
                elif isinstance(op, ast.In):
                    hit = left in right
                elif isinstance(op, ast.NotIn):
                    hit = left not in right
                elif isinstance(op, ast.Is) and (left is None or right is None or type(left) is bool or type(right) is bool):
                    hit = left is right
                elif isinstance(op, ast.IsNot) and (left is None or right is None or type(left) is bool or type(right) is bool):
                    hit = left is not right
                else:
                    return False, None
            except TypeError:
                return False, None
            if not hit:
                return True, False
            left = right
        return True, True
    return False, None


def _is_len_call(node):
    """Recognize a direct single-argument length call."""
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'len'
            and len(node.args) == 1 and not node.keywords)


def _literal_int(node):
    """Return an integer literal without treating a boolean as a length bound."""
    ok, val = _eval_pure_literal(node)
    return val if ok and type(val) is int else None


def _boolean_expression(node):
    """Distinguish a predicate's boolean value from arbitrary truthy/falsy Python operands."""
    if isinstance(node, ast.NamedExpr):
        return _boolean_expression(node.value)
    if isinstance(node, ast.BoolOp):
        return all(_boolean_expression(part) for part in node.values)
    if isinstance(node, ast.IfExp):
        return _boolean_expression(node.body) and _boolean_expression(node.orelse)
    return (isinstance(node, ast.Compare) or isinstance(node, ast.Constant) and type(node.value) is bool
            or isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not)
            or isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {'bool', 'all', 'any'})


def _comparison_truth(left, op, right):
    """Classify one link of a comparison; None means its result depends on runtime values."""
    known, value = _eval_pure_literal(ast.Compare(left=left, ops=[op], comparators=[right]))
    if known:
        return value, 'always_truthy_constant'
    if (isinstance(op, (ast.Eq, ast.Is, ast.IsNot, ast.LtE, ast.GtE)) and _is_pure_expr(left)
            and ast.dump(left) == ast.dump(right)):
        if not isinstance(op, (ast.Is, ast.IsNot)) or isinstance(left, (ast.Name, ast.Attribute, ast.Subscript)):
            return not isinstance(op, ast.IsNot), 'self_comparison_assert'
    if isinstance(op, (ast.Eq, ast.NotEq, ast.Is, ast.IsNot)):
        # A boolean comparison can also equal 0 or 1. Never coerce arbitrary truthy objects to True.
        operands = []
        for operand in (left, right):
            if _boolean_expression(operand) and (truth := _predicate_truth(operand)[0]) is not None:
                operand = ast.Constant(value=truth)
            operands.append(operand)
        known, value = _eval_pure_literal(ast.Compare(left=operands[0], ops=[op], comparators=operands[1:]))
        if known:
            return value, 'always_truthy_constant'
    if _is_len_call(right):
        left, right = right, left
        op = {ast.Lt: ast.Gt, ast.LtE: ast.GtE, ast.Gt: ast.Lt, ast.GtE: ast.LtE}.get(type(op), type(op))()
    if _is_len_call(left) and (bound := _literal_int(right)) is not None:
        if bound < 0 or (bound == 0 and isinstance(op, (ast.GtE, ast.Lt))):
            if isinstance(op, (ast.GtE, ast.Gt, ast.NotEq)):
                return True, 'trivial_len_assert'
            if isinstance(op, (ast.Lt, ast.LtE, ast.Eq)):
                return False, 'trivial_len_assert'
    return None, None


def _predicate_truth(node):
    """Infer the truth of a whole predicate, preserving unknowns and never executing user code."""
    if isinstance(node, ast.NamedExpr):
        return _predicate_truth(node.value)
    if isinstance(node, ast.Call) and _boolean_expression(node) and len(node.args) == 1 and not node.keywords:
        arg = node.args[0]
        if node.func.id == 'bool':
            return _predicate_truth(arg)
        # all(empty) and any(empty) have fixed identities. A tautological generator cannot
        # disprove all(), even when its filter or iterable is only known at runtime.
        identity = node.func.id == 'all'
        if isinstance(arg, (ast.GeneratorExp, ast.ListComp, ast.SetComp)):
            if (_predicate_truth(arg.elt)[0] is identity
                    or any(_iterable_nonempty(g.iter) is False or any(_predicate_truth(test)[0] is False for test in g.ifs)
                           for g in arg.generators)):
                return identity, 'constant_reduction'
        elif isinstance(arg, (ast.Tuple, ast.List, ast.Set)):
            truths = [_predicate_truth(item)[0] for item in arg.elts]
            if (not identity) in truths:
                return not identity, 'constant_reduction'
            if None not in truths:
                return identity, 'constant_reduction'
        if _iterable_nonempty(arg) is False:
            return identity, 'constant_reduction'
        return None, None
    if isinstance(node, ast.IfExp):
        condition, _ = _predicate_truth(node.test)
        if condition is not None:
            return _predicate_truth(node.body if condition else node.orelse)
        yes, no = _predicate_truth(node.body)[0], _predicate_truth(node.orelse)[0]
        return (yes, 'always_truthy_constant') if yes is not None and yes == no else (None, None)
    if isinstance(node, ast.Compare):
        # A chain is a conjunction: one redundant bound cannot invalidate a useful upper bound.
        left, reason = node.left, 'always_truthy_constant'
        for op, right in zip(node.ops, node.comparators):
            truth, kind = _comparison_truth(left, op, right)
            if truth is False:
                return False, kind
            if truth is None:
                reason = None
            elif reason == 'always_truthy_constant':
                reason = kind
            left = right
        return (True, reason) if reason else (None, None)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        truth, _ = _predicate_truth(node.operand)
        return (not truth, 'always_truthy_constant') if truth is not None else (None, None)
    if isinstance(node, ast.BoolOp):
        decisive = isinstance(node.op, ast.Or)
        reason = 'bool_or_tautology' if decisive else 'always_truthy_constant'
        positive, negative = set(), set()
        unknown = False
        for part in node.values:
            truth, _ = _predicate_truth(part)
            if truth is decisive:
                return decisive, reason
            if truth is None:
                unknown = True
                negated = isinstance(part, ast.UnaryOp) and isinstance(part.op, ast.Not)
                operand = part.operand if negated else part
                if _is_pure_expr(operand):
                    # Normalize complementary equality, identity and membership tests only.
                    # Ordering comparisons are not complements in the presence of NaN.
                    if isinstance(operand, ast.Compare) and len(operand.ops) == 1:
                        inverse = {ast.NotEq: ast.Eq, ast.IsNot: ast.Is, ast.NotIn: ast.In}.get(type(operand.ops[0]))
                        if inverse:
                            negated = not negated
                            operand = ast.Compare(left=operand.left, ops=[inverse()], comparators=operand.comparators)
                    (negative if negated else positive).add(ast.dump(operand))
        if positive & negative:
            return decisive, reason
        return (None, None) if unknown else (not decisive, reason)
    if isinstance(node, ast.GeneratorExp):
        return True, 'generator_assert'
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)) and any(not isinstance(x, ast.Starred) for x in node.elts):
        return True, 'tuple_assert' if isinstance(node, ast.Tuple) else 'always_truthy_constant'
    known, value = _eval_pure_literal(node)
    return (bool(value), 'always_truthy_constant') if known else (None, None)


_TAUTOLOGY_MESSAGES = {
    'constant_reduction': 'all/any 对空样本或恒定条件的结果与观察无关；请核对样本数量并逐项比较独立预期。',
    'tuple_assert': 'assert (cond, msg) 元组在 Python 中恒为 True；去掉外层括号改为 assert cond, msg。',
    'generator_assert': '生成器对象恒为 True；改为检查样本非空及逐项结果。',
    'always_truthy_constant': '恒真断言无法验证 DUT 行为；改为比较独立 expected 与实际观察值。',
    'bool_or_tautology': '整个 or 表达式恒为 True；移除恒真分支。',
    'trivial_len_assert': '长度条件恒为 True；改为检查具体期望长度或非空下界。',
    'self_comparison_assert': '断言是自比较；请与独立 expected 或事件前基准值 pre 比较，NaN 检查请用 math.isnan。',
}


def _is_set_expr(node, set_vars):
    """Recognize set comprehensions, set() calls, non-empty set literals and local aliases."""
    if isinstance(node, ast.SetComp):
        return True
    if isinstance(node, ast.Set) and bool(node.elts):
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "set":
        return True
    return isinstance(node, ast.Name) and node.id in set_vars


def _is_singleton_set_cmp(node, set_vars):
    """True for len(set_like) == 1 / <= 1 / < 2 checks lacking an external baseline."""
    if not isinstance(node, ast.Compare) or len(node.ops) != 1:
        return False
    left, op, right = node.left, node.ops[0], node.comparators[0]
    lv, rv = _literal_int(left), _literal_int(right)
    if _is_len_call(left) and _is_set_expr(left.args[0], set_vars):
        return (
            (isinstance(op, ast.Eq) and rv == 1)
            or (isinstance(op, ast.LtE) and rv == 1)
            or (isinstance(op, ast.Lt) and rv == 2)
        )
    if _is_len_call(right) and _is_set_expr(right.args[0], set_vars):
        return (
            (isinstance(op, ast.Eq) and lv == 1)
            or (isinstance(op, ast.GtE) and lv == 1)
            or (isinstance(op, ast.Gt) and lv == 2)
        )
    return False


def _nonempty_guard_dumps(expr):
    """Extract normalized AST dumps of sequences explicitly guarded as non-empty in expr."""
    guards = set()
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And):
        parts = expr.values
    else:
        parts = [expr]
    for part in parts:
        if isinstance(part, ast.Name):
            guards.add(ast.dump(part, include_attributes=False))
        elif (isinstance(part, ast.Call) and isinstance(part.func, ast.Name)
              and part.func.id == "bool" and len(part.args) == 1):
            guards.add(ast.dump(part.args[0], include_attributes=False))
        elif isinstance(part, ast.Compare) and len(part.ops) == 1:
            left, op, right = part.left, part.ops[0], part.comparators[0]
            lv, rv = _literal_int(left), _literal_int(right)
            if _is_len_call(left) and (
                (isinstance(op, ast.Gt) and rv is not None and rv >= 0)
                or (isinstance(op, ast.NotEq) and rv == 0)
                or (isinstance(op, (ast.GtE, ast.Eq)) and rv is not None and rv >= 1)
            ):
                guards.add(ast.dump(left.args[0], include_attributes=False))
            elif _is_len_call(right) and (
                (isinstance(op, ast.Lt) and lv is not None and lv >= 0)
                or (isinstance(op, ast.NotEq) and lv == 0)
                or (isinstance(op, (ast.LtE, ast.Eq)) and lv is not None and lv >= 1)
            ):
                guards.add(ast.dump(right.args[0], include_attributes=False))
        elif _is_len_call(part):
            guards.add(ast.dump(part.args[0], include_attributes=False))
    return guards


def _iterable_nonempty(node):
    """Classify literal and range iteration without materializing values; None means unknown."""
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        if not node.elts or any(not isinstance(item, ast.Starred) for item in node.elts):
            return bool(node.elts)
    if isinstance(node, ast.Dict) and not node.keys:
        return False
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
        return bool(node.value)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'range'
            and 1 <= len(node.args) <= 3 and not node.keywords):
        ints = [_literal_int(arg) for arg in node.args]
        if all(v is not None for v in ints) and (len(ints) < 3 or ints[2]):
            return bool(range(*ints))
    return None


def _catches_assertion_or_broad(handler):
    """True for bare except or handlers catching AssertionError/ScoreboardMismatch/(Base)Exception."""
    if handler.type is None:
        return True
    items = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    for item in items:
        if isinstance(item, ast.Name) and item.id in _ASSERT_EXC_NAMES:
            return True
        if isinstance(item, ast.Attribute) and item.attr in _ASSERT_EXC_NAMES:
            return True
    return False


def _body_has_check(stmts):
    """True when a statement block contains an assert, ut_check or ut_contract_check."""
    for stmt in stmts:
        for node in ast.walk(stmt):
            if isinstance(node, ast.Assert):
                return True
            if isinstance(node, ast.Call) and _reference_name(node.func) in {"ut_check", "ut_contract_check"}:
                return True
    return False


def _handler_is_silent(handler):
    """Detect an empty handler or silent exit after a failed comparison."""
    return bool(handler.body) and all(
        isinstance(st, (ast.Pass, ast.Continue, ast.Break))
        or (isinstance(st, ast.Return) and (st.value is None or isinstance(st.value, ast.Constant) and st.value.value is None))
        or (isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and st.value.value is ...)
        for st in handler.body
    )


def _handler_swallows_first_error(handler):
    """True when a loop except handler records into a scalar without raising or collecting."""
    has_raise = any(isinstance(node, ast.Raise) for st in handler.body for node in ast.walk(st))
    if has_raise:
        return False
    has_collect = any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _COLLECTION_METHODS
        for st in handler.body for node in ast.walk(st)
    )
    if has_collect:
        return False
    has_scalar_assign = any(
        isinstance(st, (ast.Assign, ast.AnnAssign))
        and any(isinstance(t, ast.Name) for t in (st.targets if isinstance(st, ast.Assign) else [st.target]))
        for node in handler.body for st in ast.walk(node)
    )
    if not has_scalar_assign:
        return False
    # Narrow to clear first-error latching patterns to avoid noisy loop handlers.
    return any(
        isinstance(node, ast.Name) and any(tok in node.id.lower() for tok in ("first_err", "first_fail", "last_err", "saved_err"))
        for st in handler.body for node in ast.walk(st)
    ) or any(
        isinstance(st, ast.If) and isinstance(st.test, ast.Compare)
        and any(isinstance(op, ast.Is) for op in st.test.ops)
        and any(isinstance(c, ast.Constant) and c.value is None for c in st.test.comparators)
        for st in handler.body
    )


def _iter_func_defs(tree):
    """Return top-level and class-level functions mapped by pytest-compatible qualified name."""
    funcs = {}
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs[stmt.name] = stmt
        elif isinstance(stmt, ast.ClassDef):
            for member in stmt.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    funcs[f"{stmt.name}::{member.name}"] = member
    return funcs


def _selftest_func_names(tree, patterns):
    """Return qualified names of collected functions marked @pytest.mark.selftest."""
    modules, _, _, aliases = _pytest_bindings(tree.body)
    selftest = set()
    for node, parents in _collected_tests(tree, patterns):
        qname = "::".join((*[parent.name for parent in parents], node.name))
        marked = False
        for scope in (tree, *parents, node):
            decorators = list(getattr(scope, "decorator_list", ()))
            if not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                value = _final_assignment(scope.body, "pytestmark")
                if value is not None:
                    decorators.extend(value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value])
            for decorator in decorators:
                target = decorator.func if isinstance(decorator, ast.Call) else decorator
                if not isinstance(target, ast.Attribute):
                    continue
                mark_alias = isinstance(target.value, ast.Name) and target.value.id in aliases[1]
                pytest_mark = (isinstance(target.value, ast.Attribute) and target.value.attr == "mark"
                               and isinstance(target.value.value, ast.Name) and target.value.value.id in modules)
                if (mark_alias or pytest_mark) and target.attr == "selftest":
                    marked = True
        if marked:
            selftest.add(qname)
    return selftest


class _InferredPredicate(ast.Constant):
    """A predicate's inferred truth is not a literal vector (e.g. a negative NaN check)."""


def _check_helpers(functions):
    """Index simple local checks whose formal arguments can be bound without executing a call."""
    helpers = {}
    for func in functions:
        if not isinstance(func, ast.FunctionDef) or func.decorator_list or func.args.vararg or func.args.kwarg:
            continue
        body = func.body[1:] if ast.get_docstring(func) is not None else func.body
        if len(body) != 1 or not isinstance(body[0], (ast.Return, ast.Assert, ast.Expr)):
            continue
        stmt = body[0]
        if isinstance(stmt, ast.Expr) and not isinstance(stmt.value, ast.Call):
            continue
        if isinstance(stmt, ast.Return) and not _boolean_expression(stmt.value):
            continue
        params = [arg.arg for arg in (*func.args.posonlyargs, *func.args.args, *func.args.kwonlyargs)]
        free = {ref.id for ref in ast.walk(stmt) if isinstance(ref, ast.Name)} - set(params)
        helpers[func.name] = (params, stmt, free)
    return helpers


class _CheckBindings(ast.NodeTransformer):
    """Follow local aliases and constant predicates only while their bindings remain definite."""

    def __init__(self, helpers, values=None, *, arguments=None):
        """Each branch gets an independent set of facts from its enclosing block."""
        self.helpers = helpers
        self.values = dict(values or {})
        self.arguments = arguments or {}

    def visit_Name(self, node):
        """Substitute only loads, preserving the line of the check rather than its assignment."""
        if not isinstance(node.ctx, ast.Load):
            return node
        if node.id in self.arguments:
            # An actual argument is in the caller's scope, even when its name matches a formal.
            return ast.copy_location(deepcopy(self.arguments[node.id]), node)
        if node.id in self.values:
            value = self.values[node.id]
            while isinstance(value, ast.Name) and value.id in self.values:
                value = self.values[value.id]
            return ast.copy_location(deepcopy(value), node)
        return node

    def bind(self, target, value, writes):
        """Record a definite value without expanding arbitrarily nested expression trees."""
        if not isinstance(target, ast.Name):
            return
        if isinstance(value, ast.Attribute) and value.attr in _MANAGED_CHECKS and _is_pure_expr(value):
            # A saved bound comparator keeps its identity even when the DUT advances.
            value = ast.Name(id=value.attr, ctx=ast.Load())
        if not isinstance(value, ast.Constant) and _boolean_expression(value):
            if (truth := _predicate_truth(value)[0]) is not None:
                value = _InferredPredicate(value=truth)
        if (isinstance(value, (ast.Name, ast.Constant, ast.GeneratorExp, ast.Tuple))
                or _iterable_nonempty(value) is False
                or (isinstance(value, (ast.Attribute, ast.Subscript)) or _is_len_call(value)) and _is_pure_expr(value)):
            # A tuple or indexed expression can double in size with each successive alias.
            refs = list(islice(ast.walk(value), 65))
            if len(refs) <= 64 and not any(isinstance(ref, ast.Name) and ref.id in writes for ref in refs):
                self.values[target.id] = value

    def specialize(self, call, *, predicate):
        """Bind one helper call, keeping distinct evaluations separate and the original check location."""
        if not isinstance(call.func, ast.Name) or call.func.id not in self.helpers:
            return None
        params, stmt, _ = self.helpers[call.func.id]
        if predicate != isinstance(stmt, ast.Return) or any(isinstance(arg, ast.Starred) for arg in call.args):
            return None
        args = dict(zip(params, call.args))
        args.update((kw.arg, kw.value) for kw in call.keywords)
        if args.keys() != set(params):
            return None
        bound = {}
        for name, arg in args.items():
            if _is_pure_expr(arg):
                bound[name] = arg
            elif _boolean_expression(arg) and (truth := _predicate_truth(arg)[0]) is not None:
                bound[name] = _InferredPredicate(value=truth)
            else:
                # An opaque argument was evaluated once, even if the helper reads it twice.
                bound[name] = ast.Name(id=f'@argument:{name}', ctx=ast.Load())
        return _CheckBindings({}, arguments=bound).visit(deepcopy(stmt))

    def visit_Call(self, node):
        """Only fold predicates with a known result; other calls can resample the DUT."""
        self.generic_visit(node)
        result = self.specialize(node, predicate=True)
        if result is not None and (truth := _predicate_truth(result.value)[0]) is not None:
            return ast.copy_location(_InferredPredicate(value=truth), node)
        return node

    def visit_Expr(self, node):
        """Inspect a directly forwarded check in its caller without executing arbitrary helpers."""
        self.generic_visit(node)
        if isinstance(node.value, ast.Call):
            stmt = self.specialize(node.value, predicate=False)
            if isinstance(stmt, ast.Assert) or (isinstance(stmt, ast.Expr)
                                               and _reference_name(stmt.value.func) in _MANAGED_CHECKS):
                # This finding depends on this invocation's arguments, not every use of the helper.
                ast.copy_location(stmt if isinstance(stmt, ast.Assert) else stmt.value, node)
                return stmt
        return node

    def visit(self, node):
        """Avoid leaking facts through loops, alternate branches and nested Python scopes."""
        if isinstance(node, ast.Lambda):
            return node
        if isinstance(node, (ast.GeneratorExp, ast.ListComp, ast.DictComp, ast.SetComp)):
            # Only the first iterable is evaluated outside the comprehension's lexical scope.
            first = node.generators[0]
            first.iter = self.visit(first.iter)
            return node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            self.values.clear()
            return _CheckBindings({}).generic_visit(node)
        if not isinstance(node, ast.stmt):
            return super().visit(node)
        nodes = list(ast.walk(node))
        # A comprehension's induction variables are local to it, not rebindings in the caller.
        scoped = {ref for n in nodes if isinstance(n, ast.comprehension) for ref in ast.walk(n.target)}
        writes = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)) and n not in scoped}
        writes.update(n.name for n in nodes if isinstance(n, ast.ExceptHandler) and n.name)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            writes.update(a.asname or a.name.split('.')[0] for a in node.names)
        # A pin, indexed field, length or empty collection can change between observations.
        # Keep only local identities and immutable constants across mutations and opaque calls.
        for n in nodes:
            if isinstance(n, ast.Call):
                callee = self.values.get(n.func.id, n.func) if isinstance(n.func, ast.Name) else n.func
                if (isinstance(callee, (ast.Name, ast.Attribute)) and _reference_name(callee) in _MANAGED_CHECKS
                        or isinstance(callee, ast.Name) and callee.id in {'len', 'bool', 'all', 'any', 'range'}):
                    continue
            elif not (isinstance(n, (ast.Await, ast.Yield, ast.YieldFrom, ast.AugAssign))
                      or isinstance(n, (ast.Attribute, ast.Subscript)) and isinstance(n.ctx, (ast.Store, ast.Del))):
                continue
            self.values = {k: v for k, v in self.values.items() if isinstance(v, (ast.Name, ast.Constant))}
            break
        # Only an assignment has a single outgoing value. Invalidate both a rebinding and
        # aliases depending on it, so a saved sample cannot turn into a later observation.
        assignment = isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None
        if assignment:
            original = node.value
            node.value = self.visit(node.value)
        if writes:
            # Retain the equivalence of two saved names when their common source is rebound.
            saved = {}
            for name, value in list(self.values.items()):
                if name in writes:
                    del self.values[name]
                elif isinstance(value, ast.Name) and value.id in writes and value.id in saved:
                    self.values[name] = ast.Name(id=saved[value.id], ctx=ast.Load())
                elif any(isinstance(ref, ast.Name) and ref.id in writes for ref in ast.walk(value)):
                    if isinstance(value, ast.Name):
                        saved[value.id] = name
                    del self.values[name]
        if assignment:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value = node.value
            if len(targets) == 1 and isinstance(targets[0], (ast.List, ast.Tuple)):
                parts = targets[0].elts
                if (isinstance(value, (ast.List, ast.Tuple)) and len(parts) == len(value.elts)
                        and all(isinstance(t, ast.Name) for t in parts)
                        and not any(isinstance(v, ast.Starred) for v in value.elts)):
                    for target, part in zip(parts, value.elts):
                        self.bind(target, part, writes)
            elif all(isinstance(t, ast.Name) for t in targets):
                # Two names for a saved sample stay aliases even after the pin changes.
                if isinstance(original, ast.Name) and not isinstance(value, (ast.Name, ast.Constant)):
                    value = original
                self.bind(targets[0], value, writes)
                # Chained targets bind one evaluation, including calls that would resample if repeated.
                for target in targets[1:]:
                    if target.id != targets[0].id:
                        self.values[target.id] = ast.Name(id=targets[0].id, ctx=ast.Load())
            return node
        if isinstance(node, ast.Match):
            # Pattern captures bind names outside Name(Store).
            self.values.clear()
        if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try, ast.TryStar, ast.Match)):
            for part in (node, *getattr(node, 'handlers', ()), *getattr(node, 'cases', ())):
                for field in ('body', 'orelse', 'finalbody'):
                    if block := getattr(part, field, None):
                        nested = _CheckBindings(self.helpers, self.values)
                        for i, stmt in enumerate(block):
                            block[i] = nested.visit(stmt)
            return node
        return super().visit(node)


def _scan_function_assertions(qname, func_node, helpers):
    """Scan one function body for universally weak or tautological assertion patterns."""
    issues = []
    set_vars = set()
    for node in ast.walk(func_node):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            if isinstance(node.value, (ast.SetComp, ast.Set)) or (
                isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
                and node.value.func.id == "set"
            ):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                set_vars.update(t.id for t in targets if isinstance(t, ast.Name))

    def add(line, kind, blocking, message, *, functional_only=False):
        """Record the original location and whether a self-test may use the pattern."""
        issues.append({
            "test": qname,
            "line": line,
            "kind": kind,
            "blocking": blocking,
            "functional_only": functional_only,
            "message": message,
        })

    def check_all_in_expr(expr, inherited_guards):
        """Warn when all() can succeed without sampling an element."""
        local_guards = inherited_guards | _nonempty_guard_dumps(expr)
        if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And):
            for part in expr.values:
                check_all_in_expr(part, local_guards)
            return
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "all" and len(expr.args) == 1:
            arg = expr.args[0]
            target_iter = arg.generators[0].iter if isinstance(arg, (ast.GeneratorExp, ast.ListComp)) and arg.generators else arg
            if (isinstance(target_iter, ast.Call) and isinstance(target_iter.func, ast.Attribute)
                    and target_iter.func.attr in {'items', 'keys', 'values'} and not target_iter.args and not target_iter.keywords):
                target_iter = target_iter.func.value
            has_filter = isinstance(arg, (ast.GeneratorExp, ast.ListComp)) and any(g.ifs for g in arg.generators)
            if not has_filter and _iterable_nonempty(target_iter):
                return
            if has_filter or ast.dump(target_iter, include_attributes=False) not in local_guards:
                add(
                    expr.lineno, "unanchored_all_check", False,
                    "all(...) 在空集合/过滤为空时恒为 True；请同时校验样本集非空（如 bool(seq) 或 len(seq) >= N）。",
                )
            return
        for child in ast.iter_child_nodes(expr):
            if isinstance(child, ast.expr):
                check_all_in_expr(child, local_guards)

    def walk_stmt(stmt, loop_depth, if_guards):
        """Inspect assertions and calls in their guarding and exception-handling context."""
        if isinstance(stmt, ast.Assert):
            test = stmt.test
            truth, kind = _predicate_truth(test)
            if truth is True:
                add(stmt.lineno, kind, True, _TAUTOLOGY_MESSAGES[kind])
            check_all_in_expr(test, if_guards)
        elif isinstance(stmt, ast.If):
            branch_guards = if_guards | _nonempty_guard_dumps(stmt.test)
            for child in stmt.body:
                walk_stmt(child, loop_depth, branch_guards)
            for child in stmt.orelse:
                walk_stmt(child, loop_depth, if_guards)
            return
        elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
            for child in stmt.body:
                walk_stmt(child, loop_depth + 1, if_guards)
            for child in stmt.orelse:
                walk_stmt(child, loop_depth, if_guards)
            return
        elif isinstance(stmt, (ast.Try, ast.TryStar)):
            has_check = _body_has_check(stmt.body)
            for handler in stmt.handlers:
                if has_check and _catches_assertion_or_broad(handler):
                    if _handler_is_silent(handler):
                        add(handler.lineno, "swallowed_assert_exception", True,
                            "except 静默吞掉了断言或比较异常；应保留失败或拆分为独立节点。")
                    elif loop_depth > 0 and _handler_swallows_first_error(handler):
                        add(handler.lineno, "first_error_swallow", False,
                            "循环内捕获断言/比较异常后只保存单个变量（类似 first_error），会遮盖后续独立缺陷；请拆分为参数化节点或收集全部失配。")
            for child in (*stmt.body, *stmt.orelse, *stmt.finalbody):
                walk_stmt(child, loop_depth, if_guards)
            for handler in stmt.handlers:
                for child in handler.body:
                    walk_stmt(child, loop_depth, if_guards)
            return
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            for child in stmt.body:
                walk_stmt(child, loop_depth, if_guards)
            return
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for child in stmt.body:
                walk_stmt(child, 0, set())
            return

        for node in ast.walk(stmt):
            if isinstance(node, ast.Compare) and _is_singleton_set_cmp(node, set_vars):
                add(node.lineno, "singleton_set_check", False,
                    "窗口内自洽检查（如 len(set(window)) == 1）未锚定外部预期/前拍基准值 pre，在单拍窗口退化为永真式且会漏判跨沿跳变；请断言非空/最小长度并显式比较 expected 或 pre。")
            elif isinstance(node, ast.Call):
                cname = _reference_name(node.func)
                if cname == "ut_check":
                    kw = {k.arg: k.value for k in node.keywords if k.arg}
                    exp, act = kw.get("expected"), kw.get("actual")
                    if exp is not None and act is not None:
                        same = ast.dump(exp, include_attributes=False) == ast.dump(act, include_attributes=False)
                        if all(not isinstance(arg, _InferredPredicate) and _eval_pure_literal(arg)[0] for arg in (exp, act)):
                            add(node.lineno, "ut_check_literal_pair", True,
                                "ut_check 的 expected 与 actual 均为常量字面量，未比较任何 DUT 观察值。",
                                functional_only=True)
                        elif same and _is_pure_expr(exp):
                            add(node.lineno, "ut_check_self_compare", True,
                                "ut_check 的 expected 与 actual 为完全相同的纯表达式（自比较）；expected 必须来自独立模型或规格。")
                        elif _comparison_truth(exp, ast.Eq(), act)[0] is True:
                            add(node.lineno, 'ut_check_constant_predicate', True,
                                'ut_check 比较的是恒等的条件；请用独立预期检查实际观察值。', functional_only=True)
                        elif same:
                            add(node.lineno, "ut_check_identical_expr", False,
                                "ut_check 的 expected 与 actual 表达式相同；请确认不是同源/自比较。")
                        else:
                            check_all_in_expr(act, if_guards)
                elif cname == "ut_contract_check":
                    kw = {k.arg: k.value for k in node.keywords if k.arg}
                    cond = kw.get("condition")
                    if cond is not None:
                        known, value = _eval_pure_literal(cond)
                        if ((known and type(value) is not bool) or isinstance(cond, (
                                ast.List, ast.Tuple, ast.Dict, ast.Set, ast.GeneratorExp, ast.ListComp, ast.SetComp,
                                ast.DictComp, ast.Lambda, ast.JoinedStr))):
                            kind = 'ut_contract_check_truthy_non_bool' if not known or value else 'ut_contract_check_non_bool'
                            add(node.lineno, kind, True, 'ut_contract_check 的 condition 必须是布尔值，不能传入容器、生成器或非布尔字面量。')
                        elif _predicate_truth(cond)[0] is True:
                            add(node.lineno, "ut_contract_check_constant_condition", True,
                                "ut_contract_check 的 condition 恒真或自比较；请与独立预期或事件前基准值比较。",
                                functional_only=True)
                        else:
                            check_all_in_expr(cond, if_guards)

    bindings = _CheckBindings(helpers)
    for stmt in deepcopy(func_node.body):
        walk_stmt(bindings.visit(stmt), 0, set())
    # Deduplicate identical (line, kind) findings produced by walking nested expressions.
    seen, unique = set(), []
    for item in issues:
        key = (item["test"], item["line"], item["kind"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def _analyze_weak_assertions(path, *, project=None, tree=None):
    """Analyze all functions in one test file plus their same-file call graph."""
    if tree is None:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"), filename=str(path))
    patterns = collection_patterns(project)
    funcs = _iter_func_defs(tree)
    selftest = _selftest_func_names(tree, patterns)
    collected = {
        "::".join((*[parent.name for parent in parents], node.name))
        for node, parents in _collected_tests(tree, patterns)
    }
    helpers = _check_helpers(tree.body)
    direct, calls = {}, {}
    for qname, node in funcs.items():
        owner = qname.split("::", 1)[0] if "::" in qname else None
        shadowed = {arg.arg for arg in ast.walk(node.args) if isinstance(arg, ast.arg)}
        shadowed.update(n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
        shadowed.update(n.asname or n.name.split('.')[0] for n in ast.walk(node) if isinstance(n, ast.alias))
        declarations = {s.name for s in node.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
        # A module helper resolves free names in its own globals, never in the caller's locals.
        # Skip inlining when those scopes collide; the helper itself is still scanned below.
        local = {key: value for key, value in helpers.items() if key not in declarations and not value[2] & shadowed}
        local.update(_check_helpers(node.body))
        direct[qname] = _scan_function_assertions(qname, node, {k: v for k, v in local.items() if k not in shadowed})
        targets = set()
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Call):
                continue
            if (isinstance(sub.func, ast.Name) and sub.func.id in funcs
                    and sub.func.id not in shadowed and sub.func.id not in declarations):
                targets.add(sub.func.id)
            elif (owner and isinstance(sub.func, ast.Attribute) and isinstance(sub.func.value, ast.Name)
                  and sub.func.value.id in {"self", "cls"} and f"{owner}::{sub.func.attr}" in funcs):
                targets.add(f"{owner}::{sub.func.attr}")
        calls[qname] = targets

    def reachable(start):
        """Include each reachable helper once, even when helper calls form a cycle."""
        seen, stack = {start}, [start]
        while stack:
            cur = stack.pop()
            for nxt in calls.get(cur, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        return seen

    func_only_reachable_from_selftest = set()
    non_selftest_reach = set()
    selftest_reach = set()
    for name in collected:
        reach = reachable(name)
        if name in selftest:
            selftest_reach |= reach
        else:
            non_selftest_reach |= reach
    func_only_reachable_from_selftest = selftest_reach - non_selftest_reach
    return direct, calls, selftest, func_only_reachable_from_selftest, reachable


def weak_assertion_issues(path, *, project=None, tree=None, include_selftest=False):
    """Return file-level weak/tautological assertion findings (blocking and warning)."""
    direct, _, selftest, selftest_only, _ = _analyze_weak_assertions(path, project=project, tree=tree)
    findings = []
    for qname, items in direct.items():
        is_selftest = qname in selftest or qname in selftest_only
        for item in items:
            if item["functional_only"] and is_selftest:
                continue
            if is_selftest and not include_selftest:
                continue
            findings.append({
                "test": item["test"],
                "line": item["line"],
                "kind": item["kind"],
                "blocking": item["blocking"],
                "selftest": is_selftest,
                "message": item["message"],
            })
    return findings


def executed_helper_checks(root, filename, lines, cache):
    """Check direct fixture callers in other project files without guessing an import graph."""
    findings = []
    for source, reached in lines.items():
        name, line = source.rsplit(':', 1)
        if name == filename or not reached:
            continue
        if name not in cache:
            path = local_path(root, name)
            cache[name] = {item['line']: item for item in weak_assertion_issues(path, project=root)
                           if item['blocking'] and item['kind'].startswith(('ut_check_', 'ut_contract_check_'))}
        if issue := cache[name].get(int(line)):
            findings.append({'source': source, 'helper': issue['test'], 'kind': issue['kind'],
                             'blocking': True, 'message': issue['message']})
    return findings


def weak_assertion_cases(workspace, project, nodeids, *, blocking_only=True, include_selftest=False):
    """Map IDs to static findings, narrowing by observed lines when given recorded cases."""
    root = local_path(workspace, project, allow_root=True)
    cache, helper_cache = {}, {}
    matched = {}
    for nodeid in nodeids:
        filename, _, identity = nodeid.partition("::")
        if filename not in cache:
            path = local_path(workspace, (Path(project) / filename).as_posix())
            if not path.is_file():
                cache[filename] = None
            else:
                cache[filename] = _analyze_weak_assertions(path, project=root)
        analyzed = cache[filename]
        if analyzed is None:
            continue
        direct, _, selftest, _, reachable = analyzed
        # Parameter IDs can themselves contain '::'; they are opaque, not additional scopes.
        qname = identity.partition('[')[0]
        is_selftest = qname in selftest
        if is_selftest and not include_selftest:
            continue
        # An older or unobserved check still needs the full source audit. Only a specific
        # negative observation from this exact node can rule out a sibling's branch.
        case = nodeids[nodeid] if isinstance(nodeids, dict) else {}
        lines = case.get('phases', {}).get('call', {}).get('check_lines', {})
        hits = executed_helper_checks(root, filename, lines, helper_cache)
        seen = set()
        # A specialized call and its definition may identify the same source check.
        # Keep the helper's own diagnostic when it already fails independently of its caller.
        for target in [*sorted(reachable(qname) - {qname}), qname]:
            for item in direct.get(target, ()):
                if blocking_only and not item["blocking"]:
                    continue
                if item["functional_only"] and is_selftest:
                    continue
                source = f"{filename}:{item['line']}"
                if lines.get(source) is False:
                    continue
                key = (item["line"], item["kind"])
                if key in seen:
                    continue
                seen.add(key)
                hits.append({
                    "source": source,
                    "helper": target if target != qname else None,
                    "kind": item["kind"],
                    "blocking": item["blocking"],
                    "message": item["message"],
                })
        if hits:
            matched[nodeid] = hits
    return matched
