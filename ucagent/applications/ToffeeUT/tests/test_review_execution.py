"""Isolated review execution regressions; synthetic native metadata is not hardware proof."""

import json
from pathlib import Path
import shutil

import pytest

from toffee_ut import review_execution as review
from toffee_ut.case_pack import review_note_title
from toffee_ut.paths import digest, source_identity, write_json
from toffee_ut.project import inspect_inputs
from toffee_ut.runner import _signature, runtime_info


NODE = 'testbenches/block/tests/test_contract.py::test_value[case::one]'
RTL = 'ut_project/rtl/Block.sv'
SEED = 37


@pytest.fixture
def workspace(project):
    """Create the signed layout emitted by intake, including two names for the same RTL."""
    base = project / 'baseline'
    base.mkdir()
    for name in ('ut_project', 'inputs'):
        (project / name).rename(base / name)
    root = base / 'ut_project'
    reader = (root / 'docs/bugs/issue_template.md').read_text().split('\n## 机器关联', 1)[0]
    rtl = base / RTL
    rtl.parent.mkdir(exist_ok=True)
    rtl.write_text('// original\n')
    (root / NODE.partition('::')[0]).write_text('''import pytest
from pathlib import Path
@pytest.mark.parametrize('i', [1], ids=['case::one'])
def test_value(i, tmp_path):
    import ut_project
    assert Path(ut_project.__file__).resolve().parent == Path(__file__).resolve().parents[3]
    (tmp_path / 'observation.txt').write_text(str(i))
    assert i == 2, 'original comparison: 1 != 2'
def test_other():
    raise AssertionError('never selected')
''')
    write_json(root / 'results/input_inventory.json', inspect_inputs(
        base, 'Block', documents=['inputs/interface.md'], rtl_dirs=[RTL, 'inputs/Block.sv']))
    package = root / 'dut/Block'
    package.mkdir(parents=True)
    (package / '__init__.py').write_text('"""Synthetic wrapper asset."""\n')
    (package / 'native.so').write_bytes(b'baseline fixture bytes')
    extra = ['inputs/interface.md']
    identity = source_identity(root, base, extra)
    # As in intake, only the signed manifest is copied; no project README,
    # VCS files, caches, private signing keys or previous output is imported.
    for side in ('candidate', 'baseline'):
        dest = project / side
        source_files = {k.removeprefix('workspace:') if k.startswith('workspace:') else 'ut_project/' + k for k in identity}
        if side == 'candidate':
            for n in source_files:
                if n.startswith('ut_project/dut/'):
                    continue
                target = dest / n
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(base / n, target)
        else:
            for path in base.rglob('*'):
                if path.is_file() and path.relative_to(base).as_posix() not in source_files:
                    path.unlink()
    report = project / 'handoff/original/BUG-001-CASE-001-test/report.md'
    report.parent.mkdir(parents=True)
    report.write_text(reader)
    origin_log = report.with_name('original.log')
    origin_log.write_text(f'nodeid: {NODE}\nstatus: FAIL\n')
    maintained = project / 'ut_project/docs/bugs/open' / report.parent.name
    maintained.mkdir(parents=True)
    for path in (report, origin_log):
        shutil.copyfile(path, maintained / path.name)
    plan = {'schema_version': 2, 'dut': 'Block', 'project': 'ut_project', 'mode': 'fix', 'seed': SEED,
             'original_run': 'results/original', 'original_signature': 'fixture-origin',
             'reports': {NODE: digest(maintained / 'report.md')},
             'source_identity': identity, 'extra_inputs': extra,
             'independent_sources': {name: identity[f'workspace:{name}'] for name in extra},
            'line_coverage_required': False, 'handoff_files': {p.relative_to(project).as_posix(): digest(p) for p in (report, origin_log)},
            'rtl_inputs': {RTL: digest(rtl)},
            'nodes': {NODE: {'case':report.parent.name, 'status': 'FAIL', 'phase': 'call', 'selftest': False, 'native_bound': True,
                             'declared_native_seed': SEED, 'failure': 'original comparison: 1 != 2'}},
            'recipe': {'source_file': RTL, 'top': 'Block', 'filelist': [], 'include_dirs': [],
                       'rtl_defines': [], 'timing': False, 'jobs': 2}}
    plan['signature'] = _signature(project, plan, create=True)
    write_json(project / 'review-plan.json', plan)
    return project


