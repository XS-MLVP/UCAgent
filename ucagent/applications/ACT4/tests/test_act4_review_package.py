"""Exercise the offline expert delivery contract for completed generation runs."""

import difflib
import hashlib
import json
import shutil
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from ucagent_act4.attribution import PR_COAUTHOR, SOURCE_COMMENT
from ucagent_act4.checkers.act4_review_checker import digest as review_digest
from ucagent_act4.checkers.act4_review_package_checker import ACT4ReviewPackageChecker
from ucagent_act4.delivery_preflight import ACT4DeliveryPreflight
from ucagent_act4.mutation import mutation_basis
from ucagent_act4.pr_message import render_pr_message
from ucagent_act4.pr_plan import build_prs
from ucagent_act4.pr_series import sync_drafts

AGGREGATE = (b'diff --git a/generator.py b/generator.py\n--- a/generator.py\n+++ b/generator.py\n'
             b'@@ -1,2 +1,2 @@\n-old\n-unchecked\n+current\n+checked\n'
             b'diff --git a/gone.S b/gone.S\ndeleted file mode 100644\n--- a/gone.S\n+++ /dev/null\n@@ -1 +0,0 @@\n-old\n')
REPORT = '\n# H report\n\n<!-- ACT4 pr_series -->\n<!-- /ACT4 pr_series -->\n\n## Executive conclusion\n\nScope and limitations.\n'
VALUE_BODY = {'problem': 'generator.py emits values without checking them.', 'cause': 'generator.py:2 skips the comparison.',
              'changes': ['Read the emitted value.', 'Compare it with the expected value.', 'Report mismatches.'],
              'impact': 'Value checks only; the input format is unchanged.', 'reproduce': 'make spike EXTENSIONS=H',
              'conflicts': 'Open PRs not checked; compare value-check changes before submitting.'}


def prepare_checker(checker):
    """Share the accepted evidence across report preparation and publication."""
    prepared = ACT4ReviewPackageChecker('H', 'runs/assets', phase='prepare').set_workspace(checker.workspace)
    return prepared.set_stage_manager(checker.stage_manager)


def bind_review(base, checker):
    """Bind the fixture to the accepted review and independent ISA snapshot."""
    checker.smanager_set_value('act4_review:runs/assets/intermediate/H/review:H', {
        'final_snapshot': hashlib.sha256((base / 'review/final-accepted.json').read_bytes()).hexdigest(),
        'isa_plan': review_digest(json.loads((base / 'review/isa-plan-accepted.json').read_bytes()))})


def bind_drafts(root, base, checker):
    """Attach synthetic validation records to the exact draft bytes in this packaging fixture."""
    bind_review(base, checker)
    accepted = json.loads((base / 'review/final-accepted.json').read_bytes())
    drafts, _ = build_prs(base, accepted, root.parent.parent / 'act4-inputs', root / 'changes.patch')
    receipt = base / 'native-validation/receipt.json'
    native = json.loads(receipt.read_bytes())
    native['basis']['pr_patches'] = {draft['label']: draft['sha256'] for draft in drafts}
    native['basis']['pr_issues'] = {draft['label']: sorted(draft['issues']) for draft in drafts}
    native['basis'].update(head='a' * 40, validation_configs=['config/spike/rv64/test_config.yaml'])
    native['basis'].setdefault('pr_base', 'upstream')
    native['prs'] = {draft['label']: {'results': native['results']} for draft in drafts} if len(drafts) > 1 else {}
    native['validation_complete'] = True
    receipt.write_text(json.dumps(native))
    sync_drafts(root, drafts, prepare=True)
    mutation = base / 'mutation/receipt.json'
    mutation.parent.mkdir(exist_ok=True)
    fault = {'spec': {'instruction': 'add', 'effect': 'skip', 'field': 'rs1', 'mask': 1, 'value': 1, 'reason': 'Odd input.'},
             'outcome': 'new_detection', 'baseline': [{'result': 'passed', 'activation': None}],
             'candidate': [{'result': 'failed', 'elf': 'H.elf', 'activation': ['0x1000', '0x1'],
                            'test_info': 'test: 2; bin: odd', 'mismatch': {'actual': '0x0', 'expected': '0x1'}}]}
    results = {draft['label']: {'config': 'config/spike/rv64/test_config.yaml', 'faults': [fault],
                                'baseline': [{}], 'candidate': [{}]} for draft in drafts}
    for name, key in [('native-validation', f'act4_native_validation:{base}/native-validation'),
                      ('asset-validation', f'act4_asset_checklist:{base}/asset-validation:receipt'),
                      ('asset-inputs', f'act4_generation_run:{base}/asset-inputs')]:
        checker.smanager_set_value(key, hashlib.sha256((base / name / 'receipt.json').read_bytes()).hexdigest())
    basis = mutation_basis(base, drafts, checker.smanager_get_value)
    mutation.write_text(json.dumps({'basis': basis, 'prs': results, 'logs': {}}))
    checker.smanager_set_value(f'act4_mutation:{base}/mutation', hashlib.sha256(mutation.read_bytes()).hexdigest())


