"""Isolated review execution regressions; synthetic native metadata is not hardware proof."""

import json
import fcntl
from pathlib import Path
import shutil

import pytest
import yaml

from toffee_ut.failure_review import replay_and_rebuild as review
from toffee_ut.failure_review.report_documents import review_note_title
from toffee_ut.workspace.paths import digest, file_revision, source_identity, write_json
from toffee_ut.workspace.project_setup import inspect_inputs
from toffee_ut.simulation.pytest_runner import runtime_info


NODE = 'testbenches/block/tests/test_contract.py::test_value[case::one]'
RTL = 'ut_project/rtl/Block.sv'
SEED = 37


@pytest.mark.parametrize('backend', ['gsim', 'uvs', 'vcs', 'verilator'])
def test_native_review_binds_vendor_metadata_and_simulator(tmp_path, backend):
    """Only the selected package and backend may supply per-node native credit."""
    assets = {'__init__.py': 'wrapper', 'native.so': 'binary', 'ports.xscfg': 'ports'}
    source = str(tmp_path / '__init__.py')
    files = {str(tmp_path / name): sha for name, sha in assets.items() if backend != 'verilator' or name != 'ports.xscfg'}
    build = {'name': 'DUTBlock', 'simulator': backend, 'files': files}
    identity = {'class': 'DUTBlock', 'source': source, 'simulator': backend}
    args = dict(class_name='DUTBlock', source=source, assets=assets)
    assert review.native_binding([identity], [build], **args)
    other = 'gsim' if backend != 'gsim' else 'uvs'
    assert not review.native_binding([{**identity, 'simulator': other}], [build], **args)
    assert not review.native_binding([{**identity, 'source': '/other/__init__.py'}], [build], **args)
    files[str(tmp_path / 'ports.xscfg')] = 'changed'
    assert not review.native_binding([identity], [build], **args)