def test_real_partial_reproduction_and_stale_evidence(workspace, monkeypatch):
    """Run real pytest with the exact parametrized selection despite a conflicting import root."""
    outside = workspace / 'ambient'
    (outside / 'ut_project').mkdir(parents=True)
    (outside / 'ut_project/__init__.py').write_text('raise RuntimeError("wrong project")\n')
    monkeypatch.setenv('PYTHONPATH', str(outside))
    result = review.execute_review(workspace, 'reproduce')
    assert result == review.verify_execution(workspace, 'reproduce')
    assert result['statuses'] == {NODE: 'FAIL'} and 'original comparison: 1 != 2' in result['failures'][NODE]
    assert not result['native_bound'][NODE] and result['seed'] == SEED
    with pytest.raises(ValueError, match='native DUT call FAIL'):
        review.execute_review(workspace, 'fix')
    path = workspace / result['run'] / 'cases.json'
    path.write_bytes(path.read_bytes() + b' ')
    with pytest.raises(ValueError, match='artifact changed'):
        review.verify_execution(workspace, 'reproduce')


@pytest.fixture
def synthetic(workspace, monkeypatch):
    """Run the real receipt producers/auditors around a controlled compiler and pytest-record fixture."""
    opts = {'status': 'PASS'}

    def compile_inputs(command, cwd, *args):
        """Emit deterministic stand-in bytes without running or simulating any RTL."""
        out = Path(command[command.index('--tdir') + 1])
        assert not out.exists()
        assert not (cwd / 'results/latest.json').exists() and not (cwd.parent / '.ucagent').exists()
        out.mkdir()
        (out / '__init__.py').write_text('"""Synthetic rebuilt wrapper asset."""\n')
        (out / 'native.so').write_bytes(Path(command[2]).read_bytes())
        return 0, ''

    def record(work, plan, attempt, expected, *args):
        """Synthesize the documented raw run protocol and let the actual archive validator recheck it."""
        root = work / 'ut_project'
        status = 'FAIL' if work.name == 'baseline' else opts['status']
        if opts.get('bad_seed'):
            seed = SEED + 1
        else:
            seed = SEED
        package = root / 'dut/Block'
        native = {'class': 'DUTBlock', 'source': str(package / '__init__.py')}
        phase = {'setup': {'outcome': 'passed'}, 'teardown': {'outcome': 'passed'},
                 'call': {'outcome': {'PASS': 'passed', 'FAIL': 'failed', 'SKIP': 'skipped'}[status]}}
        if status == 'FAIL':
            phase['call']['failure'] = opts.get('first_error', 'original comparison: 1 != 2')
        ident = opts.get('node', NODE)
        run = 'results/run-' + attempt.name
        directory = root / run
        directory.mkdir(parents=True)
        rc = int(status == 'FAIL')
        cases = {'cases': {ident: {'status': status, 'phases': phase, 'native_duts': [] if opts.get('unbound') else [native],
                                   'selftest': opts.get('selftest', False), 'declared_native_seed': seed}},
                 'collection': [ident], 'errors': [], 'deselected': [], 'collect_only': False, 'counts': {status: 1},
                 'exitstatus': rc, 'rootdir': str(root), 'requested_seed': SEED}
        dat = directory / 'native.dat'
        dat.write_bytes(b'unit protocol evidence only')
        build_files = {str(p): digest(p) for p in package.iterdir() if not (opts.get('omit_so') and p.suffix == '.so')}
        manifest = {'state': 'committed', 'coverage_complete': True, 'tests': {status: 1}, 'pytest_exitstatus': rc,
                    'artifacts': [{'kind': 'native', 'path': str(dat), 'sha256': digest(dat),
                                   'build': {'name': 'DUTBlock', 'files': build_files}}]}
        write_json(directory / 'cases.json', cases)
        write_json(directory / 'manifest.json', manifest)
        data = {'files': {p.name: digest(p) for p in directory.iterdir()}, 'source_before': expected, 'source_after': expected,
                'extra_inputs': plan['extra_inputs'], 'dut': 'Block', 'returncode': rc, 'seed': SEED, 'runtime': runtime_info(),
                'run': run, 'selection': {'targets': [NODE], 'keyword': '', 'markers': ''},
                'full_selection': False, 'line_coverage_required': False, 'waveforms': {}}
        data['signature'] = _signature(work, data, create=True)
        write_json(directory / 'receipt.json', data)
        return run

    monkeypatch.setattr('toffee_ut.build.shutil.which', lambda _: '/controlled/picker')
    monkeypatch.setattr('toffee_ut.build.execute', compile_inputs)
    monkeypatch.setattr(review, '_run', record)
    baseline = review.execute_review(workspace, 'reproduce')
    assert baseline['native_bound'][NODE] and baseline['statuses'] == {NODE: 'FAIL'}
    (workspace / 'candidate' / RTL).write_text('// edited\n')
    return opts


