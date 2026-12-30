"""Static call evidence from signed Python, without importing or executing test code."""
import ast
import builtins
from collections import deque
from dataclasses import dataclass
import hashlib
import math
from pathlib import Path

from toffee_ut.workspace.paths import direct_path, local_path

from .source_context import _definitions

_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
_ERRORS = (ValueError, OSError, SyntaxError, UnicodeError, RecursionError)
_UNKNOWN = object()
_MAX_CALLS = 256


def _literal(node):
    """Only portable JSON literals. In particular None is a known default."""
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        number = _literal(node.operand)
        if type(number) in (int, float):
            return -number if isinstance(node.op, ast.USub) else number
    if isinstance(node, ast.Constant):
        value = node.value
        if (value is None or type(value) is bool or type(value) is int and value.bit_length() <= 4096
                or type(value) is float and math.isfinite(value) or type(value) is str and len(value) <= 2048):
            return value
    if isinstance(node, (ast.List, ast.Tuple)) and len(node.elts) <= 64:
        values = [_literal(e) for e in node.elts]
        if all(v is not _UNKNOWN for v in values):
            return values
    if isinstance(node, ast.Dict) and len(node.keys) <= 64:
        keys, values = list(map(_literal, node.keys)), list(map(_literal, node.values))
        if all(isinstance(k, str) for k in keys) and all(v is not _UNKNOWN for v in values):
            return dict(zip(keys, values))
    return _UNKNOWN


def _dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and (prefix := _dotted(node.value)):
        return prefix + '.' + node.attr
    return ''


def _parameters(fn, identity):
    """Match one literal parametrization by its complete, unique pytest id."""
    marks = [d for d in fn.decorator_list if isinstance(d, ast.Call)
             and _dotted(d.func) in ('pytest.mark.parametrize', 'mark.parametrize')]
    if not marks:
        return {}
    if len(marks) != 1 or len(marks[0].args) != 2 or not identity.endswith(']'):
        return None
    mark, = marks
    if any(k.arg not in ('ids', 'scope') for k in mark.keywords):
        return None
    names, rows = _literal(mark.args[0]), mark.args[1]
    scalar = isinstance(names, str) and ',' not in names
    if isinstance(names, str):
        names = [name.strip() for name in names.split(',')]
    if (not isinstance(rows, (ast.List, ast.Tuple)) or not isinstance(names, list)
            or not all(isinstance(n, str) and n.isidentifier() for n in names)):
        return None
    ids = next((_literal(k.value) for k in mark.keywords if k.arg == 'ids'), [None] * len(rows.elts))
    if not isinstance(ids, list) or len(ids) != len(rows.elts):
        return None
    cases = {}
    for row, key in zip(rows.elts, ids):
        if isinstance(row, ast.Call) and _dotted(row.func) == 'pytest.param':
            values = row.args
            if any(k.arg not in ('id', 'marks') for k in row.keywords):
                return None
            key = next((_literal(k.value) for k in row.keywords if k.arg == 'id'), key)
        elif scalar:
            values = [row]
        elif isinstance(row, (ast.Tuple, ast.List)):
            values = row.elts
        else:
            return None
        if len(values) != len(names):
            return None
        if key is None:
            raw = list(map(_literal, values))
            if not all(type(v) in (str, int, bool, type(None)) for v in raw):
                return None
            key = '-'.join(map(str, raw))
        if not isinstance(key, str) or key in cases:
            return None
        cases[key] = dict(zip(names, values))
    return cases.get(identity.partition('[')[2][:-1])