@pytest.fixture
def workspace(project, request, contract_writer):
    """Create the hashed layout emitted by intake, including two names for the same RTL."""
    base = project / 'baseline'
    base.mkdir()
    for name in ('ut_project', 'inputs'):
        (project / name).rename(base / name)
    root = base / 'ut_project'
    with_lemma = getattr(request, 'param', 'fc') == 'lemma'
    if with_lemma:
        from toffee_ut.lemmas import lemma_catalog
        from toffee_ut.workspace.specifications import read_spec

        design_path, plan_path = (root / f'docs/spec/{kind}/Block.md' for kind in ('design', 'verification'))
        design = read_spec(design_path, 'design')
        verification = read_spec(plan_path, 'verification')
        key = 'L-HS-EXACT-01'
        card = lemma_catalog()[key]
        design['lemma_dispositions'] = [{'id': key, 'status': 'APPLIES', 'targets': ['Block'],
                                         'evidence': 'Each accepted identity must be delivered once'}]
        verification['checkpoints'] = design.pop('checkpoints')
        verification['checkpoints'][0].update(lemma=key, target='Block')
        contract_writer(design_path, design)
        contract_writer(plan_path, verification)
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
    # As in intake, only recorded inputs are copied; no project README,
    # VCS files, caches or previous output is imported.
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
    origin_log.write_text(f'run: results/original\nnodeid: {NODE}\nseed: {SEED}\nstatus: FAIL\n\n'
                          '[setup] passed\n\n[call] failed\noriginal comparison: 1 != 2\n\n[teardown] passed\n')
    maintained = project / 'ut_project/docs/bugs/open' / report.parent.name
    maintained.mkdir(parents=True)
    for path in (report, origin_log):
        shutil.copyfile(path, maintained / path.name)
    plan = {'schema_version': 3, 'dut': 'Block', 'project': 'ut_project', 'mode': 'fix', 'seed': SEED,
             'original_run': 'results/original',
             'reports': {NODE: digest(maintained / 'report.md')},
             'source_identity': identity, 'extra_inputs': extra,
              'independent_sources': {name: identity[f'workspace:{name}'] for name in extra},
              'confirmed_requirements': {'R1': 'inputs/interface.md'},
            'line_coverage_required': False, 'handoff_files': {p.relative_to(project).as_posix(): digest(p) for p in (report, origin_log)},
            'rtl_inputs': {RTL: digest(rtl)},
            'nodes': {NODE: {'case':report.parent.name, 'status': 'FAIL', 'phase': 'call', 'selftest': False, 'native_bound': True,
                             'native_duts': [{'class': 'DUTBlock', 'source': str(package / '__init__.py'), 'simulator': 'verilator'}],
                             'phases': {'setup': {'outcome': 'passed'}, 'teardown': {'outcome': 'passed'},
                                        'call': {'outcome': 'failed', 'failure': 'original comparison: 1 != 2'}},
                             'declared_native_seed': SEED, 'failure': 'original comparison: 1 != 2'}},
            'recipe': {'source_file': RTL, 'top': 'Block', 'filelist': [], 'include_dirs': [],
                       'rtl_defines': [], 'timing': False, 'jobs': 2}}
    if with_lemma:
        plan['lemma_cards'] = {key: card}
        plan['nodes'][NODE]['rtl_lemma'] = {'checkpoint': 'C1', 'target': 'Block', 'lemma': key, 'cells': ['M1'],
                                           'source': 'docs/spec/verification/Block.md', 'card_sha256': card['sha256'],
                                           **{k: card[k] for k in ('pack', 'pack_version', 'version')}}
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
    with pytest.raises(ValueError, match='DUT call FAIL'):
        review.execute_review(workspace, 'fix')
    path = workspace / result['run'] / 'cases.json'
    path.write_bytes(path.read_bytes() + b' ')
    with pytest.raises(ValueError, match='已改动或缺失'):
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
        if 'lemma_cards' in plan:
            phase['call']['comparisons'] = {opts.get('cell', 'M1'): status}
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
                                   'build': {'name': 'DUTBlock', 'build_id': 'fixture', 'files': build_files}}]}
        waves = {}
        if work.name == 'baseline':
            wave = directory / 'sample.vcd'
            wave.write_text('$timescale 1ns $end\n$scope module TOP $end\n$var wire 1 ! clk $end\n'
                            '$var wire 1 " valid $end\n$var wire 2 # data $end\n$upscope $end\n'
                            '$enddefinitions $end\n#0\n0!\n0"\nb00 #\n#5\n1!\n1"\nb01 #\n#10\n0!\n')
            relative = wave.relative_to(root).as_posix()
            cases['cases'][ident]['waveforms'] = [{'native_dut': native, 'path': relative}]
            waves[relative] = list(file_revision(wave))
        write_json(directory / 'cases.json', cases)
        write_json(directory / 'manifest.json', manifest)
        data = {'schema_version': 3, 'files': {p.name: digest(p) for p in directory.iterdir()},
                'source_before': expected, 'source_after': expected,
                'extra_inputs': plan['extra_inputs'], 'dut': 'Block', 'returncode': rc, 'seed': SEED, 'runtime': runtime_info(),
                'run': run, 'selection': {'targets': [NODE], 'keyword': opts.get('keyword', ''), 'markers': ''},
                'full_selection': False, 'line_coverage_required': False, 'waveforms': waves}
        if 'lemma_cards' in plan:
            data['lemma_cards'] = plan['lemma_cards']
        write_json(directory / 'receipt.json', data)
        write_json(attempt / 'response.json', {'ok': True, 'run': run})
        return run

    monkeypatch.setattr('toffee_ut.simulation.dut_build.shutil.which', lambda _: '/controlled/picker')
    monkeypatch.setattr('toffee_ut.simulation.dut_build.execute', compile_inputs)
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
    with pytest.raises(ValueError, match='暂存的来源'):
        review.verify_execution(workspace, 'fix')
    with pytest.raises(ValueError, match='取消'):
        review.execute_review(workspace, 'fix', cancelled=lambda: True)
    candidate.write_text('// revised')
    with pytest.raises(ValueError, match='没有已核实的 fix 执行'):
        review.verify_execution(workspace, 'fix')