@pytest.fixture
def inputs(tmp_path):
    """Create a custom output path with reviewed changes, a deletion and a dependency patch."""
    output = Path('runs/assets')
    root = tmp_path / output
    base = root / 'intermediate/H'
    checkout = tmp_path / 'riscv-arch-test'
    checkout.mkdir()
    (checkout / 'generator.py').write_bytes(b'current\nchecked\n')
    digest = hashlib.sha256((checkout / 'generator.py').read_bytes()).hexdigest()
    baseline = tmp_path / 'act4-inputs'
    baseline.mkdir()
    (baseline / 'generator.py').write_bytes(b'old\nunchecked\n')
    (baseline / 'gone.S').write_bytes(b'old\n')
    for name in ('review-results/final.md', 'asset-inputs/selection.yaml', 'asset-inputs/policies.md',
                 'asset-validation/checklist.md', 'completion-validation/receipt.json', 'environment/summary.md',
                 'reports/design_review.md', 'review/baseline/large.elf', 'native-validation/raw.dat'):
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
    (root / 'final.md').write_text(REPORT)
    (root / 'changes.patch').write_bytes(AGGREGATE)
    patches = root / 'dependency-patches'
    patches.mkdir()
    (patches / 'model.patch').write_bytes(b'dependency')
    (patches / 'stale.patch').write_text('unreviewed')
    (base / 'review/final-accepted.json').write_text(json.dumps({
        'patch_sha256': hashlib.sha256(AGGREGATE).hexdigest(),
        'report_sha256': hashlib.sha256(b'review-results/final.md').hexdigest(),
        'findings': [{'id': 'F1', 'status': 'fixed', 'problem': 'Stale generator input',
                      'reason': 'Obsolete input removed', 'location': 'generator.py'}],
        'review_obligations': [{'id': 'O2', 'plan_items': ['I2'], 'findings': [], 'targets': ['rv64'],
                                'status': 'unverified', 'reason': 'No hardware trace.',
                                'requirement': 'Confirm the destination value on this profile.'}],
        'source_changes': [{'issues': ['F1'], 'paths': ['gone.S'], 'action': 'Drop old input'},
                           {'issues': ['I2'], 'paths': ['generator.py'], 'action': 'Check generated values'}],
        'changed_paths': ['generator.py', 'gone.S']}))
    source = base / 'review/isa-references/manual.adoc'
    source.parent.mkdir()
    source.write_text('= Synthetic ISA\n== Register writes\n----\n=== Not a section\n----\nWrite the result to Y.\n')
    (base / 'review/isa-plan-accepted.json').write_text(json.dumps({
        'inputs': {'references': {'manual.adoc': {'sha256': hashlib.sha256(source.read_bytes()).hexdigest()}}},
        'plan': {'requirements': [{'id': 'I2', 'requirement': 'Check generated values',
            'applicability': 'RV64 with feature X.', 'stimulus': 'Set Y to zero and execute X.',
            'observation': 'Y must contain the result.', 'basis': [{'path': 'isa-references/manual.adoc',
                'lines': [6, 6], 'quote': 'Write the result to Y.', 'observation': 'X writes Y.'}]}]}}))
    (base / 'asset-inputs/receipt.json').write_text(json.dumps({'repositories': {'act4': {
        'baseline': 'act4-inputs', 'upstream_head': 'a' * 40}}}))
    (base / 'pr-series').mkdir()
    (base / 'pr-series/plan.yaml').write_text(yaml.safe_dump({'prs': [
        {'issues': ['F1'], 'title': 'testgen: Drop obsolete generator input',
         'review_focus': {'path': 'gone.S', 'check': 'Does the replacement retain the retired case?',
                          'dut': 'Compare the old and new signatures for the same input.'},
         'body': {'problem': 'ACT4 still includes the retired gone.S test source.', 'cause': 'gone.S:1 contains the removed test case.',
                  'changes': ['Remove the retired test source.', 'Keep the generator input unchanged.', 'Recheck the changed source set.'],
                  'impact': 'Input selection only; emitted values are unchanged.', 'reproduce': 'make spike EXTENSIONS=H',
                  'conflicts': 'Open PRs not checked; compare generator input changes before submitting.'},
         'paths': ['gone.S']},
        {'issues': ['I2'], 'title': 'testgen: Check generated values', 'body': VALUE_BODY,
         'review_focus': {'path': 'generator.py', 'check': 'Can stale Y mask the missing write?',
                          'dut': 'Check the write enable and destination Y at retirement.'},
         'paths': ['generator.py']},
    ]}))
    (base / 'native-validation/receipt.json').write_text(json.dumps({'basis': {
        'sources': {'generator.py': digest, 'gone.S': None}}, 'coverage_closure': {'status': 'limited'}, 'results': [
            {'name': 'regeneration', 'status': 'passed'}, {'name': 'coverage_0', 'status': 'coverage_unavailable'},
            {'name': 'coverage_1', 'status': 'passed', 'bin_checks': {'H': {'status': 'limited', 'gained': 2}}}]}))
    (base / 'asset-validation/receipt.json').write_text(json.dumps({'evidence': {
        (output / 'dependency-patches/model.patch').as_posix(): {'sha256': hashlib.sha256(b'dependency').hexdigest()}}}))
    (base / 'asset_checklist.yaml').write_text('items: []\n')
    state = {}
    checker = ACT4ReviewPackageChecker('H', output.as_posix()).set_workspace(str(tmp_path))
    checker.set_stage_manager(SimpleNamespace(get_data=state.get, set_data=state.__setitem__))
    bind_drafts(root, base, checker)
    ok, result = prepare_checker(checker).do_check()
    assert ok, result
    return root, base, checkout, checker