def test_retries_keep_exact_patch_build_and_failure(workspace, synthetic):
    """Each attempt is fresh; both failed and passing targeted runs remain inspectable."""
    synthetic['status'] = 'FAIL'
    failed = review.execute_review(workspace, 'fix')
    assert not failed['targeted_pass'] and failed['statuses'] == {NODE: 'FAIL'}
    assert 'original comparison' in failed['failures'][NODE]
    synthetic['status'] = 'PASS'
    candidate = workspace / 'candidate' / RTL
    candidate.write_text('// revised')
    passed = review.execute_review(workspace, 'fix')
    assert passed['targeted_pass'] and passed == review.verify_execution(workspace, 'fix')
    assert passed['changed_rtl'] == {RTL: digest(candidate)}
    assert '+// revised\n\\ No newline at end of file' in (workspace / passed['patch']).read_text()
    assert passed['run'] != failed['run'] and (workspace / failed['run'] / 'receipt.json').exists()
    assert not (workspace / 'candidate/ut_project/dut/Block').exists()
    candidate.write_text('// revised again')
    with pytest.raises(ValueError, match='stale'):
        review.verify_execution(workspace, 'fix')
    with pytest.raises(ValueError, match='cancelled'):
        review.execute_review(workspace, 'fix', cancelled=lambda: True)
    candidate.write_text('// revised')
    with pytest.raises(ValueError, match='No verified fix'):
        review.verify_execution(workspace, 'fix')


