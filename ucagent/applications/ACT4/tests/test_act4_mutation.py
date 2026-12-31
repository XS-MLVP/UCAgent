"""Exercise the per-draft fault matrix, including live Spike on hosts with the ACT toolchain."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from ucagent_act4 import mutation
from ucagent_act4.checkers import act4_mutation_checker as gate
from ucagent_act4.checkers.act4_asset_checklist_checker import source_state
from ucagent_act4.pr_series import sync_drafts
from ucagent_act4.xiangshan_bundle import sha256, write_json

CONFIG = 'config/spike/spike-rv64-max/test_config.yaml'
FAULT = {'instruction': 'c_fsd', 'field': 'rvc_fs2s', 'mask': 2**64 - 1, 'value': 0x7ff0000000000001,
         'effect': 'skip', 'reason': 'Drop a signaling NaN store.'}


def test_documented_fault_plan(tmp_path):
    """Parse the runtime guide example with the same constraints as the workflow."""
    guide = mutation.INJECTOR.parent / 'guide_doc/act4_checker_guide/act4_mutation_checker.md'
    (tmp_path / 'mutation').mkdir()
    (tmp_path / 'mutation/plan.yaml').write_text(re.search(r'```yaml\n(.*?)```', guide.read_text(), re.DOTALL).group(1))
    plan = mutation.read_mutation_plan(tmp_path, {'PR-01'}, [CONFIG])
    assert [fault['instruction'] for fault in plan['PR-01']['faults']] == ['c_fsd', 'c_fsdsp']


@pytest.mark.parametrize('invalid', [{'field': 'pc'}, {'field': []}, {'instruction': 'add -include bad'}, {'value': True},
                                     {'mask': 1}, {'mask': 2**64}, {'effect': 'exit'}, {'reason': 'fake\nreport'},
                                     {'argv': ['echo', 'passed']}, {'reason': ''}])
def test_reject_non_architectural_plans(tmp_path, invalid):
    """Only allow known, bounded instruction faults, not shell commands or result strings."""
    write_json(tmp_path / 'mutation/plan.yaml', {'prs': {'PR-01': {'config': CONFIG, 'faults': [{**FAULT, **invalid}]}}})
    with pytest.raises(ValueError, match='PR-01 fault 1'):
        mutation.read_mutation_plan(tmp_path, {'PR-01'}, [CONFIG])


@pytest.mark.parametrize('exit_code,summary,hit,mutated', [
    (1, 'FAILED', False, True), (1, 'FAILED', True, False), (-11, 'FAILED', True, True),
    (0, 'FAILED', True, True), (1, 'PASSED', False, True), (0, 'SIGRUN', False, False),
    (None, 'FAILED', True, True), (2, 'FAILED', True, True), (127, 'FAILED', True, True), (1, '', True, True)])
def test_non_detections(exit_code, summary, hit, mutated):
    """A failing command, bad control or missing activation is not a detected fault."""
    text = ('ACT4-INJECT pc=0x10 operand=0x8\n' if hit else '') + f'RVCP-SUMMARY: TEST {summary} - Test File "unit.S"'
    status = 'timeout' if exit_code is None else 'failed' if exit_code else 'passed'
    with pytest.raises(ValueError):
        mutation.self_check({'status': status, 'exit_code': exit_code}, text, {'mask': 15, 'value': 8} if mutated else None)


@pytest.mark.parametrize('hit', ['mismatch', 'late', 'duplicate'])
def test_reject_invalid_activation(hit):
    """A failure needs a matching activation before the verdict."""
    activation = 'ACT4-INJECT pc=0x10 operand=0x7ff0000000000001\n'
    summary = 'RVCP-SUMMARY: TEST FAILED - Test File "unit.S"\n'
    text = {'late': summary + activation, 'duplicate': activation * 2 + summary,
            'mismatch': activation.replace('0x7ff0000000000001', '0x0') + summary}[hit]
    with pytest.raises(ValueError):
        mutation.self_check({'status': 'failed', 'exit_code': 1}, text, FAULT)


def test_native_failure_details():
    """Keep optional ACT case/bin and value diagnostics separate from the mandatory verdict."""
    text = ('ACT4-INJECT pc=0x80000054 operand=0x7ff0000000000001\n'
            'RVCP-SUMMARY: TEST FAILED - Test File "Zcd-c.fsd-01.S"\n'
            'RVCP: Test Info: "test: 1; cg: Zcd_c.fsd_cg; cp: cp_rs1_p; bin: b8"\n'
            'RVCP: Bad Value:      0x0000000000000000\nRVCP: Expected Value: 0x7ff0000000000001\n')
    row = mutation.self_check({'status': 'failed', 'exit_code': 1}, text, FAULT)
    assert row['test_info'] == 'test: 1; cg: Zcd_c.fsd_cg; cp: cp_rs1_p; bin: b8'
    assert row['mismatch'] == {'actual': '0x0000000000000000', 'expected': '0x7ff0000000000001'}


@pytest.fixture
def comparison(tmp_path, monkeypatch):
    """Bind a real Git baseline and isolated patch to minimal upstream acceptance records."""
    base = tmp_path / 'out/intermediate/Zcd'
    baseline = tmp_path / 'imported'
    config = baseline / CONFIG
    config.parent.mkdir(parents=True)
    config.write_text('fixture: true\n')
    command = config.with_name('run_cmd.txt')
    command.write_text('spike --isa=rv64imafdc --instructions=100000')
    (baseline / 'Makefile').write_text('elfs:\n\tmkdir -p work_native/spike-rv64-max/elfs\n'
        '\triscv64-unknown-elf-gcc -march=rv64imafdc_zicsr -mabi=lp64d -mno-relax -nostdlib -Ttext=0x80001000 '
        '-o work_native/spike-rv64-max/elfs/store.elf store.S\n')
    (baseline / 'store.S').write_text(r''' .section .text
.global _start
_start:
  li t0,0x6000
  csrs mstatus,t0
  li t0,0x3ff0000000000000
  fmv.d.x fs1,t0
  add a6,t0,t0
  la s0,slot
  c.fsd fs1,0(s0)
  ld t1,0(s0)
  la t2,success
  li t3,1
  beq t1,t0,print
  la t2,failure
  li t3,3
print:
  li t4,0x10000000
next:
  lbu t5,0(t2)
  beqz t5,finish
  sb t5,0(t4)
  addi t2,t2,1
  j next
finish:
  la t0,tohost
  sd t3,0(t0)
  j .
.section .data
.align 6
.global tohost,fromhost
tohost: .dword 0
fromhost: .dword 0
slot: .dword 0
success: .asciz "RVCP-SUMMARY: TEST PASSED - Test File \"store.S\"\n"
failure: .asciz "RVCP-SUMMARY: TEST FAILED - Test File \"store.S\"\n"
''')
    for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '-qm', 'fixture']):
        subprocess.run(['git', *args], cwd=baseline, check=True)
    files = source_state(baseline)
    patch = base / 'review-results/changes.patch'
    patch.parent.mkdir(parents=True)
    patch.write_text('diff --git a/store.S b/store.S\n--- a/store.S\n+++ b/store.S\n@@ -5,3 +5,3 @@\n'
                     '   csrs mstatus,t0\n-  li t0,0x3ff0000000000000\n+  li t0,0x7ff0000000000001\n   fmv.d.x fs1,t0\n')
    draft = {'label': 'PR-01', 'patch': patch.read_bytes(), 'message': b'Store\n', 'sha256': sha256(patch),
             'issues': ['F1'], 'paths': ['store.S']}
    drafts = [draft]
    sync_drafts(tmp_path / 'out', drafts, prepare=True)
    write_json(base / 'asset-inputs/receipt.json', {})
    write_json(base / 'asset_checklist.yaml', {})
    write_json(base / 'mutation/plan.yaml', {'prs': {'PR-01': {'config': CONFIG, 'faults': [FAULT]}}})
    state = {f'act4_generation_run:{base}/asset-inputs': sha256(base / 'asset-inputs/receipt.json')}
    native = {'validation_complete': True, 'basis': {'head': files['head'], 'audit_snapshot': 'audit',
              'pr_patches': {'PR-01': draft['sha256']}, 'pr_issues': {'PR-01': ['F1']}, 'validation_configs': [CONFIG],
              'configs': {CONFIG: sha256(config), command.relative_to(baseline).as_posix(): sha256(command)}}, 'prs': {},
              'results': [{'name': 'build_0', 'status': 'passed', 'argv': ['make', 'elfs', 'CONFIG_FILES=' + CONFIG]},
                          {'name': 'run_0', 'status': 'passed', 'argv': ['python', 'run_tests.py', command.read_text(),
                                                                         'work_native/spike-rv64-max/elfs']}]}
    assets = {'basis': {'plan': sha256(base / 'asset_checklist.yaml'), 'shared_repairs': []}}

    def bind():
        """Refresh only upstream approvals, never the mutation gate's own state."""
        for name, key, data in [('asset-validation', f'act4_asset_checklist:{base}/asset-validation:receipt', assets),
                                ('native-validation', f'act4_native_validation:{base}/native-validation', native)]:
            receipt = base / name / 'receipt.json'
            write_json(receipt, data)
            state[key] = sha256(receipt)

    bind()
    imported = {'repositories': {'act4': {'baseline': 'imported', 'baseline_state': files, 'upstream_head': files['head']}}}
    monkeypatch.setattr(gate, 'import_receipt', lambda *args: imported)
    monkeypatch.setattr(gate, 'reviewed_generation', lambda *args: {'audit_snapshot': 'audit'})
    monkeypatch.setattr(gate, 'build_prs', lambda *args: (drafts, []))
    checker = gate.ACT4MutationChecker('Zcd', 'out', cfg={'act4_run': {'suite': 'Zcd', 'output': 'out'}})
    checker.set_workspace(str(tmp_path)).set_stage_manager(SimpleNamespace(get_data=state.get, set_data=state.__setitem__))
    return SimpleNamespace(base=base, run=checker.do_check, assets=assets, native=native, bind=bind, state=state,
                           draft=draft, drafts=drafts, plan=base / 'mutation/plan.yaml', receipt=base / 'mutation/receipt.json')