def test_review_package_is_scoped_reproducible_and_readable(inputs):
    """Bundle reviewed source bytes, accepted patch content and readable reports, not work trees."""
    root, _, checkout, checker = inputs
    ok, result = checker.do_check()
    assert ok, result
    package = Path(result['archive'])
    assert package == root / 'H-expert-review.zip'
    snapshot = package.read_bytes()
    with zipfile.ZipFile(package) as archive:
        members = set(archive.namelist())
        assert archive.testzip() is None
        assert 'LINKS.md' in archive.read('README.md').decode()
        assert 'final.md#expert-review-focus' in archive.read('README.md').decode()
        assert 'Offline: [prs/PR-01/message.md]' in archive.read('LINKS.md').decode()
        assert {'sources/generator.py', 'dependency-patches/model.patch', 'final.md', 'changes.patch',
                'intermediate/H/review-results/final.md', 'intermediate/H/reports/design_review.md'} <= members
        assert archive.read('sources/generator.py') == b'current\nchecked\n'
        assert archive.read('intermediate/H/review-results/changes.patch') == archive.read('changes.patch') == AGGREGATE
        report = archive.read('final.md').decode()
        assert report.index('## Reading guide') < report.index('## PR index') < report.index('## Executive conclusion')
        focus = report.split('## Expert review focus\n')[1].split('## PR index')[0]
        first, second = focus.split('### PR-02 · I2')
        assert '### PR-01 · F1' in first and '`gone.S`' in first and 'No linked ISA requirement' in first
        assert 'Register writes' not in first and 'Not a section' not in focus
        assert '`generator.py`' in second and 'Can stale Y mask the missing write?' in second
        assert 'Register writes — `isa-references/manual.adoc:6-6`' in second
        assert 'Check the write enable and destination Y at retirement.' in second
        assert 'RV64 with feature X.' in second and 'Set Y to zero and execute X.' in second and 'Y must contain the result.' in second
        assert 'Final review · O2** (unverified, rv64) · I2:' in second and 'not DUT results' in focus
        assert 'intermediate/H/review/isa-references/manual.adoc' not in members
        assert 'Can stale Y' not in archive.read('prs/PR-02/message.md').decode()
        assert 'Stale generator input' in report and 'Check generated values' in report and 'coverage_0: coverage_unavailable' in report
        assert report.count('coverage_1: passed (bin comparison: H: limited)') == 3
        assert report.count('(same-bin gains: H: +2)') == 3
        assert 'Change coverage: **limited**' in report
        assert 'intermediate/H/mutation/receipt.json' in members
        assert '## Mutation testing' in report and report.count('PASS → FAIL') == 2
        assert report.count('ELFs triggering the fault: 0 → 1') == 2
        assert 'Odd input.' in report and '`H.elf`, first injection at PC `0x1000`, operand `0x1`' in report
        assert 'Failing check: `test: 2; bin: odd`. Actual `0x0`, expected `0x1`.' in report
        assert report.count('[Standalone native validation]') == 2 and report.count('[Combined native validation]') == 1
        assert 'git apply --check --index' in report and 'git commit -s -S -F' in report
        assert 'config/spike/rv64/test_config.yaml' in report
        assert 'intermediate/H/review/isa-plan-accepted.json' in members
        destination = checkout.parent / 'apply-series'
        shutil.copytree(checkout.parent / 'act4-inputs', destination)
        subprocess.run(['git', 'init', '-q', str(destination)], check=True)
        for label in ('PR-01', 'PR-02'):
            assert hashlib.sha256(archive.read(f'prs/{label}/changes.patch')).hexdigest() in report
            message = archive.read(f'prs/{label}/message.md').decode()
            trailer = 'Co-authored-by: UnityChip verfication AI-Agent<unitychip@bosc.ac.cn>'
            pending = 'and Reviewed by Expert [TO FILL]'
            assert message.endswith(f'\n\n{trailer}\n{pending}\n') and message.count(trailer) == message.count(pending) == 1
            signed = message.replace(pending, 'Reviewed-by: Expert <expert@example.org>')
            assert subprocess.check_output(['git', 'interpret-trailers', '--parse'], input=signed, text=True).startswith(trailer + '\n')
            assert 'run_0' not in message and 'regeneration: passed' not in message
            for item in ('changes.patch', 'message.md'):
                name = f'prs/{label}/{item}'
                assert f']({name})' in report and archive.read(name) == (root / name).read_bytes()
            subprocess.run(['git', '-C', str(destination), 'apply', '-'], input=archive.read(f'prs/{label}/changes.patch'), check=True)
            if label == 'PR-01':
                assert not (destination / 'gone.S').exists()
                assert (destination / 'generator.py').read_bytes() == b'old\nunchecked\n'
            standalone = checkout.parent / f'apply-{label.lower()}'
            shutil.copytree(checkout.parent / 'act4-inputs', standalone)
            subprocess.run(['git', 'init', '-q', str(standalone)], check=True)
            subprocess.run(['git', '-C', str(standalone), 'apply', '-'], input=archive.read(f'prs/{label}/changes.patch'), check=True)
        assert (destination / 'generator.py').read_bytes() == (checkout / 'generator.py').read_bytes()
        assert not (destination / 'gone.S').exists()
        assert archive.read('prs/PR-02/message.md').decode().split('\n\n') == [
            'testgen: Check generated values', VALUE_BODY['problem'], f'Cause: {VALUE_BODY["cause"]}',
            '- Read the emitted value.\n- Compare it with the expected value.\n- Report mismatches.',
            f'Scope: {VALUE_BODY["impact"]}\nReproduce: `make spike EXTENSIONS=H`', f'Conflicts: {VALUE_BODY["conflicts"]}',
            f'{trailer}\nand Reviewed by Expert [TO FILL]\n']
        assert not any(name.endswith(('stale.patch', 'gone.S', '.dat', '.elf', '.zip')) for name in members)
        assert b'gone.S' in archive.read('README.md')
        sums = archive.read('SHA256SUMS').decode().splitlines()
        assert set(sums) == {f'{hashlib.sha256(archive.read(name)).hexdigest()}  {name}'
                             for name in members - {'SHA256SUMS'}}
    ok, result = checker.do_check(is_complete=True)
    assert ok, result
    assert package.read_bytes() == snapshot