def _bindings(scope):
    """Ignore nested function bodies. Do not infer a value after conditional or repeated writes."""
    symbols, stars, calls = {}, [], []

    def bind(name, value):
        symbols[name] = value if name not in symbols else None

    if isinstance(scope, _FUNCTION):
        for arg in (*scope.args.posonlyargs, *scope.args.args, *scope.args.kwonlyargs, scope.args.vararg, scope.args.kwarg):
            if arg:
                bind(arg.arg, arg)
    direct = set(scope.body)
    pending = deque(scope.body)
    while pending:
        n = pending.popleft()
        if isinstance(n, (*_FUNCTION, ast.ClassDef)):
            bind(n.name, n if n in direct else None)
        elif isinstance(n, ast.Lambda):
            continue
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                if a.name == '*':
                    stars.append(n)
                else:
                    key = a.asname or (a.name.partition('.')[0] if isinstance(n, ast.Import) else a.name)
                    bind(key, (n, a) if n in direct else None)
        elif (n in direct and isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value
              and isinstance(target := n.target if isinstance(n, ast.AnnAssign) else
                             n.targets[0] if len(n.targets) == 1 else None, ast.Name)):
            bind(target.id, n.value)
            pending.append(n.value)
        else:
            if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
                bind(n.id, None)
            elif isinstance(n, ast.Call):
                calls.append(n)
            elif isinstance(n, ast.ExceptHandler) and n.name:
                bind(n.name, None)
            elif isinstance(n, ast.MatchAs) and n.name:
                bind(n.name, None)
            pending.extend(ast.iter_child_nodes(n))
    return symbols, stars, sorted(calls, key=lambda c: (c.lineno, c.col_offset))


@dataclass
class _Module:
    file: Path
    path: str
    sha: str
    lines: list
    defs: dict
    symbols: dict
    stars: list

    def ref(self, fn):
        start, end = fn.lineno, fn.end_lineno
        stop = min(start + 79, end)
        excerpt = '\n'.join(self.lines[start - 1:stop])
        return dict(path=self.path, name=fn.name, start=start, end=end,
                    sha256=self.sha, excerpt=excerpt[:8192], truncated=stop != end or len(excerpt) > 8192)

    def quote(self, node):
        lines = self.lines[node.lineno - 1:node.end_lineno]
        lines[-1] = lines[-1].encode()[:node.end_col_offset].decode()
        lines[0] = lines[0].encode()[node.col_offset:].decode()
        return '\n'.join(lines)[:2048]

    def expr(self, node, source, symbols=None, values=None):
        if node is None:
            return dict(source='missing', expression='', known=False, value=None, path=self.path, line=None)
        result = dict(source=source, expression=self.quote(node), path=self.path, line=node.lineno)
        value = _literal(node)
        if isinstance(node, ast.Name):
            local = symbols and node.id in symbols
            symbol = (symbols if local else self.symbols).get(node.id)
            if isinstance(symbol, ast.arg) and values and node.id in values:
                ref = values[node.id]
                result['origin'] = ref
                if ref['known'] and not isinstance(ref['value'], (dict, list)):
                    value = ref['value']
            elif (isinstance(symbol, (ast.Constant, ast.UnaryOp))
                  and (not local and source != 'default' or symbol.end_lineno < node.lineno)):
                result['origin'] = self.expr(symbol, 'assignment')
                value = _literal(symbol)
        return dict(result, known=value is not _UNKNOWN, value=None if value is _UNKNOWN else value)


