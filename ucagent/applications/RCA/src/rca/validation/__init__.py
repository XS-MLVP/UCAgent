"""Framework-independent contracts shared by ToffeeUT and offline benchmark consumers."""

import hashlib
import json
import re
import xml.etree.ElementTree as ET


def fingerprint(value):
    """Hash a canonical JSON value, preserving list order and complete node IDs."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def subject_fields(value):
    """Normalize only explicit legacy GT input and reject ambiguous subject declarations."""
    kind = value.get('identity_kind')
    if kind is None and value.get('gt_id'):
        kind = 'admitted_or_legacy_gt'
    subject = value.get('repair_subject_id') or value.get('gt_id')
    if not isinstance(subject, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]*', subject):
        raise ValueError('Missing or invalid repair subject')
    if any(value.get(k) not in (None, '', subject) for k in ('gt_id', 'provisional_gt_id', 'repair_subject_id')):
        raise ValueError('Conflicting subject identifiers')
    if (kind == 'review_root' and not subject.startswith(('PGT-', 'GT-'))
            and not value.get('gt_id') and not value.get('provisional_gt_id')):
        return {'identity_kind': kind, 'repair_subject_id': subject}
    if kind == 'provisional_gt' and subject.startswith('PGT-') and not value.get('gt_id'):
        fields = {'identity_kind': kind, 'repair_subject_id': subject, 'provisional_gt_id': subject}
        if 'revision' in value:
            if not isinstance(value['revision'], str) or not value['revision'].strip():
                raise ValueError('Invalid external revision')
            fields['revision'] = value['revision']
        return fields
    if (kind == 'admitted_or_legacy_gt' and not value.get('provisional_gt_id')
            and not re.fullmatch(r'R[0-9]+|PGT-.*', subject)):
        return {'identity_kind': kind, 'gt_id': subject}
    raise ValueError(f'Unsupported or inconsistent repair identity {kind!r} for {subject}')


def junit_id(node):
    """Project a known pytest identity to JUnit without losing parameter contents."""
    path, sep, test = node.partition('::')
    if not sep or not path.endswith('.py'):
        return node
    name, bracket, parameters = test.partition('[')
    *classes, function = name.split('::')
    owner = '.'.join([path[:-3].replace('/', '.'), *classes])
    return owner + '::' + function + bracket + parameters


def load_cases(path):
    """Reject ambiguous JUnit evidence before any dictionary reduction."""
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        raise ValueError(f'Invalid JUnit XML in {path}') from exc
    if root.tag not in {'testsuites', 'testsuite'}:
        raise ValueError('Expected a JUnit test suite')
    cases = {}
    for case in root.iter('testcase'):
        if not all((case.get(k) or '').strip() for k in ('classname', 'name')):
            raise ValueError('Missing JUnit testcase identity')
        name = f"{case.get('classname')}::{case.get('name')}"
        if name in cases:
            raise ValueError(f'duplicate JUnit testcase identity: {name} ({path})')
        outcomes = [item for item in case if item.tag in ('failure', 'error', 'skipped')]
        if len(outcomes) > 1:
            raise ValueError(f'Ambiguous JUnit outcome for {name}')
        row = {'status': 'passed', 'detail': ''}
        if outcomes:
            item, = outcomes
            row = {'status': item.tag, 'detail': '\n'.join(filter(None, [item.get('message'), item.text]))}
        cases[name] = row
    for suite in root.iter():
        if suite.tag not in {'testsuites', 'testsuite'}:
            continue
        for key, tag in [('tests', 'testcase'), ('failures', 'failure'), ('errors', 'error'), ('skipped', 'skipped')]:
            if key in suite.attrib and int(suite.attrib[key]) != sum(1 for _ in suite.iter(tag)):
                raise ValueError(f'Inconsistent JUnit {key} count')
    if not cases:
        raise ValueError('Empty JUnit collection')
    return cases


def _location(path, line):
    """Keep the test-relative path when pytest ran in an isolated worktree."""
    path = path.strip().replace('\\', '/')
    if path.startswith('/') or re.match(r'^[a-zA-Z]:/', path):
        path = 'tests/' + path.rsplit('/tests/', 1)[1] if '/tests/' in path else path.rsplit('/', 1)[-1]
    return f'{path}:{line}'


def _first_failure_info(failure, raw):
    """Describe the first pytest exception and the caller that reached a helper."""
    if not failure:
        return None
    messages, position, context = failure
    head = messages[0]
    exc = re.match(r'([\w.]+)(?=:|$)', head)
    # Pytest's rewritten bare asserts often have the type only in the footer.
    footer = re.search(r'(?m)^([^\n]+\.py):(\d+): ([\w.]+)[ \t]*$', raw)
    exception = footer[3] if footer else (exc[1] if exc else None)
    call = re.search(r'(?m)^([^\n]+\.py):(\d+):[ \t]*$', raw[:footer.start()]) if footer else None
    block = re.split(r'(?m)^E[ \t]+\S', raw, maxsplit=1)[0]
    statements = re.findall(r'(?m)^>[ \t]+([^\n]+)', block)
    return dict(location=_location(*position) if position else None,
                caller=_location(call[1], call[2]) if call else None,
                exception=exception, message=head[:240], diagnostic_sha256=fingerprint([messages, context]),
                statement=statements[-1].strip()[:240] if statements else None)


def failure_outcome(failure, raw):
    """Retain a bounded diagnosis alongside the original signed failure identity."""
    row = {'status': 'failure', 'detail': fingerprint(failure) if failure else '',
           'first_failure': _first_failure_info(failure, raw)}
    if 'DID NOT RAISE' in raw:
        row['expected_exception_missing'] = True
    return row


def _first_failure_change(left, right):
    """A changed symptom alone cannot show that the original assertion now passes."""
    def is_timeout(info):
        return (info.get('exception') or '').split('.')[-1] in ('TimeoutError', 'TimeoutExpired')

    before, after = left.get('first_failure'), right.get('first_failure')
    if not left.get('detail') or not right.get('detail'):
        kind = 'insufficient'
    elif before and after and before['location'] and after['location'] and (
            before['location'] != after['location'] or before['caller'] != after['caller']):
        kind = 'moved_to_timeout' if is_timeout(after) and not is_timeout(before) else 'moved'
    elif left['detail'] == right['detail']:
        kind = 'unchanged'
    else:
        kind = 'changed'
    change = dict(kind=kind, before=before, after=after)
    if before and after:
        change['same_diagnostic'] = before['diagnostic_sha256'] == after['diagnostic_sha256']
        if before.get('statement') and after.get('statement'):
            change['same_statement_excerpt'] = before['statement'] == after['statement']
    return change


def validation_status(targeted, full, *, probe_only=False):
    """A sensitivity experiment can pass the suite without qualifying a repair."""
    status = full['status'] if targeted['confirmation_eligible'] else targeted['status']
    if probe_only and status == 'regression_confirmed':
        return 'regression_requires_adjudication'
    return status


def trusted_helper(helper):
    """Pin the UCAgent UnitTest test_utils.py implementation, not a self-declared mock class."""
    if not isinstance(helper, dict) or helper.keys() != {'class', 'source', 'sha256'}:
        return False
    source = helper['source']
    return (helper['class'] == 'MockDUT' and isinstance(source, str)
            and source.endswith('.py') and '\\' not in source and '\x00' not in source
            and not set(source.split('/')).intersection({'', '.', '..'})
            and helper['sha256'] == 'b00beefbd739e71c786b1c92516b9a6c5ceac1103ac1c6a091532479392aed98')


def compare_runs(clean, patched, triggers, controls, suite, *, expected_failures=None):
    """Compare two verified runs with explicit plan, exact IDs and first-failure identities."""
    expected = set(suite)
    trigger, control = set(triggers), set(controls)
    result = {'missing_cases': sorted(expected - patched.keys()), 'added_cases': sorted(patched.keys() - expected),
              'clean_missing': sorted(expected - clean.keys()), 'clean_added': sorted(clean.keys() - expected),
              'new_failures': [], 'fixed_failures': [], 'retained_failures': [], 'adjudication_required': [],
              'first_failure_changes': {}, 'control_regressions': [], 'confirmation_eligible': False}
    if (not expected or len(expected) != len(suite) or expected != clean.keys() or expected != patched.keys()
            or not trigger or not control or trigger & control or not (trigger | control) <= expected
            or len(trigger) != len(triggers) or len(control) != len(controls)):
        return dict(result, status='inconclusive_environment', reason='Invalid plan or collection drift')
    for node in sorted(expected):
        left, right = clean[node], patched[node]
        before, after = left['status'], right['status']
        if node in control and before == 'passed' and after != 'passed':
            result['control_regressions'].append(node)
        role = left.get('role')
        if ('role' in left or 'role' in right or 'helper' in left or 'helper' in right):
            if (role not in {'native', 'selftest', 'not_executed', 'mixed_helper'}
                    or role != right.get('role') or left.get('helper') != right.get('helper')
                    or (node in trigger | control and role != 'native')
                    or (role == 'mixed_helper' and not trusted_helper(left.get('helper')))
                    or (role == 'selftest' and ('helper' in left or 'helper' in right)
                        and not trusted_helper(left.get('helper')))
                    or (role not in {'mixed_helper', 'selftest'} and ('helper' in left or 'helper' in right))
                    or (role == 'not_executed' and ({before, after} - {'skipped', 'xfail'}))):
                return dict(result, status='inconclusive_environment', reason=f'Inconsistent DUT role for {node}')
        allowed = {'passed', 'failure', 'skipped', 'xfail'}
        if before not in allowed or after not in allowed:
            return dict(result, status='inconclusive_environment', reason=f'Incomplete execution of {node}')
        if node in control and before != 'passed':
            return dict(result, status='inconclusive_environment', reason=f'Unstable original control {node}')
        if node in trigger and (before != 'failure' or not left.get('detail') or
                                (expected_failures is not None and left['detail'] != expected_failures.get(node))):
            return dict(result, status='inconclusive_environment', reason=f'Original trigger mismatch {node}')
        if before == 'passed' and after == 'failure':
            result['new_failures'].append(node)
            if right.get('expected_exception_missing'):
                result.setdefault('oracle_suspects', []).append(node)
        elif before == 'failure' and after == 'passed':
            result['fixed_failures'].append(node)
        elif before == after == 'failure':
            change = _first_failure_change(left, right)
            result['first_failure_changes'][node] = change
            if node in trigger or change['kind'] != 'unchanged':
                result['adjudication_required'].append(node)
            else:
                result['retained_failures'].append(node)
        elif before != after:
            result['adjudication_required'].append(node)
    if result['new_failures']:
        return dict(result, status='repair_retry')
    if result['adjudication_required']:
        return dict(result, status='regression_requires_adjudication')
    return dict(result, status='regression_confirmed', confirmation_eligible=True)