def test_finding_only_draft_uses_reviewed_isa_links_and_all_passages(inputs):
    """Recover linked requirements even when none is a direct PR issue, without bundling raw manuals."""
    root, base, _, checker = inputs
    accepted = base / 'review/final-accepted.json'
    data = json.loads(accepted.read_bytes())
    data['source_changes'][1]['issues'] = ['F1']
    data['review_obligations'][0].update(findings=['F1'], status='not_applicable', reason='Feature X is absent.')
    accepted.write_text(json.dumps(data))
    plan = base / 'pr-series/plan.yaml'
    entries = yaml.safe_load(plan.read_bytes())['prs']
    entries[1]['issues'] = ['F1']
    plan.write_text(yaml.safe_dump({'prs': entries}))
    design = base / 'review/isa-plan-accepted.json'
    document = json.loads(design.read_bytes())
    source = base / 'review/isa-references/other.md'
    source.write_text('The destination may be absent.\n')
    document['inputs']['references']['other.md'] = {'sha256': hashlib.sha256(source.read_bytes()).hexdigest()}
    document['plan']['requirements'][0]['basis'].append({'path': 'isa-references/other.md', 'lines': [1, 1],
        'quote': source.read_text().strip(), 'observation': 'The destination is optional.'})
    design.write_text(json.dumps(document))
    bind_drafts(root, base, checker)
    assert prepare_checker(checker).do_check()[0]
    ok, result = checker.do_check(is_complete=True)
    assert ok, result
    with zipfile.ZipFile(result['archive']) as archive:
        report = archive.read('final.md').decode()
        assert report.count('ISA Manual · I2** (via F1 → O2)') == 2
        assert 'Register writes — `isa-references/manual.adoc:6-6`; `isa-references/other.md:1-1`' in report
        assert 'not_applicable, rv64' in report and 'Feature X is absent.' in report
        assert archive.read('intermediate/H/review/isa-plan-accepted.json') == design.read_bytes()
        assert 'No linked ISA requirement' not in report


def test_mixed_issues_show_each_rule_once_and_label_the_final_decision(inputs):
    """Keep the final assessment tied to the correct rule when one draft addresses several issues."""
    root, base, _, checker = inputs
    accepted = base / 'review/final-accepted.json'
    data = json.loads(accepted.read_bytes())
    data['review_obligations'][0]['findings'] = ['F1']
    data['review_obligations'].append({**data['review_obligations'][0], 'id': 'O3', 'plan_items': ['I3'],
                                       'requirement': 'Check input ordering.', 'targets': ['rv32']})
    accepted.write_text(json.dumps(data))
    design = base / 'review/isa-plan-accepted.json'
    document = json.loads(design.read_bytes())
    rules = document['plan']['requirements']
    rules.append({**rules[0], 'id': 'I3', 'requirement': 'Inputs must be ordered.'})
    design.write_text(json.dumps(document))
    plan = base / 'pr-series/plan.yaml'
    entry = yaml.safe_load(plan.read_bytes())['prs'][1]
    entry.update(issues=['I2', 'F1'], paths=['generator.py', 'gone.S'])
    plan.write_text(yaml.safe_dump({'prs': [entry]}))
    bind_drafts(root, base, checker)
    assert prepare_checker(checker).do_check()[0]
    report = (root / 'final.md').read_text()
    assert report.count('ISA Manual · I2') == 1 and report.count('ISA Manual · I3') == 1
    assert 'O2** (unverified, rv64) · I2: Confirm the destination' in report
    assert 'O3** (unverified, rv32) · I3: Check input ordering.' in report


def test_open_finding_without_manual_or_pr_has_an_explicit_limitation(inputs):
    """Show a useful follow-up even when there is neither a proposed patch nor a manual citation."""
    root, base, _, checker = inputs
    accepted = base / 'review/final-accepted.json'
    data = json.loads(accepted.read_bytes())
    data['findings'][0].update(status='deferred', next_action='Check the feature flag in the DUT configuration.')
    data.update(changed_paths=[], source_changes=[], review_obligations=[], patch_sha256=hashlib.sha256(b'').hexdigest())
    accepted.write_text(json.dumps(data))
    (base / 'review/isa-plan-accepted.json').write_text(json.dumps({'inputs': {'references': {}},
        'plan': {'requirements': [], 'limitations': ['No ISA source selected.']}}))
    (root / 'changes.patch').write_bytes(b'')
    (base / 'pr-series/plan.yaml').unlink()
    bind_drafts(root, base, checker)
    assert prepare_checker(checker).do_check()[0]
    report = (root / 'final.md').read_text()
    assert 'Open finding · F1' in report and 'No ISA source selected.' in report
    assert 'No linked ISA requirement' in report and 'Check the feature flag in the DUT configuration.' in report
    assert 'Register writes' not in report and 'DUT scenario' not in report


@pytest.mark.parametrize('artifact', ['review/final-accepted.json', 'review/isa-plan-accepted.json', 'review/isa-references/manual.adoc'])
def test_review_focus_rejects_changed_evidence(inputs, artifact):
    """Do not refresh the report from a replaced snapshot or a different version of a cited manual."""
    root, base, _, checker = inputs
    previous = (root / 'final.md').read_bytes()
    path = base / artifact
    path.write_text('{}' if artifact.endswith('.json') else '== Wrong section\n')
    ok, error = prepare_checker(checker).do_check()
    assert not ok and error['next_action'] and (root / 'final.md').read_bytes() == previous


@pytest.mark.parametrize('overrides', [{'path': 'gone.S'}, {'check': 'TBD'}, {'dut': ''}, {'dut': 'First\nSecond'},
                                       {'check': 'Same question', 'dut': 'Same question'}, {'section': 'Invented'}])
def test_review_focus_requires_local_path_and_distinct_actionable_checks(inputs, overrides):
    """Keep questions tied to this standalone patch and manual references out of free-form metadata."""
    root, base, _, checker = inputs
    plan_path = base / 'pr-series/plan.yaml'
    plan = yaml.safe_load(plan_path.read_bytes())
    plan['prs'][1]['review_focus'].update(overrides)
    plan_path.write_text(yaml.safe_dump(plan))
    before = (root / 'final.md').read_bytes()
    ok, error = prepare_checker(checker).do_check()
    assert not ok and 'PR-02' in error['error'] and 'review_focus' in error['error']
    preflight = ACT4DeliveryPreflight(workspace=checker.workspace, output='runs/assets', suite='H', privileged=False).invoke({})
    assert not preflight['ready_for_check'] and 'review_focus' in preflight['next_action']
    assert (root / 'final.md').read_bytes() == before


