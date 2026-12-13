"""Validate per-CASE diagnoses against the recorded replay, original failure and oracle."""

from pathlib import Path

from ..workspace.paths import local_path
from ..simulation.pytest_runner import archived_run
from ..simulation.waveform import validate_waveform_evidence
from .report_documents import parse_review_note
from .replay_and_rebuild import first_failure
from .review_workspace import case_directory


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
            original = plan['nodes'][node]
            before, after = first_failure(original['failure']), first_failure(execution['failures'][node])
            failed_phases = [p for p in ('setup', 'call', 'teardown')
                             if execution['phases'][node].get(p) == 'failed']
            original_phases = [p for p in ('setup', 'call', 'teardown')
                               if original['phases'].get(p, {}).get('outcome') == 'failed']
            other = execution.get('secondary_failures', {}).get(node, {})
            if (not before or before != after or failed_phases != original_phases
                    or any(not first_failure(other.get(p, '')) or first_failure(other[p]) !=
                           first_failure(original['phases'][p]['failure']) for p in original_phases[1:])):
                raise ValueError(f'{node}：复跑的首个诊断与原失败不一致或不足以证明一致。'
                                 f'原先：{str(before)[:350]}；本次：{str(after)[:350]}；'
                                 f'原失败阶段：{original_phases}，本次失败阶段：{failed_phases}。'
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