def test_real_spike_comparison(comparison):
    """Run a clean and a faulty c.fsd against two distinct self-checking RISC-V executables."""
    if not all(shutil.which(tool) for tool in ('spike', 'riscv64-unknown-elf-gcc', 'c++')):
        pytest.skip('Requires the native ACT Spike toolchain')
    if not (Path(shutil.which('spike')).resolve().parent.parent / 'include/riscv/extension.h').is_file():
        pytest.skip('Requires Spike extension headers')
    faults = [FAULT, {**FAULT, 'mask': 0, 'value': 0}, {**FAULT, 'value': 0},
              {**FAULT, 'instruction': 'add', 'field': 'rs1', 'effect': 'flip_rd'},
              {**FAULT, 'instruction': 'fmv_d_x', 'field': 'rs1', 'effect': 'flip_fd'}]
    write_json(comparison.plan, {'prs': {'PR-01': {'config': CONFIG, 'faults': faults}}})
    passed, data = comparison.run(action='validate', timeout=60)
    assert passed, data
    assert data['prs']['PR-01'] == ['new_detection', 'already_detected', 'not_triggered', 'survived', 'new_detection']
    assert comparison.run(is_complete=True)[0]
    record = json.loads(comparison.receipt.read_bytes())['prs']['PR-01']
    assert record['baseline'][0]['result'] == record['candidate'][0]['result'] == 'passed'
    fault = record['faults'][0]
    assert fault['outcome'] == 'new_detection'
    assert fault['baseline'][0]['activation'] is None and fault['baseline'][0]['result'] == 'passed'
    assert fault['candidate'][0]['activation'][1] == '0x7ff0000000000001'
    assert fault['candidate'][0]['result'] == 'failed'
    (comparison.receipt.parent / fault['candidate'][0]['log']).write_text('changed')
    assert not comparison.run(is_complete=True)[0]


