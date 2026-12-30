"""Account for missed evidence without deciding the truth of a report."""
from rca.run_records import reference as run_reference
import ast
from collections import defaultdict
from functools import lru_cache
from textwrap import dedent
import re

from rca.run_records import archived_run
from .call_arguments import call_arguments

_TEST = re.compile(r'(?<![A-Za-z0-9_])test_[A-Za-z0-9_]+(?![A-Za-z0-9_])')


_PAIR = re.compile(r'(?<![A-Za-z0-9_-])(FG-[A-Za-z0-9_-]+/FC-[A-Za-z0-9_-]+)(?![A-Za-z0-9_-])')


def _marks(ref):
    """Only accept direct, literal registrations of the enclosing signed function."""
    if not ref or ref.get('truncated') or not ref.get('excerpt'):
        return
    try:
        body = ast.parse(dedent(ref['excerpt'])).body
    except SyntaxError:
        return
    if len(body) != 1 or not isinstance(body[0], (ast.FunctionDef, ast.AsyncFunctionDef)) or body[0].name != ref['name']:
        return
    for stmt in body[0].body:
        if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
            continue
        call = stmt.value
        if not isinstance(call.func, ast.Attribute) or call.func.attr != 'mark_function' or len(call.args) < 2:
            continue
        obj = call.func.value
        fc, fn = call.args[:2]
        if (isinstance(obj, ast.Subscript) and isinstance(obj.value, ast.Attribute) and obj.value.attr == 'fc_cover'
                and isinstance(obj.slice, ast.Constant) and isinstance(fc, ast.Constant)
                and isinstance(fn, ast.Name) and fn.id == ref['name']):
            pair = f'{obj.slice.value}/{fc.value}'
            if _PAIR.fullmatch(pair):
                yield pair


def reconcile_nodes(cases, sections, definition):
    """Add only unambiguous, signed definitions as leads. Never infer causation."""
    if not isinstance(sections, list) or not sections:
        raise ValueError('Expected a nonempty section list')
    names = defaultdict(list)
    functional = {n for n, v in cases.items() if not v.get('selftest')}
    failures = {n for n in functional if cases[n]['status'] == 'FAIL'}
    for node in sorted(functional):
        name = node.partition('[')[0].split('::')[-1]
        names[name].append(node)
    marks = defaultdict(list)
    if any(isinstance(r, dict) and _PAIR.search(str(r.get('text', ''))) for r in sections):
        for node in sorted(failures):
            for pair in set(_marks(definition(node))):
                marks[pair].append(node)
    rows = {}
    selected = set()
    leads = set()
    for row in sections:
        if not isinstance(row, dict) or row.keys() != {'section', 'text', 'nodes'}:
            raise ValueError('Expected section, text and nodes')
        key, text, nodes = row['section'], row['text'], row['nodes']
        if not isinstance(key, str) or not key.strip() or key in rows or not isinstance(text, str) or not text.strip():
            raise ValueError('Invalid section or text')
        if (not isinstance(nodes, list) or not all(isinstance(n, str) and n in functional for n in nodes)
                or len(nodes) != len(set(nodes))):
            raise ValueError('Unknown, duplicate or nonfunctional node')
        selected.update(nodes)
        missing, ambiguous, exact = [], {}, {}
        for name in sorted(set(_TEST.findall(text))):
            matches = names.get(name, [])
            if len(matches) > 1:
                ambiguous[name] = matches
            elif len(matches) == 1 and (ref := definition(matches[0])):
                exact[matches[0]] = ref
            else:
                missing.append(name)
        registered = {pair: marks[pair] for pair in sorted(set(_PAIR.findall(text))) if pair in marks}
        related = {n for group in registered.values() for n in group}
        leads.update(related)
        leads.update(exact)
        rows[key] = dict(selected=sorted(nodes), explicit=exact, registered=registered,
                         additional=sorted((exact.keys() | related) - set(nodes)),
                         ambiguous=ambiguous, unresolved=missing)
    return dict(sections=rows, failures=sorted(failures), unselected=sorted(failures - selected),
                unlinked=sorted(failures - selected - leads), scope='evidence_leads_only')


def coverage_report(workspace, project, dut, run_name, sections):
    run = archived_run(workspace, project, run_name)
    record = run['record']
    if record['dut'] != dut:
        raise ValueError('Unexpected signed DUT')

    @lru_cache(maxsize=None)
    def definition(node):
        return call_arguments(workspace, project, node, record['source_after'])['definition']

    return dict(signature=run_reference(record), **reconcile_nodes(run['cases']['cases'], sections, definition))