def test_link_index_distinguishes_retained_files_and_rejects_broken_core_links(inputs):
    """Do not copy raw evidence or replace a good archive when a required link breaks."""
    root, base, _, checker = inputs
    report = root / 'final.md'
    with report.open('a') as stream:
        stream.write('\n[raw](intermediate/H/native-validation/raw.dat)\n\n[optional](dependency-patches/absent/)\n')
    ok, result = checker.do_check()
    assert ok, result
    archive = Path(result['archive'])
    with zipfile.ZipFile(archive) as bundle:
        index = bundle.read('LINKS.md').decode()
        assert 'Workspace only: `intermediate/H/native-validation/raw.dat`' in index
        assert hashlib.sha256((base / 'native-validation/raw.dat').read_bytes()).hexdigest() in index
        assert 'not present' in index
        assert 'intermediate/H/native-validation/raw.dat' not in bundle.namelist()
        assert bundle.read('final.md') == report.read_bytes()
    before = archive.read_bytes()
    with report.open('a') as stream:
        stream.write('\n[missing draft](prs/PR-99/message.md)\n')
    ok, failure = checker.do_check()
    assert not ok and 'required offline link' in failure['error'] and archive.read_bytes() == before


def test_report_lists_marked_postimages_not_deleted_or_unreviewed_files(inputs):
    """Review only surviving source headers in the accepted patch, including CRLF and large indivisible drafts."""
    root, base, checkout, checker = inputs
    name = 'generators/testgen/scripts/values.py'
    header = SOURCE_COMMENT.encode() + b'\r\n'
    content = header + b''.join(f'value_{index} = {index}\n'.encode() for index in range(99))
    (checkout / name).parent.mkdir(parents=True)
    (checkout / name).write_bytes(content)
    (checkout / 'unreviewed.py').write_bytes(header)
    (checkout.parent / 'act4-inputs/gone.S').write_bytes(header + b'old\n')
    deletion = b'@@ -1,2 +0,0 @@\n-' + header + b'-old\n'
    added = f'diff --git a/{name} b/{name}\nnew file mode 100644\n--- /dev/null\n+++ b/{name}\n@@ -0,0 +1,100 @@\n'.encode()
    change = AGGREGATE.replace(b'@@ -1 +0,0 @@\n-old\n', deletion) + added + b''.join(b'+' + line for line in content.splitlines(keepends=True))
    (root / 'changes.patch').write_bytes(change)
    accepted = base / 'review/final-accepted.json'
    data = json.loads(accepted.read_bytes())
    data['changed_paths'].append(name)
    data['source_changes'][1]['paths'].append(name)
    accepted.write_text(json.dumps({**data, 'patch_sha256': hashlib.sha256(change).hexdigest()}))
    plan_path = base / 'pr-series/plan.yaml'
    plan = yaml.safe_load(plan_path.read_bytes())
    plan['prs'][1]['paths'].append(name)
    plan_path.write_text(yaml.safe_dump(plan))
    receipt = base / 'native-validation/receipt.json'
    data = json.loads(receipt.read_bytes())
    data['basis']['sources'][name] = hashlib.sha256(content).hexdigest()
    receipt.write_text(json.dumps(data))
    bind_drafts(root, base, checker)
    prepare = prepare_checker(checker)
    assert prepare.do_check()[0]
    ok, result = checker.do_check()
    assert ok, result
    with zipfile.ZipFile(result['archive']) as archive:
        report = archive.read('final.md').decode()
        assert report == (root / 'final.md').read_text() and 'Review size:' in report
        section = report.split('## Source attribution review\n', 1)[1].split('<!-- /ACT4 pr_series -->', 1)[0]
        assert [row for row in section.splitlines() if row.startswith('- ')] == [f'- `{name}`']
        assert 'Generated by UCAgent' in section and 'Assisted by UCAgent' in section
        assert archive.read('sources/' + name) == content


@pytest.mark.parametrize(('overrides', 'expected'), [
    ({'cause': 'The check is missing.'}, 'file:line'), ({'cause': 'generator.py:0'}, 'file:line'),
    ({'changes': ['One.', 'Two.']}, '3–5'), ({'changes': list('abcdef')}, '3–5'),
    ({'changes': ['One.', 'one.', 'Three.']}, 'distinct'), ({'reproduce': 'make spike\nmake coverage'}, 'one nonempty'),
    ({'impact': '90% of cases.'}, 'numerator/denominator'), ({'impact': 'Signed-off-by: Reviewer'}, 'remove trailers'),
    ({'impact': 'Reviewed-by: Expert'}, 'remove trailers'), ({'problem': 'and Reviewed by Expert [TO FILL]'}, 'remove trailers'),
    ({'conflicts': ''}, 'conflicts'), ({'unexpected': 'extra'}, 'body must map'),
])
def test_invalid_submission_details(overrides, expected):
    """Reject ambiguous, unverifiable or misattributed message fields before drafting."""
    with pytest.raises(ValueError, match=expected):
        render_pr_message('testgen: Check values', {**VALUE_BODY, **overrides}, 'PR-02')


def test_submission_title_anchors_and_character_budget():
    """Count the rendered body including its trailer, not the title or the raw YAML."""
    title = 'Coverage: Count checked values'
    body = {**VALUE_BODY, 'cause': 'norm:value-check requires comparison.', 'impact': '9/10 = 90% of cases are checked.'}
    for invalid in ('Count checked values', 'Coverage: ', 'Coverage: Count\nvalues'):
        with pytest.raises(ValueError, match='title'):
            render_pr_message(invalid, body, 'PR-02')
    text = render_pr_message(title, body, 'PR-02').split('\n\n', 1)[1].rstrip('\n')
    body['impact'] += 'x' * (1000 - len(text))
    assert len(render_pr_message(title, body, 'PR-02').split('\n\n', 1)[1].rstrip('\n')) == 1000
    body['impact'] += 'x'
    with pytest.raises(ValueError, match='1001-character body'):
        render_pr_message(title, body, 'PR-02')


