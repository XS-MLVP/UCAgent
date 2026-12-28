"""Validate per-CASE diagnoses against the recorded replay, original failure and oracle."""

from pathlib import Path

from ..workspace.paths import local_path
from ..simulation.pytest_runner import archived_run
from ..simulation.waveform import WaveArgs, inspect_waveform, validate_waveform_evidence
from .report_documents import parse_review_note
from .replay_and_rebuild import first_failure
from .review_workspace import case_directory


def replay_wave(workspace, plan, node, execution, wave, observations):
    """Read only the selected node of the verified baseline execution in either review workflow."""
    if node not in plan['nodes'] or {'test_case_name', 'nodeid', 'run'}.intersection(wave or {}):
        raise ValueError('请用选定的精确 nodeid，wave 中只填本次复跑的信号、事件或窗口参数。')
    query = WaveArgs(test_case_name=node, run='results/' + Path(execution['run']).name, **(wave or {}))
    return inspect_waveform(Path(workspace) / 'baseline', plan['project'], plan['dut'], query, observations=observations)


def diagnostic_changes(original, execution, node):
    """Compare the same phase and exception fingerprints used for a same-failure claim."""
    phases = ('setup', 'call', 'teardown')
    before = [p for p in phases if original['phases'].get(p, {}).get('outcome') == 'failed']
    after = [p for p in phases if execution['phases'][node].get(p) == 'failed']
    prior = first_failure(original['failure'])
    current = first_failure(execution['failures'][node])
    changes = []
    if before != after:
        changes.append('failed_phases')
    if not prior or prior != current:
        changes.append('first_failure')
    if basis := original.get('rtl_lemma'):
        if execution.get('lemma_comparisons', {}).get(node) != dict.fromkeys(basis['cells'], 'FAIL'):
            changes.append('lemma_comparisons')
    other = execution.get('secondary_failures', {}).get(node, {})
    if any(not first_failure(other.get(p, '')) or first_failure(other[p]) !=
           first_failure(original['phases'][p]['failure']) for p in before[1:]):
        changes.append('secondary_failures')
    return changes, f'原先：{str(prior)[:350]}；本次：{str(current)[:350]}；原失败阶段：{before}，本次失败阶段：{after}。'


def rtl_review_basis(plan, node, decision, replay_run):
    """Bind a diagnosis to its original independent rule and the observation's actual run."""
    if 'checkpoint' in decision:
        basis = plan['nodes'][node].get('rtl_lemma')
        if (not basis or basis['checkpoint'] != decision['checkpoint']
                or plan.get('lemma_cards', {}).get(basis['lemma'], {}).get('sha256') != basis['card_sha256']
                or basis['source'] not in plan['source_identity']
                or (Path('baseline') / plan['project'] / basis['source']).as_posix() not in decision['refs']):
            raise ValueError(f'{node}：引理复核须对应原始失败 checkpoint 并在 refs 引用 baseline 中的 TestPlan。')
        return {**basis, 'sha256': plan['source_identity'][basis['source']],
                'wave_run': replay_run if decision.get('waveform_evidence') else plan['original_run']}
    requirement = decision.get('requirement')
    source = plan['confirmed_requirements'].get(requirement) if isinstance(requirement, str) else None
    if (not isinstance(source, str) or source not in plan['independent_sources']
            or plan['source_identity'].get('workspace:' + source) != plan['independent_sources'][source]
            or 'baseline/' + source not in decision['refs']):
        raise ValueError(f'{node}：rtl 复核须填写已确认的 requirement，并在 refs 引用该要求的独立来源 '
                         'baseline/<source>；不能只引用测试或 RTL。无法核实时保留 inconclusive。')
    if decision.get('waveform_evidence'):
        wave_run = replay_run
    elif plan['nodes'][node].get('rtl_requirement') == requirement:
        wave_run = plan['original_run']
    else:
        raise ValueError(f'{node}：原 CASE 没有此要求的可核验波形。请按 guide_doc/ut_bug_review.md 补充本次复跑的 '
                         'waveform_evidence；缺少观察时保留 FAIL，填写 inconclusive。')
    return {'requirement': requirement, 'source': source, 'sha256': plan['independent_sources'][source],
            'wave_run': wave_run}