class _Resolver:
    def __init__(self, workspace, project, signed):
        self.root = direct_path(local_path(workspace, project))
        self.project, self.signed, self.cache = Path(project), signed, {}

    def load(self, file):
        if file in self.cache:
            return self.cache[file]
        if len(self.cache) >= 12:
            raise ValueError('Signed helper module limit reached')
        key = file.as_posix()
        if (not self.signed.get(key) or file.suffix != '.py' or ':' in key
                or any(p.startswith('.') for p in file.parts)):
            raise ValueError(f'No signed Python source for {key}')
        path = direct_path(local_path(self.root, key))
        if not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError(f'Missing or aliased signed file: {key}')
        data = path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha != self.signed[key]:
            raise ValueError(f'Signed source mismatch: {key}')
        text = data.decode('utf-8-sig')
        tree = ast.parse(text, filename=key)
        symbols, stars, _ = _bindings(tree)
        mod = _Module(file, (self.project / file).as_posix(), sha, text.splitlines(),
                      _definitions(tree), symbols, stars)
        self.cache[file] = mod
        return mod

    def imported(self, mod, name, level):
        if level > len(mod.file.parent.parts):
            raise ValueError('Relative import outside signed package')
        bases = [mod.file.parents[level - 1]] if level else [mod.file.parent, Path()]
        path = Path(*name.split('.'))
        choices = {base / file for base in bases for file in (path.with_suffix('.py'), path / '__init__.py')
                   if (base / file).as_posix() in self.signed}
        if len(choices) != 1:
            raise ValueError(f'No unique signed module for {name}')
        return self.load(choices.pop())

    def resolve(self, mod, fn, symbols, call):
        name = _dotted(call.func)
        parts = name.split('.')
        head, method = parts[0], parts[-1]
        if not head:
            return None
        if len(parts) == 2 and head in ('self', 'cls') and isinstance(symbols.get(head), ast.arg):
            owner = next((k[:-1] for k, v in mod.defs.items() if v is fn), ())
            target = mod.defs.get((*owner, method)) if owner else None
            if target:
                return mod, target, not any(_dotted(d) == 'staticmethod' for d in target.decorator_list)
        local = head in symbols
        obj = (symbols if local else mod.symbols).get(head)
        if not local and obj is not None:
            binding = obj[0] if isinstance(obj, tuple) else obj
            if any(star.lineno > binding.lineno for star in mod.stars):
                raise ValueError(f'Wildcard import may have replaced {head}')
        if local and obj is not None and not isinstance(obj, ast.arg):
            binding = obj[0] if isinstance(obj, tuple) else obj
            if binding.lineno >= call.lineno:
                return None
        if isinstance(obj, _FUNCTION) and len(parts) == 1:
            return mod, obj, False
        if isinstance(obj, tuple):
            statement, alias = obj
            if isinstance(statement, ast.ImportFrom):
                module = statement.module or ''
                if len(parts) == 1:
                    method = alias.name
                else:
                    module = '.'.join(filter(None, [module, alias.name, *parts[1:-1]]))
                imported = self.imported(mod, module, statement.level)
            elif len(parts) > 1:
                prefix = [alias.name, *parts[1:-1]] if alias.asname else parts[:-1]
                imported = self.imported(mod, '.'.join(prefix), 0)
            else:
                return None
            target = imported.symbols.get(method)
            if isinstance(target, _FUNCTION):
                return imported, target, False
        elif not local and head not in mod.symbols and len(parts) == 1 and mod.stars:
            matches = []
            for star in mod.stars:
                imported = self.imported(mod, star.module, star.level)
                names = _literal(imported.symbols['__all__']) if '__all__' in imported.symbols else None
                if names is not None and not isinstance(names, list):
                    raise ValueError('Dynamic wildcard export')
                if (method not in names if names is not None else method.startswith('_')):
                    continue
                if method in imported.symbols:
                    matches.append((imported, imported.symbols[method]))
            if len(matches) == 1 and isinstance(matches[0][1], _FUNCTION):
                return matches[0][0], matches[0][1], False
            if matches:
                raise ValueError(f'Ambiguous wildcard helper {method}')
        return None


