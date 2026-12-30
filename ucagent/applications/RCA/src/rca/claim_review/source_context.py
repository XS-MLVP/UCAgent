"""Static navigation for the signed test and its candidate helpers.

Adapted from XS-MLVP/UCAgent, plugins/bug_review/src/bug_review/core/source_context.py
(a544de43b17f780f65d04cd352c31f8be5302aa9, Apache-2.0). RCA checks signed
source bytes and emits workspace-relative ranges instead of source excerpts.
"""
import ast
from collections import deque
import hashlib
from pathlib import Path

from toffee_ut.workspace.paths import direct_path, local_path


_MAX_HELPERS = 32
_MAX_MODULES = 8
_MAX_CALL_DEPTH = 2


def _definitions(tree):
    definitions = {}
    scopes = [((), tree.body)]
    while scopes:
        scope, body = scopes.pop()
        for node in body:
            if isinstance(node, ast.ClassDef):
                scopes.append(((*scope, node.name), node.body))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                key = (*scope, node.name)
                definitions[key] = node if key not in definitions else None
    return definitions


def _ref(project, file, name, node):
    return dict(path=(project / file).as_posix(), name=name, end=node.end_lineno,
                start=min([node.lineno, *(d.lineno for d in node.decorator_list)]))


def _calls(fn):
    """Skip decorators and bodies of nested definitions unrelated to the test."""
    pending = deque(fn.body)
    while pending:
        node = pending.popleft()
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                yield None, node.func.id
            elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                yield node.func.value.id, node.func.attr
        pending.extend(ast.iter_child_nodes(node))


def _local_helpers(definitions, starts, needed=None):
    """Follow local calls. Imported entry points retain their depth from the test."""
    queue = deque(sorted(starts.items(), key=lambda item: item[1]))
    visited = set()
    while queue:
        scope, depth = queue.popleft()
        if scope in visited or depth > _MAX_CALL_DEPTH:
            continue
        visited.add(scope)
        for obj, name in _calls(definitions[scope]):
            target = (*scope[:-1], name) if obj in ('self', 'cls') else (name,)
            helper = definitions.get(target) if obj in (None, 'self', 'cls') else None
            if helper is None:
                if needed is not None:
                    needed.setdefault((obj, name), depth + 1)
            elif target not in visited and target not in starts:
                yield name, helper
                queue.append((target, depth + 1))


def _imports(tree, file, needed):
    """Yield only module names referenced by direct calls, without importing code."""
    def candidates(name, level):
        module = Path(*name.split('.')).with_suffix('.py')
        if level:
            if level > len(file.parent.parts):
                raise ValueError('Relative helper import leaves the test package')
            return [file.parents[level - 1] / module]
        return list(dict.fromkeys([file.parent / module, module]))

    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module:
            names = {alias.asname or alias.name: alias.name for alias in node.names}
            selected = {name: (names.get(name, name), depth) for (obj, name), depth in needed.items()
                        if obj is None and (name in names or '*' in names)}
            if selected:
                yield candidates(node.module, node.level), selected
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                selected = {name: (name, depth) for (obj, name), depth in needed.items()
                            if obj == (alias.asname or alias.name)}
                if selected:
                    yield candidates(alias.name, getattr(node, 'level', 0)), selected


def source_context(workspace: Path, project: str, nodeid: str, signed: dict[str, str]) -> dict:
    """Return inclusive line ranges for navigation. Static references do not prove execution."""
    result = dict(definition=None, helper_refs=[], diagnostics=[])
    notes = result['diagnostics']

    def note(message):
        if len(notes) < 16 and message not in notes:
            notes.append(message[:300])

    def load(file):
        key = file.as_posix()
        if (file.suffix != '.py' or ':' in key or any(p.startswith('.') for p in file.parts)
                or not signed or not signed.get(key)):
            raise ValueError(f'No signed Python source for {key}')
        path = direct_path(local_path(root, key))
        if not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError(f'Missing or aliased Python source: {key}')
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != signed[key]:
            raise ValueError(f'Signed source mismatch: {key}')
        return ast.parse(data.decode('utf-8-sig'), filename=key)

    errors = (ValueError, OSError, SyntaxError, UnicodeError, RecursionError)
    try:
        root = direct_path(local_path(workspace, project))
        relative, _, identity = nodeid.partition('::')
        file = Path(relative)
        # Parameter IDs may themselves contain "::".
        key = tuple(identity.partition('[')[0].split('::'))
        if not all(part.isidentifier() for part in key) or file.as_posix() != relative:
            raise ValueError('Expected a canonical pytest nodeid')
        tree = load(file)
        definitions = _definitions(tree)
        function = definitions.get(key)
        if function is None:
            raise ValueError('No unique local definition for the selected pytest node')
        project_path = Path(project)
        result['definition'] = _ref(project_path, file, '::'.join(key), function)
        def add(path, name, helper):
            refs = result['helper_refs']
            entry = _ref(project_path, path, name, helper)
            if entry not in refs:
                refs.append(entry)
            if len(refs) >= _MAX_HELPERS:
                note('Helper navigation reached the reference limit')
                return False
            return True

        needed = {}
        for name, helper in _local_helpers(definitions, {key: 0}, needed):
            if not add(file, name, helper):
                return result
        modules, starts = {}, {}
        for candidates, selected in _imports(tree, file, needed):
            matches = [p for p in candidates if p.as_posix() in signed]
            if len(matches) != 1:
                note(f'No unique signed helper module for {candidates[0]}')
                continue
            path = matches[0]
            if path not in modules:
                if len(modules) >= _MAX_MODULES:
                    note('Helper navigation reached the import limit')
                    break
                try:
                    modules[path] = _definitions(load(path))
                except errors as exc:
                    note(str(exc))
                    modules[path] = {}
            for name, (symbol, depth) in sorted(selected.items()):
                helper = modules[path].get((symbol,))
                if helper is not None:
                    if not add(path, name, helper):
                        return result
                    targets = starts.setdefault(path, {})
                    targets[(symbol,)] = min(depth, targets.get((symbol,), depth))
        for path, targets in starts.items():
            for name, helper in _local_helpers(modules[path], targets):
                if not add(path, name, helper):
                    return result
    except errors as exc:
        note(str(exc))
    return result