def review_decisions(workspace, plan, execution):
    """Check that the reviewer assessed the selected invocation, each original symptom and its oracle."""
    rows = {}
    for node in plan['nodes']:
        path = local_path(workspace, case_directory(plan, node) + '/reproduce.md')
        _, decision = parse_review_note(path.read_text(encoding='utf-8'), path.with_name('report.md'),
                                        plan['dut'], node, 'reproduce')
        if decision.get('replay_run') != execution['run']:
            raise ValueError(f'{path.name}（{node}）：replay_run 必须填写本次复跑的实际 run，'
                             f'当前为 {decision.get("replay_run")!r}，应为 {execution["run"]!r}。')
        row = rows[node] = decision['cases'][node]
        if row['same_failure'] and execution['statuses'][node] != plan['nodes'][node]['status']:
            raise ValueError(f'{node}：复跑状态 {execution["statuses"][node]} 与原始状态 '
                             f'{plan["nodes"][node]["status"]} 不一致，不能记为同一失败。')
        if row['same_failure']:
            changes, diagnostic = diagnostic_changes(plan['nodes'][node], execution, node)
            if changes:
                raise ValueError(f'{node}：复跑的首个诊断与原失败不一致或不足以证明一致。{diagnostic}'
                                 '分别说明原错误和本次错误，不填写 same_failure: true。')
        if row['verdict'] == 'rtl':
            original = plan['nodes'][node]
            if (not row['same_failure'] or execution['statuses'][node] != 'FAIL' or original['selftest']
                    or original['phase'] != 'call' or not original['native_bound'] or not execution['native_bound'][node]
                    or execution['native_seeds'][node] != plan['seed']
                    or execution['phases'][node] != {'setup': 'passed', 'call': 'failed', 'teardown': 'passed'}):
                raise ValueError(f'{node}：不能把本次结果归因为 RTL。需要复跑同一用例在 call 阶段失败，'
                                 f'使用原件中的原生包，与原件同一 seed（{plan["seed"]}），且 setup/teardown 均通过；'
                                 f'本次 status={execution["statuses"][node]}，'
                                 f'native_bound={execution["native_bound"][node]}，'
                                 f'native_seed={execution["native_seeds"][node]}，'
                                 f'phases={execution["phases"][node]}。')
        refs = row.get('refs')
        if not isinstance(refs, list) or not refs:
            raise ValueError(f'{node}：请在 refs 中列出在 baseline 中实际核对过的参考模型、测试或规格文件。')
        allowed = {'baseline/' + (label[10:] if label.startswith('workspace:') else
                                  (Path(plan['project']) / label).as_posix())
                   for label in plan['source_identity']}
        for name in refs:
            if not isinstance(name, str) or name not in allowed or not local_path(workspace, name).is_file():
                raise ValueError(f'{node}：baseline 引用无效或文件不存在：{name!r}。'
                                 '只能引用本次 baseline 中已登记且在册的文件。')
        if row['verdict'] == 'rtl':
            rtl_review_basis(plan, node, row, execution['run'])
        if 'waveform_evidence' in row:
            baseline = Path(workspace) / 'baseline'
            run = (Path('results') / Path(execution['run']).name).as_posix()
            checked = archived_run(baseline, plan['project'], run)
            try:
                validate_waveform_evidence(baseline, plan['project'], plan['dut'], checked, [node],
                                           row['waveform_evidence'])
            except ValueError as error:
                raise ValueError(f'{node}：复核记录中的波形证据与本次运行不一致；请按 WaveInfo 的精确节点、'
                                 f'记录时间和信号值核对后重写，不要只改文字结论。原始说明：{error}') from error
    return rows