def test_baseline_must_be_an_actual_replay(workspace, synthetic):
    """A copied summary cannot replace the current attempt or its worker's selected archive."""
    previous = review.verify_execution(workspace, 'reproduce')
    current = review.execute_review(workspace, 'reproduce')
    with (workspace / '.ucagent/review-execution.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with pytest.raises(ValueError, match='正在进行'):
            review.execute_review(workspace, 'fix')
    attempt = Path(current['run']).name.removeprefix('run-')
    response = workspace / 'attempts' / attempt / 'response.json'
    write_json(response, {'ok': True, 'run': 'results/' + Path(previous['run']).name})
    with pytest.raises(ValueError, match='实际运行结果不一致'):
        review.execute_review(workspace, 'fix')
    with pytest.raises(ValueError, match='baseline'):
        review.execute_review(workspace, 'fix', baseline=current)
    assert not list((workspace / 'attempts').glob('fix-*'))


@pytest.mark.parametrize('field,value', [('nodes', []), ('recipe', {}), ('reports', None), ('seed', SEED + 1)])
def test_invalid_plan_points_to_repreparation(workspace, field, value):
    """Invalid shapes and a plausible but wrong seed fail against the original handoff."""
    path = workspace / 'review-plan.json'
    write_json(path, {**json.loads(path.read_bytes()), field: value})
    with pytest.raises(ValueError, match='prepare-review'):
        review.load_review(workspace)


def test_isolated_review_publishes_only_the_verified_replay_view(workspace, synthetic):
    """Isolated review links its own selected replay and rejects a retargeted or altered view."""
    from ucagent.core.tools.uctool import to_mcp_tool
    from ucagent.util.config import Config
    from ucagent.util.waveform_viewer import load_waveform_metadata
    from toffee_ut.checkers.rules.bug_review import review_publish
    from toffee_ut.tools.review_case import ReviewCase

    folder = 'handoff/original/BUG-001-CASE-001-test'
    note = folder + '/reproduce.md'
    cfg = Config({'write_dirs': [note, 'review/waveforms'], 'un_write_dirs': ['handoff', 'baseline']})
    tool = ReviewCase(workspace=str(workspace), cfg=cfg)
    assert 'replay_wave' in to_mcp_tool(tool).parameters['properties']['action']['enum']
    args = {'action': 'replay_wave', 'nodeid': NODE}
    assert not tool.invoke({**args, 'nodeid': 'other'})['ok']
    assert not tool.invoke({**args, 'wave': {'run': 'results/not-a-replay'}})['ok']
    assert tool.invoke(args)['signals']
    observed = tool.invoke({**args, 'wave': {'begin_time': 1, 'end_time': 11, 'at_time': 7,
                           'signal_groups': {'clocks': ['TOP.clk'], 'inputs': ['TOP.valid'], 'outputs': ['TOP.data']}}})
    row = {'verdict': 'verification', 'same_failure': True, 'first_mismatch': 'Observed one instead of two',
           'stimulus': 'One transfer', 'oracle': 'Check the fixture', 'sampling': 'After the valid edge',
           'refs': ['baseline/inputs/interface.md'], 'next_action': 'Inspect the comparator',
           'waveform_evidence': [{'observation_id': observed['observation_id'], 'analysis': 'One is still held.'}]}
    draft = '\n# BUG-001-CASE-001 Block 问题复核记录\n\n[Original](report.md) compared to replay.\n\n```yaml\n'
    draft += yaml.safe_dump({'kind': 'review_decision', 'cases': {NODE: row}}) + '```\n'
    save = {'action': 'record_reproduction', 'nodeid': NODE, 'markdown': draft}
    assert not ReviewCase(workspace=str(workspace), cfg=cfg).invoke(save)['ok']
    assert not (workspace / note).exists()
    result = tool.invoke(save)
    assert result['ok'] and result['path'] == note, result
    assert tool.invoke(save) == result
    url, = result['viewer_urls']
    meta = url.split('=', 1)[1]
    assert meta.endswith('/waveform-BUG-001-CASE-001-test-reproduce.vcd.json')
    _, payload = load_waveform_metadata(workspace, meta)
    assert (payload['start'], payload['end'], payload['cursor']) == ('1', '10', '7')
    text = (workspace / note).read_text()
    assert url in text and 'observation_id' not in text and 'begin_time: 1' in text
    assert review_publish(workspace)['ok']
    (workspace / note).write_text(text.replace(url, '/wave/?meta=another-case.json'))
    assert not review_publish(workspace)['ok']
    (workspace / note).write_text(text)
    (workspace / meta).with_suffix('').write_bytes(b'not the original trace')
    assert not review_publish(workspace)['ok']


@pytest.mark.parametrize('workspace', ['fc', 'lemma'], indirect=True)
def test_followup_tool_can_only_rebuild_verified_candidate_rtl(workspace, synthetic, monkeypatch, contract_writer):
    """Drive the tool against controlled native receipts, checking edit scope and reuse of old-DUT replay."""
    from toffee_ut.failure_review import project_followup as case_followup
    from toffee_ut.checkers import ToffeeUTFollowupChecker
    from toffee_ut.tools.review_ut_case import ReviewUTCase
    from toffee_ut.failure_review.review_workspace import case_directory, load_review
    from ucagent.util.config import Config

    plan = load_review(workspace)
    replay = review.verify_execution(workspace, 'reproduce')
    source = f'docs/bugs/open/{plan["nodes"][NODE]["case"]}/report.md'
    maintained = workspace / 'ut_project' / source
    original_report = maintained.read_bytes()
    original = {'seed': SEED, 'source_after': plan['source_identity'], 'run': plan['original_run']}
    row = {'path': source, 'report_sha256': digest(maintained)}
    rule = {'requirement': 'R1', 'refs': ['baseline/inputs/interface.md', 'baseline/ut_project/' + NODE.partition('::')[0]]}
    if 'lemma_cards' in plan:
        original['lemma_cards'] = plan['lemma_cards']
        row.update(checkpoint='C1', classification='rtl', rtl_lemma=plan['nodes'][NODE]['rtl_lemma'])
        rule = {'checkpoint': 'C1', 'refs': ['baseline/ut_project/docs/spec/verification/Block.md']}
    monkeypatch.setattr(case_followup, '_cases', lambda *a: (original, {NODE: row}))
    monkeypatch.setattr(case_followup, '_review_root', lambda *a: workspace)
    cfg = Config({'runtime_options': {'ut_case_followup': 'fix'}, 'write_dirs': ['ut_project']})
    tool = ReviewUTCase(workspace=str(workspace), project='ut_project', dut='Block', cfg=cfg)
    args = {'action': 'edit_rtl', 'nodeid': NODE, 'source': RTL, 'old': '// edited', 'new': '// managed edit'}
    assert not tool.invoke(args)['ok']
    folder = workspace / case_directory(plan, NODE)
    contract_writer(folder / 'reproduce.md', {'kind': 'review_decision', 'replay_run': replay['run'], 'cases': {NODE: {
        'verdict': 'rtl', 'same_failure': True, 'first_mismatch': 'Controlled witness', 'stimulus': 'Same control',
        'oracle': 'Same model', 'sampling': 'Call', 'next_action': 'Try a patch',
        **rule,
        'waveform_evidence': [{'nodeid': NODE, 'waveform': 'results/' + Path(replay['run']).name + '/sample.vcd',
                               'at_time': 5, 'signal_groups': {'clocks': ['TOP.clk'], 'inputs': ['TOP.valid'],
                                                              'outputs': ['TOP.data']},
                               'values': {'TOP.clk': '1', 'TOP.valid': '1', 'TOP.data': '01'},
                               'analysis': 'The controlled response was 1 on the valid edge, not 2.'}]}}})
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
    observed = tool.invoke({'action': 'replay_wave', 'nodeid': NODE, 'wave': {
        'signal_groups': {'clocks': ['TOP.clk'], 'inputs': ['TOP.valid'], 'outputs': ['TOP.data']},
        'begin_time': 1, 'end_time': 10, 'at_time': 5}})
    assert observed['ok'], observed
    prose, block = correct.split('```yaml\n')
    draft = yaml.safe_load(block.split('```')[0])
    draft['cases'][NODE]['waveform_evidence'] = [{'observation_id': observed['observation_id'],
                                                 'analysis': 'The replay data is 1 at the clock edge.'}]
    ref_note = prose + '```yaml\n' + yaml.safe_dump(draft) + '```\n'
    assert tool.invoke({**record_args, 'markdown': ref_note})['ok']
    assert 'observation_id' not in note.read_text() and "TOP.data: '01'" in note.read_text()
    note.write_text(correct.replace("'01'", "'10'"))
    rejected = tool.invoke({'action': 'publish_reproduction', 'nodeid': NODE})
    assert not rejected['ok'] and 'TOP.data' in rejected['error'], rejected
    assert not maintained.with_name('reproduce.md').exists()
    synthetic['first_error'] = 'different comparison: 3 != 2'
    bad = review.execute_review(workspace, 'reproduce')
    stale = tool.invoke({**record_args, 'markdown': ref_note.replace(replay['run'], bad['run'])})
    assert not stale['ok'] and 'observation_id' in stale['error'], stale
    note.write_text(correct.replace(replay['run'], bad['run']))
    rejected = tool.invoke(args)
    assert not rejected['ok'] and '首个诊断' in rejected['error'], rejected
    del synthetic['first_error']
    if 'lemma_cards' in plan:
        synthetic['cell'] = 'M2'
        other = review.execute_review(workspace, 'reproduce')
        note.write_text(correct.replace(replay['run'], other['run']))
        assert not tool.invoke(args)['ok']
        del synthetic['cell']
    new_replay = review.execute_review(workspace, 'reproduce')
    observed = tool.invoke({'action': 'replay_wave', 'nodeid': NODE, 'wave': {
        'signal_groups': {'clocks': ['TOP.clk'], 'inputs': ['TOP.valid'], 'outputs': ['TOP.data']},
        'begin_time': 1, 'end_time': 10, 'at_time': 6}})
    refreshed = ref_note.replace(replay['run'], new_replay['run']).replace(
        draft['cases'][NODE]['waveform_evidence'][0]['observation_id'], observed['observation_id'])
    assert tool.invoke({**record_args, 'markdown': refreshed})['ok']
    replay = new_replay
    accepted = tool.invoke({'action': 'publish_reproduction', 'nodeid': NODE})
    assert accepted['ok'] and accepted['outcome'] == 'reproduction_only', accepted
    assert not (maintained.parent / 'fix.md').exists()
    shutil.rmtree(workspace / replay['run'])
    from ucagent.util.waveform_viewer import load_waveform_metadata
    wave = 'waveform-BUG-001-CASE-001-test-reproduce.vcd'
    meta = maintained.with_name(wave + '.json').relative_to(workspace).as_posix()
    _, payload = load_waveform_metadata(workspace, meta)
    assert (payload['start'], payload['end'], payload['cursor']) == ('1', '9', '6')
    assert payload['signals'] == ['TOP.clk', 'TOP.valid', 'TOP.data'] and payload['test_case'] == NODE
    assert f'](/wave/?meta={meta})' in maintained.with_name('reproduce.md').read_text()
    assert '[analysis] The replay data is 1 at the clock edge.' in maintained.with_name('reproduce.log').read_text()
    with pytest.raises((ValueError, OSError)):
        review.verify_execution(workspace, 'reproduce')
    assert tool.invoke({'action': 'reproduce', 'nodeid': NODE})['reused']
    receipt = workspace / 'ut_project/results/case-reviews' / maintained.parent.name / 'reproduce.json'
    saved = receipt.read_bytes()
    if 'lemma_cards' in plan:
        proof = json.loads(saved)['execution']
        assert proof['rtl_basis']['checkpoint'] == 'C1' and proof['lemma_comparisons'][NODE] == {'M1': 'FAIL'}
    for field in ('rtl_basis', 'report_sha256', 'seed'):
        changed = json.loads(saved)
        if field == 'report_sha256':
            changed[field] = 'another report'
        else:
            del changed['execution'][field]
        write_json(receipt, changed)
        rejected = tool.invoke(args)
        assert not rejected['ok'] and 'ut_followup_cases' in rejected['next_action'], rejected
        assert '// managed edit' not in (workspace / 'candidate' / RTL).read_text()
    receipt.write_bytes(saved)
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
                   'scope: |\n  exact selected node only\n```\n')
    args = {'action': 'check_format', 'nodeid': NODE, 'document': 'fix'}
    assert tool.invoke({**args, 'markdown': markdown})['title'] == title
    assert not tool.invoke({**args, 'markdown': markdown.replace(title, '# Wrong title')})['ok']
    wrong = markdown.replace('kind: review_result', 'kind: review_result\noutcome: still_failing')
    assert not tool.invoke({'action': 'record_fix', 'nodeid': NODE, 'markdown': wrong})['ok']
    assert tool.invoke({'action': 'record_fix', 'nodeid': NODE, 'markdown': markdown})['ok']
    published = tool.invoke({'action': 'publish', 'nodeid': NODE})
    assert published['ok'] and published['outcome'] == 'targeted_pass', published
    assert workspace / published['delivery'] == public and not (workspace / 'ut_project/docs/case-packs').exists()
    assert maintained.read_bytes() == original_report
    assert {p.name for p in public.iterdir()} == {'report.md', 'original.log', 'reproduce.md', 'reproduce.log',
                                                wave, wave + '.json', 'fix.md', 'fix.log', 'candidate.diff'}
    assert '+// managed edit' in (public / 'fix.md').read_text()
    assert (public / 'candidate.diff').read_bytes() == (workspace / result['patch']).read_bytes()
    assert 'status: PASS' in (public / 'fix.log').read_text()
    assert 'status: FAIL' in (public / 'reproduce.log').read_text()
    shutil.rmtree(workspace / 'attempts')
    assert ToffeeUTFollowupChecker('ut_project', 'Block', cfg).set_workspace(str(workspace)).do_check()[0]
    assert tool.invoke({'action': 'publish', 'nodeid': NODE}) == published
    for action, field, value in [('reproduce', 'decision', {'verdict': 'verification', 'same_failure': True}),
                                 ('reproduce', 'execution', {'failures': {NODE: ''}}),
                                 ('reproduce', 'execution', {'native_seeds': {NODE: SEED + 1}}),
                                 ('fix', 'decision', {'scope': 'all tests'}),
                                 ('fix', 'execution', {'statuses': {NODE: 'FAIL'}}),
                                 ('fix', 'execution', {'baseline_run': 'results/other'})]:
        path = workspace / 'ut_project/results/case-reviews' / public.name / f'{action}.json'
        saved = path.read_bytes()
        changed = json.loads(saved)
        changed[field].update(value)
        write_json(path, changed)
        rejected = tool.invoke({'action': 'publish', 'nodeid': NODE})
        assert not rejected['ok'] and NODE in rejected['error'], rejected
        path.write_bytes(saved)