@pytest.mark.parametrize('outcomes', [['survived'], ['not_triggered'], ['already_detected'], ['new_detection', 'regression']])
def test_require_new_detection_without_regression(comparison, monkeypatch, outcomes):
    """Never approve stale successes or negative comparisons, even if a fresh report exists."""
    monkeypatch.setattr(gate, 'run_mutations', lambda *args: {'faults': [{'outcome': outcome} for outcome in outcomes]})
    passed, result = comparison.run(action='validate')
    assert not passed and result['error_code'] == 'act4_mutation_gap' and comparison.receipt.exists()
    assert not comparison.run(is_complete=True)[0]
    assert not comparison.run(is_complete=True, action='validate')[0]


def test_exemption_and_mixed_pr(comparison):
    """Only authenticated repairs covering the whole patch qualify, never a mixed PR."""
    comparison.plan.unlink()
    comparison.draft['paths'].append('rules.yaml')
    comparison.assets['basis']['shared_repairs'] = ['rules.yaml']
    comparison.bind()
    passed, result = comparison.run(action='validate')
    assert not passed and 'PR-01' in result['error']
    comparison.assets['basis']['shared_repairs'].append('store.S')
    comparison.bind()
    assert comparison.run(action='validate')[1]['prs'] == {'PR-01': 'repair_only'}
    assert comparison.run(is_complete=True)[0]
    comparison.receipt.write_text('{}')
    assert not comparison.run(is_complete=True)[0]