@pytest.mark.parametrize('privileged', [True, False])
def test_delivery_preflight_collects_independent_actionable_missing_inputs(inputs, privileged):
    """Return all independently detectable requirements for the selected workflow without writes."""
    root, base, _, checker = inputs
    accepted = base / 'review/final-accepted.json'
    accepted.write_text(json.dumps({**json.loads(accepted.read_bytes()), 'summary': 'Retained review summary.'}))
    plan_path = base / 'pr-series/plan.yaml'
    plan = yaml.safe_load(plan_path.read_bytes())
    del plan['prs'][0]['body']['conflicts']
    plan['prs'][0]['partial'] = True
    plan_path.write_text(yaml.safe_dump(plan))
    (root / 'prs/PR-02/changes.patch').unlink()
    (base / 'mutation/receipt.json').unlink()
    tool = ACT4DeliveryPreflight(workspace=checker.workspace, output='runs/assets', suite='H', privileged=privileged)
    before = (root / 'final.md').read_bytes()
    result = tool.invoke({})
    paths = [issue['artifact'] for issue in result['issues']]
    assert not result['ready_for_check'] and 'final.md' in paths and 'intermediate/H/pr-series/PR-01.patch' in paths
    assert any(item['artifact'].endswith('pr-series/plan.yaml') and 'PR-01' in item['next_action'] and 'conflicts' in item['next_action']
               for item in result['issues'])
    assert ('intermediate/H/reports/H_ai_review.yaml' in paths) is privileged
    assert 'final.md' in result['hash_after_render'] and 'prs/PR-02/changes.patch' in paths
    assert 'intermediate/H/mutation/receipt.json' in paths
    assert [item['path'] for item in result['generated_by_check']] == ['changes.patch']
    assert (root / 'final.md').read_bytes() == before


@pytest.mark.parametrize('dependency_only', [False, True])
def test_review_package_empty_contribution(inputs, dependency_only):
    """A genuine no-change review does not require sources or invent a patch."""
    root, base, _, checker = inputs
    accepted = base / 'review/final-accepted.json'
    data = json.loads(accepted.read_bytes())
    accepted.write_text(json.dumps({**data, 'changed_paths': [], 'patch_sha256': hashlib.sha256(b'').hexdigest()}))
    (root / 'changes.patch').write_bytes(b'')
    (base / 'pr-series/plan.yaml').unlink()
    if not dependency_only:
        (base / 'asset-validation/receipt.json').write_text('{"evidence":{}}')
    bind_drafts(root, base, checker)
    prepared = prepare_checker(checker)
    assert prepared.do_check()[0]
    ok, result = checker.do_check(is_complete=True)
    assert ok, result
    with zipfile.ZipFile(result['archive']) as archive:
        assert archive.read('changes.patch') == b''
        assert not any(name.startswith(('prs/', 'sources/')) for name in archive.namelist())
        assert ('dependency-patches/model.patch' in archive.namelist()) == dependency_only
        assert b'no upstream PR' in archive.read('final.md')
        assert b'No ACT4 PR or open finding' in archive.read('final.md')
        assert b'Not applicable: no ACT4 PR' in archive.read('final.md')
        assert b'no attribution choice is needed' in archive.read('final.md')


@pytest.mark.parametrize('problem', ['source', 'patch', 'dependency', 'deletion', 'report', 'symlink', 'traversal',
                                     'draft', 'message', 'index', 'mutation', 'missing_mutation'])
def test_invalid_inputs_do_not_publish_or_replace_archive(inputs, problem):
    """Identify the offending artifact and never leave a partial or invalid replacement ZIP."""
    root, base, checkout, checker = inputs
    ok, result = checker.do_check()
    assert ok, result
    archive = Path(result['archive'])
    previous = archive.read_bytes()
    if problem == 'traversal':
        target = base / 'review/final-accepted.json'
        target.write_text(json.dumps({**json.loads(target.read_bytes()), 'changed_paths': ['../outside']}))
        bind_review(base, checker)
        expected = '../outside'
    else:
        path = {'source': checkout / 'generator.py', 'patch': root / 'changes.patch',
                'dependency': root / 'dependency-patches/model.patch', 'deletion': checkout / 'gone.S',
                'report': root / 'final.md', 'index': root / 'final.md', 'symlink': base / 'environment/summary.md',
                'mutation': base / 'mutation/receipt.json', 'missing_mutation': base / 'mutation/receipt.json',
                'draft': root / 'prs/PR-01/changes.patch', 'message': root / 'prs/PR-02/message.md'}[problem]
        expected = path.name
        if problem in {'report', 'missing_mutation'}:
            path.unlink()
        elif problem == 'index':
            path.write_text(path.read_text().replace('coverage_0: coverage_unavailable', 'coverage_0: passed'))
        elif problem == 'symlink':
            path.unlink()
            path.symlink_to(root / 'final.md')
        else:
            path.write_bytes(b'unverified')
    ok, result = checker.do_check(is_complete=True)
    assert not ok and result['error_code'] == 'act4_review_package' and expected in result['error']
    assert archive.read_bytes() == previous
    assert not list(root.glob('.expert-review-*'))