@pytest.mark.parametrize('fault', ['omit_so', 'unbound', 'bad_seed', 'selftest', 'skip', 'wrong_node', 'extra_filter'])
def test_no_credit_for_uncomparable_result(workspace, synthetic, fault):
    """Exiting zero is not evidence for this node, stage, seed and native build."""
    changes = {'skip': {'status': 'SKIP'}, 'wrong_node': {'node': NODE.replace('case::one', 'other')},
               'extra_filter': {'keyword': 'other'}}
    synthetic.update(changes.get(fault, {fault: True}))
    with pytest.raises(ValueError, match='DUT call|自检角色|原始选择'):
        review.execute_review(workspace, 'fix')
    with pytest.raises(ValueError, match='没有已核实的 fix 执行'):
        review.verify_execution(workspace, 'fix')


@pytest.mark.parametrize('target', [NODE.partition('::')[0], 'pytest.ini', 'docs/spec/design/Block.md', 'added.py',
                                    'results/old/latest.json', 'dut/Block/__init__.py'])
def test_candidate_input_edits_block_before_compilation(workspace, synthetic, target):
    """The only editable input is original allowlisted RTL, even outside the runner's fingerprint."""
    path = workspace / 'candidate/ut_project' / target
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('replacement')
    with pytest.raises(ValueError, match='复核输入'):
        review.execute_review(workspace, 'fix')
    assert not list((workspace / 'attempts').glob('fix-*/work'))


def test_rejects_unsafe_links_and_new_include_closure(workspace, synthetic):
    """Rejected candidate inputs are never followed/copied and new dependencies are not allowed."""
    candidate = workspace / 'candidate' / RTL
    original = workspace / 'baseline' / RTL
    candidate.unlink()
    candidate.symlink_to(original)
    with pytest.raises(ValueError, match='允许的工作区之外|链接'):
        review.execute_review(workspace, 'fix')
    candidate.unlink()
    candidate.hardlink_to(original)
    with pytest.raises(ValueError, match='链接'):
        review.execute_review(workspace, 'fix')
    candidate.unlink()
    candidate.write_text('`include "../inputs/Block.sv"\n')
    with pytest.raises(ValueError, match='闭包'):
        review.execute_review(workspace, 'fix')
    assert original.read_text() == '// original\n'


@pytest.mark.parametrize('target', ['patch', 'native', 'build', 'private', 'baseline'])
def test_artifact_tampering_invalidates_execution(workspace, synthetic, target):
    """Recheck live input/output, native/build receipt and computed diff hashes."""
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