def test_no_pr_needs_no_plan_or_injection(comparison):
    """A dependency-only run explicitly records an empty ACT split."""
    comparison.plan.unlink()
    comparison.drafts.clear()
    sync_drafts(comparison.base.parent.parent, [], prepare=True)
    comparison.native['basis'].update(pr_patches={}, pr_issues={})
    comparison.bind()
    assert comparison.run(action='validate')[1]['prs'] == {}
    assert comparison.run(is_complete=True)[0]


def test_each_pr_requires_independent_evidence(comparison, monkeypatch):
    """One new detection cannot cover a different patch, even within a shared plan."""
    other = {**comparison.draft, 'label': 'PR-02', 'sha256': 'b' * 64, 'paths': ['other.S'], 'issues': ['F2']}
    comparison.drafts.append(other)
    sync_drafts(comparison.base.parent.parent, comparison.drafts, prepare=True)
    comparison.native['basis']['pr_patches']['PR-02'] = other['sha256']
    comparison.native['basis']['pr_issues']['PR-02'] = other['issues']
    comparison.bind()
    assert not comparison.run(action='validate')[0]
    write_json(comparison.plan, {'prs': {draft['label']: {'config': CONFIG, 'faults': [FAULT]} for draft in comparison.drafts}})
    monkeypatch.setattr(gate, 'run_mutations', lambda baseline, files, draft, *args: {
        'faults': [{'outcome': 'survived' if draft is other else 'new_detection'}]})
    passed, data = comparison.run(action='validate')
    assert not passed and data['observed'] == {'PR-02': ['survived']}
    assert not comparison.run(is_complete=True)[0]


@pytest.mark.parametrize('change', ['plan', 'native', 'assets', 'patch', 'receipt', 'asset_plan', 'revoked'])
def test_reject_stale_mutation_evidence(comparison, monkeypatch, change):
    """Current PR and evidence bytes must survive the transition from Check to Complete."""
    monkeypatch.setattr(gate, 'run_mutations', lambda *args: {'faults': [{'outcome': 'new_detection'}]})
    assert comparison.run(action='validate')[0]
    if change == 'revoked':
        comparison.state.pop(f'act4_native_validation:{comparison.base}/native-validation')
        assert not comparison.run(is_complete=True)[0]
        return
    target = {'plan': comparison.plan, 'native': comparison.base / 'native-validation/receipt.json',
              'asset_plan': comparison.base / 'asset_checklist.yaml',
              'assets': comparison.base / 'asset-validation/receipt.json', 'receipt': comparison.receipt,
              'patch': comparison.base.parent.parent / 'prs/PR-01/changes.patch'}[change]
    target.write_bytes(target.read_bytes() + b' ')
    assert not comparison.run(is_complete=True)[0]
