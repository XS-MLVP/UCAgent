"""Exercise the offline expert delivery contract for completed generation runs."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import zipfile

import pytest
import yaml

from ucagent_act4.attribution import PR_COAUTHOR, SOURCE_COMMENT
from ucagent_act4.delivery_preflight import ACT4DeliveryPreflight
from ucagent_act4.checkers.act4_review_package_checker import ACT4ReviewPackageChecker
from ucagent_act4.pr_message import render_pr_message


AGGREGATE = (b'diff --git a/generator.py b/generator.py\n--- a/generator.py\n+++ b/generator.py\n'
             b'@@ -1,2 +1,2 @@\n-old\n-unchecked\n+current\n+checked\n'
             b'diff --git a/gone.S b/gone.S\ndeleted file mode 100644\n--- a/gone.S\n+++ /dev/null\n@@ -1 +0,0 @@\n-old\n')
FIRST = (b'diff --git a/generator.py b/generator.py\n--- a/generator.py\n+++ b/generator.py\n'
         b'@@ -1,2 +1,2 @@\n-old\n+current\n unchecked\n' + AGGREGATE[AGGREGATE.index(b'diff --git a/gone.S'):])
REPORT = '\n# H report\n\n<!-- ACT4 pr_series -->\n<!-- /ACT4 pr_series -->\n\n## Executive conclusion\n\nScope and limitations.\n'
VALUE_BODY = {'problem': 'generator.py emits values without checking them.', 'cause': 'generator.py:2 skips the comparison.',
              'changes': ['Read the emitted value.', 'Compare it with the expected value.', 'Report mismatches.'],
              'impact': 'Value checks only; the input format is unchanged.', 'reproduce': 'make spike EXTENSIONS=H',
              'conflicts': 'Open PRs not checked; compare value-check changes before submitting.'}


@pytest.fixture
def inputs(tmp_path):
    """Create a custom output path with reviewed changes, a deletion and a dependency."""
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
        'source_changes': [{'issues': ['F1'], 'paths': ['generator.py', 'gone.S'], 'action': 'Drop old input'},
                           {'issues': ['I2'], 'paths': ['generator.py'], 'action': 'Check generated values'}],
        'changed_paths': ['generator.py', 'gone.S']}))
    (base / 'review/isa-plan-accepted.json').write_text(json.dumps({'plan': {'requirements': [
        {'id': 'I2', 'requirement': 'Check generated values'}]}}))
    (base / 'asset-inputs/receipt.json').write_text(json.dumps({'repositories': {'act4': {
        'baseline': 'act4-inputs', 'upstream_head': 'a' * 40}}}))
    (base / 'pr-series').mkdir()
    (base / 'pr-series/plan.yaml').write_text(yaml.safe_dump({'prs': [
        {'issue': 'F1', 'title': 'testgen: Drop obsolete generator input',
         'body': {'problem': 'generator.py still reads the retired input.', 'cause': 'generator.py:1 names the old source.',
                  'changes': ['Select the current input.', 'Stop reading the retired source.', 'Delete gone.S.'],
                  'impact': 'Input selection only; emitted values are unchanged.', 'reproduce': 'make spike EXTENSIONS=H',
                  'conflicts': 'Open PRs not checked; compare generator input changes before submitting.'},
         'checks': ['regeneration'], 'paths': ['generator.py', 'gone.S'], 'partial': True},
        {'issue': 'I2', 'title': 'testgen: Check generated values', 'body': VALUE_BODY,
         'checks': ['run_0'], 'paths': ['generator.py']},
    ]}))
    (base / 'pr-series/PR-01.patch').write_bytes(FIRST)
    (base / 'native-validation/receipt.json').write_text(json.dumps({'basis': {
        'sources': {'generator.py': digest, 'gone.S': None}}, 'results': [
            {'name': 'regeneration', 'status': 'passed'}, {'name': 'run_0', 'status': 'unverified'}]}))
    (base / 'asset-validation/receipt.json').write_text(json.dumps({'evidence': {
        (output / 'dependency-patches/model.patch').as_posix(): {'sha256': hashlib.sha256(b'dependency').hexdigest()}}}))
    checker = ACT4ReviewPackageChecker('H', output.as_posix()).set_workspace(str(tmp_path))
    ok, result = ACT4ReviewPackageChecker('H', output.as_posix(), phase='prepare').set_workspace(str(tmp_path)).do_check()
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
        assert 'Offline: [prs/PR-01/message.md]' in archive.read('LINKS.md').decode()
        assert {'sources/generator.py', 'dependency-patches/model.patch', 'final.md', 'changes.patch',
                'intermediate/H/review-results/final.md', 'intermediate/H/reports/design_review.md'} <= members
        assert archive.read('sources/generator.py') == b'current\nchecked\n'
        assert archive.read('intermediate/H/review-results/changes.patch') == archive.read('changes.patch') == AGGREGATE
        report = archive.read('final.md').decode()
        assert report.index('## Reading guide') < report.index('## PR index') < report.index('## Executive conclusion')
        assert 'Stale generator input' in report and 'Check generated values' in report and 'run_0: unverified' in report
        assert 'intermediate/H/review/isa-plan-accepted.json' in members
        destination = checkout.parent / 'apply-series'
        shutil.copytree(checkout.parent / 'act4-inputs', destination)
        subprocess.run(['git', 'init', '-q', str(destination)], check=True)
        for label in ('PR-01', 'PR-02'):
            message = archive.read(f'prs/{label}/message.md').decode()
            trailer = 'Co-authored-by: UnityChip verfication AI-Agent<unitychip@bosc.ac.cn>'
            assert message.endswith('\n\n' + trailer + '\n') and message.count(trailer) == 1
            assert subprocess.check_output(['git', 'interpret-trailers', '--parse'], input=message, text=True) == trailer + '\n'
            assert 'run_0' not in message and 'regeneration: passed' not in message
            for item in ('changes.patch', 'message.md'):
                name = f'prs/{label}/{item}'
                assert f']({name})' in report and archive.read(name) == (root / name).read_bytes()
            subprocess.run(['git', '-C', str(destination), 'apply', '-'], input=archive.read(f'prs/{label}/changes.patch'), check=True)
            if label == 'PR-01':
                assert (destination / 'generator.py').read_bytes() == b'current\nunchecked\n'
        assert (destination / 'generator.py').read_bytes() == (checkout / 'generator.py').read_bytes()
        assert not (destination / 'gone.S').exists()
        assert archive.read('prs/PR-02/message.md').decode().split('\n\n') == [
            'testgen: Check generated values', VALUE_BODY['problem'], f'Cause: {VALUE_BODY["cause"]}',
            '- Read the emitted value.\n- Compare it with the expected value.\n- Report mismatches.',
            f'Scope: {VALUE_BODY["impact"]}\nReproduce: `make spike EXTENSIONS=H`', f'Conflicts: {VALUE_BODY["conflicts"]}', trailer + '\n']
        assert not any(name.endswith(('stale.patch', 'gone.S', '.dat', '.elf', '.zip')) for name in members)
        assert b'gone.S' in archive.read('README.md')
        sums = archive.read('SHA256SUMS').decode().splitlines()
        assert set(sums) == {f'{hashlib.sha256(archive.read(name)).hexdigest()}  {name}'
                             for name in members - {'SHA256SUMS'}}
    ok, result = checker.do_check(is_complete=True)
    assert ok, result
    assert package.read_bytes() == snapshot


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
    (base / 'pr-series/PR-01.patch').write_bytes(FIRST.replace(b'@@ -1 +0,0 @@\n-old\n', deletion))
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
    prepare = ACT4ReviewPackageChecker('H', 'runs/assets', phase='prepare').set_workspace(checker.workspace)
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
    partial = base / 'pr-series/PR-01.patch'
    partial.unlink()
    plan_path = base / 'pr-series/plan.yaml'
    plan = yaml.safe_load(plan_path.read_bytes())
    del plan['prs'][0]['body']['conflicts']
    plan_path.write_text(yaml.safe_dump(plan))
    tool = ACT4DeliveryPreflight(workspace=checker.workspace, output='runs/assets', suite='H', privileged=privileged)
    before = (root / 'final.md').read_bytes()
    result = tool.invoke({})
    paths = [issue['artifact'] for issue in result['issues']]
    assert not result['ready_for_check'] and 'final.md' in paths and 'intermediate/H/pr-series/PR-01.patch' in paths
    assert any(item['artifact'].endswith('pr-series/plan.yaml') and 'PR-01' in item['next_action'] and 'conflicts' in item['next_action']
               for item in result['issues'])
    assert ('intermediate/H/reports/H_ai_review.yaml' in paths) is privileged
    assert 'final.md' in result['hash_after_render'] and any(item['path'] == 'prs/PR-02/changes.patch' for item in result['generated_by_check'])
    assert (root / 'final.md').read_bytes() == before and not partial.exists()


@pytest.mark.parametrize('dependency_only', [False, True])
def test_review_package_empty_contribution(inputs, dependency_only):
    """A genuine no-change review does not require sources or invent a patch."""
    root, base, _, checker = inputs
    accepted = base / 'review/final-accepted.json'
    data = json.loads(accepted.read_bytes())
    accepted.write_text(json.dumps({**data, 'changed_paths': [], 'patch_sha256': hashlib.sha256(b'').hexdigest()}))
    (root / 'changes.patch').write_bytes(b'')
    (base / 'pr-series/plan.yaml').unlink()
    prepared = ACT4ReviewPackageChecker('H', 'runs/assets', phase='prepare').set_workspace(checker.workspace)
    assert prepared.do_check()[0]
    if not dependency_only:
        (base / 'asset-validation/receipt.json').write_text('{"evidence":{}}')
    ok, result = checker.do_check(is_complete=True)
    assert ok, result
    with zipfile.ZipFile(result['archive']) as archive:
        assert archive.read('changes.patch') == b''
        assert not any(name.startswith(('prs/', 'sources/')) for name in archive.namelist())
        assert ('dependency-patches/model.patch' in archive.namelist()) == dependency_only
        assert b'no upstream PR' in archive.read('final.md')
        assert b'no attribution choice is needed' in archive.read('final.md')


@pytest.mark.parametrize('problem', ['source', 'patch', 'dependency', 'deletion', 'report', 'symlink', 'traversal', 'draft', 'message', 'index'])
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
        expected = '../outside'
    else:
        path = {'source': checkout / 'generator.py', 'patch': root / 'changes.patch',
                'dependency': root / 'dependency-patches/model.patch', 'deletion': checkout / 'gone.S',
                'report': root / 'final.md', 'index': root / 'final.md', 'symlink': base / 'environment/summary.md',
                'draft': root / 'prs/PR-01/changes.patch', 'message': root / 'prs/PR-02/message.md'}[problem]
        expected = path.name
        if problem == 'report':
            path.unlink()
        elif problem == 'index':
            path.write_text(path.read_text().replace('run_0: unverified', 'run_0: passed'))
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
    ('missing_plan', 'plan.yaml'), ('unknown_job', 'checks'), ('unrelated_path', 'source_changes'),
    ('bad_base', 'PR-01'), ('empty_pr', 'empty patch'), ('temporary_edit', 'temporary edit'),
    ('incomplete', 'remaining differences'), ('missing_finding', 'remaining fixed source findings'),
    ('wrong_members', 'expected'), ('no_message', 'body must map'), ('markers', 'marker'),
    ('repeated_credit', 'remove trailers'), ('duplicate_claim', 'title repeats PR-01'),
])
def test_bad_pr_plans_cannot_replace_a_verified_handoff(inputs, problem, expected):
    """Reject unsupported scopes, fabricated evidence and non-equivalent splits before replacing reviewed output."""
    root, base, _, checker = inputs
    assert checker.do_check()[0]
    plan_path = base / 'pr-series/plan.yaml'
    plan = yaml.safe_load(plan_path.read_bytes())
    first, last = plan['prs']
    part = plan_path.parent / 'PR-01.patch'
    if problem == 'unknown_job':
        first['checks'] = ['invented_ci']
    elif problem == 'unrelated_path':
        first['issue'] = 'I2'
    elif problem == 'bad_base':
        part.write_bytes(FIRST.replace(b'-old\n', b'-no such line\n'))
    elif problem == 'empty_pr':
        first.pop('partial')
    elif problem == 'temporary_edit':
        part.write_bytes(FIRST.replace(b'+current\n', b'+not reviewed\n'))
    elif problem == 'incomplete':
        plan['prs'].pop()
    elif problem == 'missing_finding':
        accepted = base / 'review/final-accepted.json'
        data = json.loads(accepted.read_bytes())
        data['findings'].append({**data['findings'][0], 'id': 'F2'})
        data['source_changes'].append({'issues': ['F2'], 'paths': ['generator.py'], 'action': 'Fix one more issue'})
        accepted.write_text(json.dumps(data))
    elif problem == 'wrong_members':
        first['paths'] = ['generator.py']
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
    prepared = ACT4ReviewPackageChecker('H', 'runs/assets', phase='prepare').set_workspace(checker.workspace)
    ok, error = prepared.do_check()
    assert not ok and expected in error['error'] and error['next_action'], error
    assert [path.read_bytes() for path in files] == original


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
    plan.write_text(yaml.safe_dump({'prs': [{**entry, 'paths': paths, 'partial': False}]}))
    prepared = ACT4ReviewPackageChecker('H', 'runs/assets', phase='prepare').set_workspace(checker.workspace)
    assert prepared.do_check()[0]
    assert not (root / 'prs/PR-02').exists()
    destination = checkout.parent / 'apply-one'
    shutil.copytree(checkout.parent / 'act4-inputs', destination)
    subprocess.run(['git', 'init', '-q', str(destination)], check=True)
    subprocess.run(['git', '-C', str(destination), 'apply', str(root / 'prs/PR-01/changes.patch')], check=True)
    assert (destination / 'new.S').read_text() == 'new\n'
    assert (destination / 'generator.py').stat().st_mode & 0o100


@pytest.mark.parametrize('same_cause', [True, False])
def test_corroborated_single_root_can_cover_related_findings(inputs, same_cause):
    """Allow one fix for duplicate manifestations, not unrelated defects in a shared file."""
    root, base, _, checker = inputs
    accepted = base / 'review/final-accepted.json'
    data = json.loads(accepted.read_bytes())
    data['findings'][0]['root_cause_key'] = 'old-input'
    data['findings'].append({**data['findings'][0], 'id': 'F2', 'root_cause_key': 'old-input' if same_cause else 'other'})
    data['source_changes'].append({'issues': ['F2'], 'paths': ['generator.py'], 'action': 'Remove stale input'})
    accepted.write_text(json.dumps(data))
    plan_path = base / 'pr-series/plan.yaml'
    plan = yaml.safe_load(plan_path.read_bytes())
    plan['prs'][0]['related'] = ['F2']
    plan_path.write_text(yaml.safe_dump(plan))
    prepare = ACT4ReviewPackageChecker('H', 'runs/assets', phase='prepare').set_workspace(checker.workspace)
    ok, detail = prepare.do_check()
    assert ok == same_cause, detail
    if same_cause:
        assert 'review-results/final.md#finding-F2' in (root / 'final.md').read_text()
    else:
        assert 'root_cause_key' in detail['error']


def test_feature_only_generation_cannot_hide_an_independent_requirement(inputs):
    """Planned additions can share files, but one broad PR cannot absorb independent accepted changes."""
    _, base, _, checker = inputs
    accepted = base / 'review/final-accepted.json'
    data = json.loads(accepted.read_bytes())
    data['findings'] = []
    data['source_changes'][0]['issues'] = ['I1']
    accepted.write_text(json.dumps(data))
    design = base / 'review/isa-plan-accepted.json'
    data = json.loads(design.read_bytes())
    data['plan']['requirements'].append({'id': 'I1', 'requirement': 'Use the current input source'})
    design.write_text(json.dumps(data))
    plan_path = base / 'pr-series/plan.yaml'
    plan = yaml.safe_load(plan_path.read_bytes())
    plan['prs'][0]['issue'] = 'I1'
    plan_path.write_text(yaml.safe_dump(plan))
    prepare = ACT4ReviewPackageChecker('H', 'runs/assets', phase='prepare').set_workspace(checker.workspace)
    assert prepare.do_check()[0]
    first = plan['prs'][0]
    plan_path.write_text(yaml.safe_dump({'prs': [{**first, 'partial': False}]}))
    ok, detail = prepare.do_check()
    assert not ok and 'I2' in detail['error']