def test_followup_tool_can_only_rebuild_verified_candidate_rtl(workspace, synthetic, monkeypatch, contract_writer):
    """Drive the tool against controlled native receipts, checking edit scope and reuse of old-DUT replay."""
    from toffee_ut import case_followup
    from toffee_ut.review_intake import case_directory, load_review
    from ucagent.util.config import Config

    plan = load_review(workspace)
    replay = review.verify_execution(workspace, 'reproduce')
    source = f'docs/bugs/open/{plan["nodes"][NODE]["case"]}/report.md'
    maintained = workspace / 'ut_project' / source
    original_report = maintained.read_bytes()
    monkeypatch.setattr(case_followup, '_cases', lambda *a: ({'signature': plan['original_signature'], 'run': plan['original_run']},
                                                           {NODE: {'path': source, 'report_sha256': digest(maintained)}}))
    monkeypatch.setattr(case_followup, '_review_root', lambda *a: workspace)
    cfg = Config({'runtime_options': {'ut_case_followup': 'fix'}, 'write_dirs': ['ut_project']})
    tool = case_followup.ReviewUTCase(workspace=str(workspace), project='ut_project', dut='Block', cfg=cfg)
    args = {'action': 'edit_rtl', 'nodeid': NODE, 'source': RTL, 'old': '// edited', 'new': '// managed edit'}
    assert not tool.invoke(args)['ok']
    folder = workspace / case_directory(plan, NODE)
    contract_writer(folder / 'reproduce.md', {'kind': 'review_decision', 'replay_run': replay['run'], 'cases': {NODE: {
        'verdict': 'rtl', 'same_failure': True, 'first_mismatch': 'Controlled witness', 'stimulus': 'Same control',
        'oracle': 'Same model', 'sampling': 'Call', 'next_action': 'Try a patch',
        'refs': ['baseline/ut_project/' + NODE.partition('::')[0]]}}})
    note = folder / 'reproduce.md'
    title = '# BUG-001-CASE-001 Block 问题复核记录'
    correct = note.read_text().replace('# Contract', title, 1).replace(
        '```yaml', 'Observed the original assertion.\n\n```yaml', 1)
    note.unlink()
    format_args = {'action': 'check_format', 'nodeid': NODE, 'document': 'reproduce', 'markdown': correct}
    checked = tool.invoke(format_args)
    assert checked['title'] == title and workspace / checked['path'] == maintained.with_name('reproduce.md')
    assert not note.exists()
    wrong_case = correct.replace('CASE-001', 'CASE-999', 1)
    rejected = tool.invoke({**format_args, 'markdown': wrong_case})
    assert rejected['error_code'] == 'UT_REVIEW_FORMAT' and title in rejected['error']
    record_args = {'action': 'record_reproduction', 'nodeid': NODE, 'markdown': wrong_case}
    rejected = tool.invoke(record_args)
    assert not rejected['ok'] and title in rejected['error']
    assert not note.exists()
    assert tool.invoke({**record_args, 'markdown': correct})['ok']
    synthetic['first_error'] = 'different comparison: 3 != 2'
    bad = review.execute_review(workspace, 'reproduce')
    note.write_text(correct.replace(replay['run'], bad['run']))
    rejected = tool.invoke(args)
    assert not rejected['ok'] and '首个诊断' in rejected['error'], rejected
    del synthetic['first_error']
    new_replay = review.execute_review(workspace, 'reproduce')
    note.write_text(correct.replace(replay['run'], new_replay['run']))
    replay = new_replay
    accepted = tool.invoke({'action': 'publish_reproduction', 'nodeid': NODE})
    assert accepted['ok'] and accepted['outcome'] == 'reproduction_only', accepted
    assert not (maintained.parent / 'fix.md').exists()
    shutil.rmtree(workspace / replay['run'])
    with pytest.raises((ValueError, OSError)):
        review.verify_execution(workspace, 'reproduce')
    assert tool.invoke({'action': 'reproduce', 'nodeid': NODE})['reused']
    assert not tool.invoke({**args, 'source': 'ut_project/conftest.py'})['ok']
    assert tool.invoke(args)['ok']
    assert '// managed edit' not in (workspace / 'baseline' / RTL).read_text()
    result = tool.invoke({'action': 'fix', 'nodeid': NODE})
    assert result['targeted_pass'] and result['statuses'] == {NODE: 'PASS'}, result
    assert '+// managed edit' in (workspace / result['patch']).read_text()
    assert replay['run'].endswith(tool.invoke({'action': 'reproduce', 'nodeid': NODE})['run'])
    public = maintained.parent
    patch = (workspace / result['patch']).read_text()
    title = review_note_title(maintained, 'Block', 'fix')
    markdown = (f'\n{title}\n\n[Baseline](reproduce.log) · [Candidate](fix.log)\n\n```diff\n' + patch
                 + '```\n\n```yaml\nkind: review_result\nexpected: comparison agrees with independent oracle\n'
                   'scope: exact selected node only\n```\n')
    args = {'action': 'check_format', 'nodeid': NODE, 'document': 'fix'}
    assert tool.invoke({**args, 'markdown': markdown})['title'] == title
    assert not tool.invoke({**args, 'markdown': markdown.replace(title, '# Wrong title')})['ok']
    assert tool.invoke({'action': 'record_fix', 'nodeid': NODE, 'markdown': markdown})['ok']
    published = tool.invoke({'action': 'publish', 'nodeid': NODE})
    assert published['ok'] and published['outcome'] == 'targeted_pass', published
    assert workspace / published['delivery'] == public and not (workspace / 'ut_project/docs/case-packs').exists()
    assert maintained.read_bytes() == original_report
    assert {p.name for p in public.iterdir()} == {'report.md', 'original.log', 'reproduce.md', 'reproduce.log',
                                                'fix.md', 'fix.log', 'candidate.diff'}
    assert '+// managed edit' in (public / 'fix.md').read_text()
    assert (public / 'candidate.diff').read_bytes() == (workspace / result['patch']).read_bytes()
    assert 'status: PASS' in (public / 'fix.log').read_text()
    assert 'status: FAIL' in (public / 'reproduce.log').read_text()
    shutil.rmtree(workspace / 'attempts')
    assert case_followup.ToffeeUTFollowupChecker('ut_project', 'Block', cfg).set_workspace(str(workspace)).do_check()[0]
    assert tool.invoke({'action': 'publish', 'nodeid': NODE}) == published


