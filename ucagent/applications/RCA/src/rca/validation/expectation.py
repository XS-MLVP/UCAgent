"""Recognize a single pure expectation edit without executing test code."""
import ast


def _names(tree):
    """Collect identifiers used by an expression without evaluating it."""
    return {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}


def _pure(expr, inputs):
    """Restrict arithmetic to existing oracle operands and simple integer operations."""
    for node in ast.walk(expr):
        if isinstance(node, ast.Name) and node.id in inputs:
            continue
        if isinstance(node, ast.Constant) and type(node.value) in (int, bool):
            continue
        if isinstance(node, ast.Call) and not node.args and not node.keywords and isinstance(node.func, ast.Attribute):
            continue
        if isinstance(node, ast.Attribute) and node.attr == 'bit_count' and isinstance(node.value, ast.Name):
            continue
        if not isinstance(node, (ast.Load, ast.BinOp, ast.UnaryOp, ast.Compare, ast.IfExp, ast.BoolOp,
                                 ast.Add, ast.Sub, ast.Mult, ast.Mod, ast.FloorDiv, ast.BitXor, ast.BitAnd,
                                 ast.BitOr, ast.LShift, ast.RShift, ast.Invert, ast.USub, ast.UAdd, ast.Not,
                                 ast.And, ast.Or, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
            return False
    return True


def _single_use(tree, name):
    """Require exactly one read of a local expectation or reference function."""
    return sum(isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id == name for n in ast.walk(tree)) == 1


def _expectations(tree, line):
    """Yield the expectation operand, its local producer or a private reference function."""
    for block in ast.walk(tree):
        if not isinstance(block, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for stmt in block.body:
            if not isinstance(stmt, ast.Assert) or (line is not None and line != stmt.lineno):
                continue
            expr = stmt.test
            if not isinstance(expr, ast.Compare) or len(expr.ops) != 1 or not isinstance(expr.ops[0], ast.Eq):
                continue
            value = expr.comparators[0]
            observed = _names(expr.left)
            yield expr, value, observed
            if isinstance(value, ast.Name) and _single_use(block, value.id):
                definitions = [n for n in block.body if isinstance(n, ast.Assign) and n.lineno < stmt.lineno
                               and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                               and n.targets[0].id == value.id]
                if len(definitions) != 1:
                    continue
                producer = definitions[0]
                value = producer.value
                yield producer, value, observed
            if not isinstance(value, ast.Call) or not isinstance(value.func, ast.Name):
                continue
            name = value.func.id
            functions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
            if len(functions) != 1 or not _single_use(tree, name) or observed & _names(value):
                continue
            fn = functions[0]
            if (fn.decorator_list or len(fn.body) != 1 or not isinstance(fn.body[0], ast.Return)
                    or value.keywords or len(value.args) != len(fn.args.args)):
                continue
            result = fn.body[0]
            if result.value and _names(result.value) <= {arg.arg for arg in fn.args.args}:
                yield result, result.value, set()


def isolated_expectation(left, right, *, line=None):
    """Prove AST equivalence outside one pure, single-use expected value."""
    try:
        original, candidate = [ast.parse(path.read_text()) for path in (left, right)]
    except (SyntaxError, UnicodeDecodeError):
        return False
    for owner, old, observed in _expectations(original, line):
        allowed = _names(old) - observed
        if not _pure(old, allowed):
            continue
        for changed, new, _ in _expectations(candidate, line):
            if type(changed) is not type(owner) or ast.dump(old) == ast.dump(new) or not _pure(new, allowed):
                continue
            if isinstance(changed, ast.Compare):
                changed.comparators[0] = old
            else:
                changed.value = old
            same = ast.dump(original) == ast.dump(candidate)
            if isinstance(changed, ast.Compare):
                changed.comparators[0] = new
            else:
                changed.value = new
            if same:
                return True
    return False