@pytest.mark.parametrize(('problem', 'expected'), [
    ('missing_plan', 'plan.yaml'), ('unknown_job', 'require issues'), ('unrelated_path', 'source_changes'),
    ('overlapping_paths', 'already assigned'), ('empty_pr', 'paths'), ('bad_partial', 'must be a boolean'),
    ('incomplete', 'I2'), ('missing_finding', 'remaining fixed source findings'),
    ('wrong_members', 'paths'), ('no_message', 'body must map'), ('markers', 'marker'),
    ('repeated_credit', 'remove trailers'), ('duplicate_claim', 'title repeats PR-01'),
])
def test_bad_pr_plans_cannot_replace_a_verified_handoff(inputs, problem, expected):
    """Reject unsupported scopes, fabricated evidence and non-independent splits before replacing reviewed output."""
    root, base, _, checker = inputs
    assert checker.do_check()[0]
    plan_path = base / 'pr-series/plan.yaml'
    plan = yaml.safe_load(plan_path.read_bytes())
    first, last = plan['prs']
    if problem == 'unknown_job':
        first['checks'] = ['invented_ci']
    elif problem == 'overlapping_paths':
        plan['prs'].append({**last, 'issues': ['I2'], 'title': 'testgen: Duplicate the generated-value check'})
    elif problem == 'empty_pr':
        first['paths'] = []
    elif problem == 'bad_partial':
        first['partial'] = 'yes'
    elif problem == 'unrelated_path':
        first['issues'] = ['I2']
    elif problem == 'incomplete':
        plan['prs'].pop()
    elif problem == 'missing_finding':
        accepted = base / 'review/final-accepted.json'
        data = json.loads(accepted.read_bytes())
        data['findings'].append({**data['findings'][0], 'id': 'F2'})
        data['source_changes'].append({'issues': ['F2'], 'paths': ['generator.py'], 'action': 'Fix one more issue'})
        accepted.write_text(json.dumps(data))
        bind_review(base, checker)
    elif problem == 'wrong_members':
        first['paths'] = ['extra.py']
    elif problem == 'no_message':
        last['body'] = ''
    elif problem == 'repeated_credit':
        last['body']['conflicts'] = PR_COAUTHOR
    elif problem == 'duplicate_claim':
        last['title'] = first['title'].upper()
    elif problem == 'markers':
        (root / 'final.md').write_text('# H report\n\nNo PR index\n')
    plan_path.write_text(yaml.safe_dump(plan))
    if problem == 'missing_plan':
        plan_path.unlink()
    files = [root / 'final.md', root / 'prs/PR-01/changes.patch', root / 'H-expert-review.zip']
    original = [path.read_bytes() for path in files]
    prepared = prepare_checker(checker)
    ok, error = prepared.do_check()
    assert not ok and expected in error['error'] and error['next_action'], error
    assert [path.read_bytes() for path in files] == original


def test_local_overlay_is_not_shown_as_upstream_ready(inputs):
    """Imported inputs can be reviewed without advertising a clean upstream submission."""
    root, base, _, checker = inputs
    receipt = base / 'native-validation/receipt.json'
    native = json.loads(receipt.read_bytes())
    native['basis']['pr_base'] = 'imported'
    receipt.write_text(json.dumps(native))
    bind_drafts(root, base, checker)
    prepared = prepare_checker(checker)
    ok, detail = prepared.do_check()
    assert ok, detail
    report = (root / 'final.md').read_text()
    assert 'not verified against clean upstream' in report and 'git commit -s' not in report


@pytest.mark.parametrize('problem', ['missing_pr', 'stale_patch', 'stale_issues', 'wrong_base', 'failed_pr', 'failed_combined', 'empty_combined'])
def test_pr_handoff_requires_current_individual_and_combined_evidence(inputs, problem):
    """Never publish a split using only one scope's results or a different patch's receipt."""
    root, base, _, checker = inputs
    receipt = base / 'native-validation/receipt.json'
    native = json.loads(receipt.read_bytes())
    if problem == 'missing_pr':
        del native['prs']['PR-01']
    elif problem == 'stale_patch':
        native['basis']['pr_patches']['PR-02'] = '0' * 64
    elif problem == 'stale_issues':
        native['basis']['pr_issues']['PR-02'] = ['F1']
    elif problem == 'wrong_base':
        native['basis']['head'] = 'b' * 40
    elif problem == 'failed_pr':
        native['prs']['PR-02']['results'][0]['status'] = 'failed'
    elif problem == 'failed_combined':
        native['results'][0]['status'] = 'failed'
    else:
        native['results'] = []
    receipt.write_text(json.dumps(native))
    prepared = prepare_checker(checker)
    before = (root / 'final.md').read_bytes()
    ok, detail = prepared.do_check()
    assert not ok and 'validate' in detail['error']
    assert (root / 'final.md').read_bytes() == before


def test_single_issue_creates_one_draft_including_new_and_executable_files(inputs):
    """Keep one indivisible issue intact and reproduce added source and Git executable modes."""
    root, base, checkout, checker = inputs
    change = (b'diff --git a/new.S b/new.S\nnew file mode 100644\n--- /dev/null\n+++ b/new.S\n@@ -0,0 +1 @@\n+new\n'
              b'diff --git a/generator.py b/generator.py\nold mode 100644\nnew mode 100755\n')
    accepted = base / 'review/final-accepted.json'
    paths = ['new.S', 'generator.py']
    accepted.write_text(json.dumps({**json.loads(accepted.read_bytes()), 'source_changes': [{'issues': ['F1'], 'paths': paths, 'action': 'Add test'}],
                                   'changed_paths': paths, 'patch_sha256': hashlib.sha256(change).hexdigest()}))
    (root / 'changes.patch').write_bytes(change)
    plan = base / 'pr-series/plan.yaml'
    entry = yaml.safe_load(plan.read_bytes())['prs'][0]
    entry['review_focus']['path'] = 'new.S'
    plan.write_text(yaml.safe_dump({'prs': [{**entry, 'paths': paths}]}))
    bind_drafts(root, base, checker)
    prepared = prepare_checker(checker)
    assert prepared.do_check()[0]
    assert not (root / 'prs/PR-02').exists()
    destination = checkout.parent / 'apply-one'
    shutil.copytree(checkout.parent / 'act4-inputs', destination)
    subprocess.run(['git', 'init', '-q', str(destination)], check=True)
    subprocess.run(['git', '-C', str(destination), 'apply', str(root / 'prs/PR-01/changes.patch')], check=True)
    assert (destination / 'new.S').read_text() == 'new\n'
    assert (destination / 'generator.py').stat().st_mode & 0o100