@pytest.mark.parametrize('fault', ['omit_so', 'unbound', 'bad_seed', 'selftest', 'skip', 'wrong_node'])
def test_no_credit_for_uncomparable_result(workspace, synthetic, fault):
    """Being signed or exiting zero is not evidence for this node, stage, seed and native build."""
    synthetic.update({'skip': {'status': 'SKIP'}, 'wrong_node': {'node': NODE.replace('case::one', 'other')}}.get(fault, {fault: True}))
    with pytest.raises(ValueError, match='native DUT call|selftest role|original selection'):
        review.execute_review(workspace, 'fix')
    with pytest.raises(ValueError, match='No verified fix'):
        review.verify_execution(workspace, 'fix')


@pytest.mark.parametrize('target', [NODE.partition('::')[0], 'pytest.ini', 'docs/spec/design/Block.md', 'added.py',
                                    'results/old/latest.json', 'dut/Block/__init__.py'])
def test_candidate_input_edits_block_before_compilation(workspace, synthetic, target):
    """The only editable input is original allowlisted RTL, even outside the runner's fingerprint."""
    path = workspace / 'candidate/ut_project' / target
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('replacement')
    with pytest.raises(ValueError, match='review input'):
        review.execute_review(workspace, 'fix')
    assert not list((workspace / 'attempts').glob('fix-*/work'))


def test_rejects_unsafe_links_and_new_include_closure(workspace, synthetic):
    """Rejected candidate inputs are never followed/copied and new dependencies are not allowed."""
    candidate = workspace / 'candidate' / RTL
    original = workspace / 'baseline' / RTL
    candidate.unlink()
    candidate.symlink_to(original)
    with pytest.raises(ValueError, match='link|escapes'):
        review.execute_review(workspace, 'fix')
    candidate.unlink()
    candidate.hardlink_to(original)
    with pytest.raises(ValueError, match='link'):
        review.execute_review(workspace, 'fix')
    candidate.unlink()
    candidate.write_text('`include "../inputs/Block.sv"\n')
    with pytest.raises(ValueError, match='closure'):
        review.execute_review(workspace, 'fix')
    assert original.read_text() == '// original\n'


@pytest.mark.parametrize('target', ['patch', 'native', 'build', 'private', 'baseline'])
def test_artifact_tampering_invalidates_execution(workspace, synthetic, target):
    """Recheck live input/output, native/build receipt, computed diff and private signature."""
    result = review.execute_review(workspace, 'fix')
    run = workspace / result['run']
    root = run.parents[1]
    path = {'patch': workspace / result['patch'], 'native': root / 'dut/Block/native.so',
            'build': root / result['build_receipt']['path'], 'baseline': workspace / 'baseline' / RTL,
            'private': next((workspace / '.ucagent/review-executions').glob('fix-*.json'))}[target]
    if target == 'private':
        data = json.loads(path.read_bytes())
        data['summary']['statuses'][NODE] = 'FAIL'
        write_json(path, data)
    else:
        path.write_bytes(path.read_bytes() + b' ')
    with pytest.raises(ValueError):
        review.verify_execution(workspace, 'fix')