def _arguments(src, symbols, values, call, mod, target, bound):
    args = target.args
    positional = args.posonlyargs + args.args
    names = [p.arg for p in positional + args.kwonlyargs]
    defaults = [None] * (len(positional) - len(args.defaults)) + args.defaults + args.kw_defaults
    params = dict(zip(names, defaults))
    supplied = {}
    unknown = set()

    def explicit(name, node, source):
        if name in supplied:
            raise ValueError(f'Duplicate argument {name}')
        supplied[name] = src.expr(node, source, symbols, values)

    index = 0
    if bound and positional:
        explicit(names[0], call.func.value, 'receiver')
        index += 1
    for arg in call.args:
        if isinstance(arg, ast.Starred):
            if not isinstance(arg.value, (ast.Tuple, ast.List)):
                unknown.update(names[index:len(positional)])
                break
            seq = arg.value.elts
        else:
            seq = [arg]
        for item in seq:
            if index >= len(positional):
                if not args.vararg:
                    raise ValueError('Excess positional arguments')
                break
            explicit(names[index], item, 'positional')
            index += 1
    for kw in call.keywords:
        if kw.arg is None:
            if not isinstance(kw.value, ast.Dict) or not all(
                    isinstance(k, ast.Constant) and isinstance(k.value, str) for k in kw.value.keys):
                unknown.update(names[len(args.posonlyargs):])
                continue
            pairs = [(k.value, v) for k, v in zip(kw.value.keys, kw.value.values)]
        else:
            pairs = [(kw.arg, kw.value)]
        for key, node in pairs:
            if key in names[:len(args.posonlyargs)] or key not in names and not args.kwarg:
                raise ValueError(f'Unexpected keyword {key}')
            explicit(key, node, 'keyword')
    result = {}
    for name, default in params.items():
        if name in supplied:
            result[name] = supplied.pop(name)
        elif name in unknown:
            result[name] = dict(source='dynamic_unpack', expression=src.quote(call), known=False, value=None,
                                path=src.path, line=call.lineno)
        else:
            result[name] = mod.expr(default, 'default')
    result.update(supplied)
    return result


def call_arguments(workspace, project, nodeid, signed):
    """Trace static call sites, defaults and unambiguous literal arguments, never execution."""
    result = dict(definition=None, calls=[], diagnostics=[])
    notes = result['diagnostics']

    def note(message):
        if len(notes) < 20 and message not in notes:
            notes.append(message[:300])

    try:
        resolver = _Resolver(workspace, project, signed)
        relative, sep, identity = nodeid.partition('::')
        key = tuple(identity.partition('[')[0].split('::'))
        if not sep or not all(s.isidentifier() for s in key) or Path(relative).as_posix() != relative:
            raise ValueError('Expected a canonical pytest nodeid')
        src = resolver.load(Path(relative))
        fn = src.defs.get(key)
        if fn is None:
            raise ValueError('No unique local test definition')
        result['definition'] = src.ref(fn)
        param = _parameters(fn, identity)
        if param is None:
            note('No unique literal pytest parameter row')
        init = {k: src.expr(v, 'parametrize') for k, v in (param or {}).items()}
        queue = deque([(src, fn, init, ())])
        while queue:
            src, fn, values, chain = queue.popleft()
            symbols, _, calls = _bindings(fn)
            for call in calls:
                try:
                    resolved = resolver.resolve(src, fn, symbols, call)
                    if resolved is None:
                        if isinstance(call.func, ast.Name) and call.func.id not in vars(builtins):
                            note(f'Unresolved helper {call.func.id} at {src.path}:{call.lineno}')
                        continue
                    mod, target, bound = resolved
                    site = dict(path=src.path, name=fn.name, line=call.lineno,
                                end=call.end_lineno, quote=src.quote(call), sha256=src.sha)
                    arguments = _arguments(src, symbols, values, call, mod, target, bound)
                    entry = dict(caller=site, callee=mod.ref(target), depth=len(chain) + 1, via=list(chain),
                                 arguments=arguments, unresolved=[k for k, v in arguments.items() if not v['known']])
                    result['calls'].append(entry)
                    if len(result['calls']) >= _MAX_CALLS:
                        note('Helper call limit reached')
                        return result
                    if len(chain) < 2 and target is not fn:
                        queue.append((mod, target, arguments, (*chain, len(result['calls']) - 1)))
                except _ERRORS as exc:
                    note(str(exc))
    except _ERRORS as exc:
        note(str(exc))
    return result