def test_findings_for_a_shared_path_are_grouped_in_one_independent_pr(inputs):
    """Group distinct findings for one changed file so drafts remain independently applicable."""
    root, base, _, checker = inputs
    accepted = base / 'review/final-accepted.json'
    data = json.loads(accepted.read_bytes())
    data['findings'].append({**data['findings'][0], 'id': 'F2', 'root_cause_key': 'other'})
    data['source_changes'].append({'issues': ['F2'], 'paths': ['generator.py'], 'action': 'Remove stale input'})
    accepted.write_text(json.dumps(data))
    plan_path = base / 'pr-series/plan.yaml'
    plan = yaml.safe_load(plan_path.read_bytes())
    plan['prs'][1]['issues'].append('F2')
    plan_path.write_text(yaml.safe_dump(plan))
    bind_drafts(root, base, checker)
    prepare = prepare_checker(checker)
    ok, detail = prepare.do_check()
    assert ok, detail
    assert 'review-results/final.md#finding-F2' in (root / 'final.md').read_text()
    plan['prs'].append({**plan['prs'][1], 'issues': ['F2'], 'title': 'testgen: Split the same file into another PR'})
    plan_path.write_text(yaml.safe_dump(plan))
    ok, detail = prepare.do_check()
    assert not ok and 'already assigned' in detail['error']


def test_independent_hunks_can_share_a_source_but_not_a_predecessor(inputs):
    """Keep distant independent fixes split; reject stacked diffs or unreviewed edits."""
    root, base, checkout, _ = inputs
    original = ['old\n', *(f'line_{index}\n' for index in range(12)), 'unchecked\n']
    updated = ['current\n', *original[1:-1], 'checked\n']

    def diff(before, after):
        """Produce a single-file diff against the supplied starting snapshot."""
        return ''.join(difflib.unified_diff(before, after, 'a/generator.py', 'b/generator.py')).encode()

    (checkout.parent / 'act4-inputs/generator.py').write_text(''.join(original))
    aggregate = root / 'changes.patch'
    aggregate.write_bytes(diff(original, updated))
    accepted = json.loads((base / 'review/final-accepted.json').read_bytes())
    accepted.update(changed_paths=['generator.py'], patch_sha256=hashlib.sha256(aggregate.read_bytes()).hexdigest())
    accepted['source_changes'][0]['paths'] = ['generator.py']
    plan_path = base / 'pr-series/plan.yaml'
    plan = yaml.safe_load(plan_path.read_bytes())
    for entry in plan['prs']:
        entry.update(partial=True, paths=['generator.py'])
        entry['review_focus']['path'] = 'generator.py'
    plan_path.write_text(yaml.safe_dump(plan))
    first, second = base / 'pr-series/PR-01.patch', base / 'pr-series/PR-02.patch'
    first.write_bytes(diff(original, ['current\n', *original[1:]]))
    second.write_bytes(diff(original, [*original[:-1], 'checked\n']))
    drafts, _ = build_prs(base, accepted, checkout.parent / 'act4-inputs', aggregate)
    assert len(drafts) == 2 and b'+current' not in drafts[1]['patch']
    moved = [*updated[:-1], 'old\n']
    aggregate.write_bytes(diff(original, moved))
    accepted['patch_sha256'] = hashlib.sha256(aggregate.read_bytes()).hexdigest()
    second.write_bytes(diff(original, [*original[:-1], 'old\n']))
    drafts, _ = build_prs(base, accepted, checkout.parent / 'act4-inputs', aggregate)
    assert b'-old\n' in drafts[0]['patch'] and b'+old\n' in drafts[1]['patch']
    second.write_bytes(diff(original, [*original[:-1], 'unreviewed\n']))
    with pytest.raises(ValueError, match='temporary edit'):
        build_prs(base, accepted, checkout.parent / 'act4-inputs', aggregate)
    second.write_bytes(diff(['current\n', *original[1:]], updated).replace(b'-unchecked', b'-missing'))
    with pytest.raises(ValueError, match='PR-02 on the imported baseline'):
        build_prs(base, accepted, checkout.parent / 'act4-inputs', aggregate)


def test_feature_only_generation_cannot_hide_an_independent_requirement(inputs):
    """Planned additions can share files, but one broad PR cannot absorb independent accepted changes."""
    root, base, _, checker = inputs
    accepted = base / 'review/final-accepted.json'
    data = json.loads(accepted.read_bytes())
    data['findings'] = []
    data['source_changes'][0]['issues'] = ['I1']
    accepted.write_text(json.dumps(data))
    design = base / 'review/isa-plan-accepted.json'
    data = json.loads(design.read_bytes())
    data['plan']['requirements'].append({**data['plan']['requirements'][0], 'id': 'I1', 'requirement': 'Use the current input source'})
    design.write_text(json.dumps(data))
    plan_path = base / 'pr-series/plan.yaml'
    plan = yaml.safe_load(plan_path.read_bytes())
    plan['prs'][0]['issues'] = ['I1']
    plan_path.write_text(yaml.safe_dump(plan))
    bind_drafts(root, base, checker)
    prepare = prepare_checker(checker)
    assert prepare.do_check()[0]
    first = plan['prs'][0]
    plan_path.write_text(yaml.safe_dump({'prs': [{**first, 'issues': ['I1']}]}))
    ok, detail = prepare.do_check()
    assert not ok and 'I2' in detail['error']
