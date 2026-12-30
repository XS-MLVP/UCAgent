"""Extract exact claim spans and surface independently checkable contradictions."""
import ast
from pathlib import Path
import re


def split_claims(lines):
    """Split prose at sentence boundaries, preserving decimals, node IDs and fenced examples."""
    sections = []
    fence = None
    for number, line in enumerate(lines, 1):
        stripped = line.lstrip()
        if stripped.startswith(('\x60' * 3, '~~~')):
            if not fence or stripped.startswith(fence):
                fence = None if fence else stripped[:3]
            continue
        if fence or not stripped or line.startswith('    '):
            continue
        start = 0
        for boundary in re.finditer(r'[。！？；;!?]+|\.(?=\s|$)|$', line):
            part = line[start:boundary.end()]
            if part.strip():
                column = start + len(part) - len(part.lstrip()) + 1
                sections.append(dict(line=number, end=number, column=column, title=part.strip()))
            start = boundary.end()
    return sections


def span_key(ref, facts):
    """Require a unique exact span when sentence-level coverage is selected."""
    key = f'{ref.path}#{ref.line}'
    if not facts['plan'].get('semantic_review'):
        return key
    matches = [item for item in facts['files'][ref.path]['sections']
               if item['line'] == ref.line and item['title'] == ref.quote]
    if not matches or len(matches) > 1:
        raise ValueError('Cite a unique complete sentence or separate identical duplicates explicitly')
    return f"{key}:{matches[0]['column']}"


def test_context(workspace, project, files, case):
    """Bind the actual failing assert and its expectation definition to the signed test."""
    test = case['nodeid'].partition('::')[0]
    source = (Path(project) / test).as_posix()
    where = case['location']
    navigation = case.get('source_context')
    if navigation is not None and where:
        test = where[0]
        source = (Path(project) / test).as_posix()
        sites = [navigation['definition'], *navigation['helper_refs']]
        if not any(s and s['path'] == source and s['start'] <= int(where[1]) <= s['end'] for s in sites):
            return {'gap': 'First failure outside the selected test and its signed helpers'}
    if source not in files or not where or where[0] != test:
        return {'gap': 'Missing signed test source or assertion location'}
    try:
        tree = ast.parse((workspace / source).read_text())
    except SyntaxError:
        return {'gap': 'Cannot parse the test source'}
    line = int(where[1])
    found = [item for item in ast.walk(tree) if isinstance(item, ast.Assert) and item.lineno == line]
    if navigation is not None and not found:
        raises = [n for n in ast.walk(tree) if isinstance(n, ast.Raise) and n.lineno == line
                  and isinstance(n.exc, ast.Call) and isinstance(n.exc.func, ast.Name)
                  and n.exc.func.id == 'TimeoutError']
        if len(raises) == 1:
            return dict(lines=[line], timeout=True, expression=ast.unparse(raises[0]))
    if len(found) != 1:
        return {'gap': 'First failure does not identify a unique assertion'}
    expr = found[0].test
    if navigation is not None and any(
            isinstance(part, ast.Compare) and len(part.ops) == 1
            and isinstance(part.ops[0], (ast.Eq, ast.NotEq))
            and ast.dump(part.left) == ast.dump(part.comparators[0])
            for part in ast.walk(expr)):
        return {'gap': 'Self-comparison cannot establish test correctness'}
    if not isinstance(expr, ast.Compare) or len(expr.ops) != 1 or not isinstance(expr.ops[0], ast.Eq):
        if navigation is not None:
            return dict(lines=[line], expression=ast.unparse(expr), requires_manual_derivation=True)
        return {'gap': 'Review the non-equality assertion independently'}
    left, right = expr.left, expr.comparators[0]
    if ast.dump(left) == ast.dump(right):
        return {'gap': 'Self-comparison cannot establish test correctness'}
    lines = [line]
    if isinstance(right, ast.Name):
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.lineno < line <= fn.end_lineno:
                assignments = [n for n in fn.body if isinstance(n, ast.Assign) and n.lineno < line
                               and any(isinstance(t, ast.Name) and t.id == right.id for t in n.targets)]
                if len(assignments) == 1:
                    right = assignments[0].value
                    lines.append(assignments[0].lineno)
    if ast.dump(left) == ast.dump(right):
        return {'gap': 'Expectation aliases the observation'}
    if navigation is not None and isinstance(right, ast.Constant) and type(right.value) is int:
        return dict(lines=lines, observed=ast.unparse(left), expectation=ast.unparse(right),
                    literal_expected=right.value)
    return dict(lines=lines, observed=ast.unparse(left), expectation=ast.unparse(right))


def inspect_claims(workspace, facts, plan):
    """Find explicit conflicts in version, stimulus, expected values and test evidence."""
    cases = facts['cases']
    contexts = {key: test_context(workspace, facts['project'], facts['files'], case) for key, case in cases.items()}
    checks = {}
    for key, binding in plan.bindings.items():
        if binding.spec_path not in plan.specifications or not set(binding.cases) <= cases.keys():
            raise ValueError('Unknown specification or CASE in semantic review')
        lines = (workspace / binding.spec_path).read_text().splitlines()
        if binding.spec_line > len(lines):
            raise ValueError('Specification line outside the reviewed source')
        clause = lines[binding.spec_line - 1]
        conflicts = []
        versions = re.findall(r'\bv\d+(?:\.\d+)*\b', clause, re.I)
        if (versions and not (facts['schema'] >= 4 and binding.version.startswith('sha256:'))
                and not any(re.search(r'\b' + re.escape(v) + r'\b', binding.version, re.I) for v in versions)):
            conflicts.append('Different clause version')
        values = re.findall(r'(?:expected|expects?|应为|预期)\s*[:=：]?\s*(-?\d+)\b', clause, re.I)
        if values and set(values) != {binding.expected}:
            conflicts.append('Conflicting explicit specification values')
        stimulus = re.fullmatch(r'\w+\s*=\s*(-?\d+)', binding.stimulus)
        for case in binding.cases:
            param = re.search(r'\[(-?\d+)\]$', cases[case]['nodeid'])
            if stimulus and param and stimulus[1] != param[1]:
                conflicts.append('Stimulus differs from the parameterized CASE')
        checks[key] = dict(clause=clause, conflicts=conflicts)
    return dict(tests=contexts, claims=checks)


def check_decision(facts, claim, review):
    """Keep unresolved counterevidence and unsupported test judgments out of confirmations."""
    if claim.decision == 'inconclusive':
        return
    semantic = facts['semantics']
    if semantic['claims'][claim.claim_id]['conflicts']:
        raise ValueError('Resolve specification or stimulus conflicts before adjudication')
    if claim.decision == 'confirmed':
        for key in claim.case_refs:
            context = semantic['tests'][key]
            assessment = review.test_reviews[key]
            if 'gap' in context or assessment.source.line not in context['lines']:
                raise ValueError('Cite the failing assertion or its independent expectation')
            if assessment.test_expected != claim.expected:
                raise ValueError('Test expectation contradicts the adopted specification')
