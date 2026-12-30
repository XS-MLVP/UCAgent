"""Portable review evidence shared with external consumers."""
from copy import deepcopy

from . import compare_runs, fingerprint, subject_fields, validation_status


def native_entry(record):
    """Project a verified ToffeeUT publication to a portable, path-redacted contract."""
    scope = record['scope']
    subject = subject_fields({key: scope[key] for key in ('identity_kind', 'repair_subject_id')})
    if subject['identity_kind'] != 'review_root':
        raise ValueError('A native repair experiment must refer to a review root')
    # Messages can contain local paths. Keep only the normalized comparison sites.
    runs = deepcopy(record['runs'])
    for phase in runs.values():
        for row in phase['rows'].values():
            if row.get('first_failure'):
                row['first_failure'].pop('message', None)
                row['first_failure'].pop('statement', None)
    if scope.get('probe_only'):
        subject['probe_only'] = True
    if scope.get('replay_binding'):
        subject['replay_binding'] = scope['replay_binding']
    if scope.get('mixed_helpers'):
        subject['mixed_helpers'] = scope['mixed_helpers']
    if scope.get('selftest_helpers'):
        subject['selftest_helpers'] = scope['selftest_helpers']
    return dict(source='toffee_ut', grade='native_verified', task_id=scope['task_id'], dut=record['dut'],
                source_scope_id=scope['source_scope_id'], **subject, original=scope['original'],
                review=scope.get('audit_sha256'), seed=scope['seed'], suite=scope['suite'],
                triggers=scope['triggers'], controls=scope['controls'], cases=scope['cases'],
                candidate=record['candidate_signature'], patch_sha256=record['patch_sha256'],
                build=record['build']['sha256'], runs=runs, status=record['status'],
                publication_sha256=fingerprint(record), attempt=record['start'])


def validate_entry(item):
    if item['source'] != 'toffee_ut' or item['grade'] != 'native_verified':
        raise ValueError('Unknown evidence source')
    if subject_fields(item)['identity_kind'] != 'review_root':
        raise ValueError('Invalid review identity')
    expected = {case['nodeid']: case['first_failure'] for case in item['cases'].values()}
    if set(expected) != set(item['triggers']):
        raise ValueError('Unmapped trigger')
    stages = []
    for stage in ('targeted', 'full'):
        original = item['runs'][stage + '_clean']['rows']
        patched = item['runs'][stage + '_patched']['rows']
        suite = item['suite'] if stage == 'full' else item['triggers'] + item['controls']
        if item.get('attempt', {}).get('schema', 1) >= 6:
            expected_helpers = item.get('mixed_helpers', {}) if stage == 'full' else {}
            expected_selftests = item.get('selftest_helpers', {}) if stage == 'full' else {}
            for rows in (original, patched):
                if any('role' not in r for r in rows.values()) or {
                        n: r.get('helper') for n, r in rows.items()
                        if r['role'] == 'mixed_helper'} != expected_helpers:
                    raise ValueError('Portable helper evidence differs from the signed role map')
                if {n: r['helper'] for n, r in rows.items()
                        if r['role'] == 'selftest' and 'helper' in r} != expected_selftests:
                    raise ValueError('Portable self-test evidence differs from the signed role map')
        stages.append(compare_runs(original, patched, item['triggers'], item['controls'], suite,
                                   expected_failures=expected))
    status = validation_status(*stages, probe_only=item.get('probe_only', False))
    if item['status'] != status:
        raise ValueError('Export conflicts with independent run comparison')


def export_record(record):
    """Project a checked validation without GT admission, scoring or absolute workspace paths."""
    item = native_entry(record)
    validate_entry(item)
    return dict(schema='gt-bench.review-evidence.v1', entries=[item], sha256=fingerprint([item]))
