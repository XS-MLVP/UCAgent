"""Reopen two native Toffee runs to assess an isolated change to a test oracle."""
from rca.run_records import reference as run_reference
import difflib
from pathlib import Path

from toffee_ut.workspace.paths import digest, direct_path, local_path
from rca.run_records import archived_run
from rca.case_review import first_failure
from ..validation.expectation import isolated_expectation


def inspect_probe(workspace, project, case, probe):
    """Determine sensitivity to the proposed edit, leaving semantic correctness to Spec review."""
    trial = direct_path(local_path(workspace, probe.workspace))
    original = archived_run(workspace, project, case['run'], current=False, historical=True)
    diagnostic = archived_run(trial, project, probe.run)
    before, after = original['record'], diagnostic['record']
    if (not before['full_selection'] or not after['full_selection']
            or any(before[k] != after[k] for k in ('dut', 'runtime', 'seed', 'selection', 'extra_inputs'))
            or original['cases']['collection'] != diagnostic['cases']['collection']):
        raise ValueError('Oracle experiment changed the DUT, seed, runtime or collection')
    node = case['nodeid']
    test = node.partition('::')[0]
    left, right = before['source_after'], after['source_after']
    if (test not in left or left.keys() != right.keys()
            or {name for name in left if left[name] != right[name]} != {test}):
        raise ValueError('Oracle experiment must change exactly the selected test source')
    sources = []
    paths = []
    for root, snapshot in ((workspace, left), (trial, right)):
        path = direct_path(local_path(root, (Path(project) / test).as_posix()))
        if digest(path) != snapshot[test]:
            raise ValueError('Oracle source changed since execution')
        sources.append(path.read_text().splitlines())
        paths.append(path)
    changes = [item for item in difflib.SequenceMatcher(None, *sources, autojunk=False).get_opcodes()
               if item[0] != 'equal']
    line = probe.line
    if changes != [('replace', line - 1, line, line - 1, line)]:
        raise ValueError('Pin the single changed oracle line')
    failure = first_failure(original['cases']['cases'][node]['phases']['call']['failure'])
    if (not failure or not failure[1] or failure[1][0] != test
            or not isolated_expectation(*paths, line=int(failure[1][1]))):
        raise ValueError('Only an isolated expectation edit for this failing assertion is allowed')
    selected = [node, *probe.controls]
    if len(set(selected)) != len(selected):
        raise ValueError('Select distinct oracle triggers and controls')
    for item in selected:
        for run in (original, diagnostic):
            row = run['cases']['cases'][item]
            expected = 'FAIL' if item == node and run is original else 'PASS'
            phases = {name: value['outcome'] for name, value in row['phases'].items()}
            if (row['status'] != expected or row['selftest'] or not row['native_duts']
                    or row.get('declared_native_seed') != before['seed']
                    or phases != dict(setup='passed', call='failed' if expected == 'FAIL' else 'passed', teardown='passed')):
                raise ValueError(f'Incomplete oracle observation for {item}')
            if [dut['class'] for dut in row['native_duts']] != case['native_classes']:
                raise ValueError('Oracle experiment changed native DUT registration')
    others = [item for item in original['cases']['collection'] if item != node
              and original['cases']['cases'][item]['status'] != diagnostic['cases']['cases'][item]['status']]
    return dict(grade='native', status='oracle_sensitive', original=run_reference(before),
                diagnostic=run_reference(after), test=test, line=line, controls=probe.controls,
                before=sources[0][line - 1], after=sources[1][line - 1], other_changes=others)
