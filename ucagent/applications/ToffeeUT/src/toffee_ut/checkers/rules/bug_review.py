"""Gate toffee-ut:bug_review in a separate workspace prepared from one or more original CASEs.

prepare_review records the selected cases; load_review checks the plan against the handoff files.
A fix-mode plan with no RTL diagnoses needs no rebuild. It still needs a replay and a decision
for each selected node. The in-project review/fix and UT tail rules are in case_publication.py.
"""

from pathlib import Path

from ucagent.util.waveform_viewer import load_waveform_metadata

from ...workspace.paths import cached_digest, direct_path, local_path
from ...simulation.waveform import viewer_focus
from ..results import stage
from ...failure_review.report_documents import case_fix_outcome, parse_review_note, validate_case_links
from ...failure_review.waveform_views import view_urls, waveform_name
from ...failure_review.diagnosis import review_decisions
from ...failure_review.replay_and_rebuild import verify_execution
from ...failure_review.review_workspace import case_directory, load_review


_REVIEW_ACTION = ('按 guide_doc/ut_bug_review.md 核对本阶段列出的证据；只修改选定的 reproduce.md/fix.md，'
                  '试修模式还可修改获准的候选 RTL；不得改动 baseline、原始材料或运行记录，修正后重新检查。')


def _verify(workspace, action):
    """Re-audit one execution, keeping dependency wording inside a Chinese review reason."""
    try:
        return verify_execution(workspace, action)
    except ValueError as error:
        label = '复跑执行' if action == 'reproduce' else '候选修复执行'
        raise ValueError(f'无法核实本例的{label}：{error}') from error


@stage('intake', 'UT_REVIEW_INTAKE_INVALID', _REVIEW_ACTION)
def review_intake(workspace):
    """Check that the recorded plan names the DUT, mode, original run and selected nodes."""
    plan = load_review(workspace)
    return {'mode': plan['mode'], 'original_run': plan['original_run'], 'nodes': list(plan['nodes'])}


@stage('reproduce', 'UT_REVIEW_REPRODUCTION_INVALID', _REVIEW_ACTION)
def review_reproduce(workspace):
    """Check that every selected case was replayed and assessed against its original symptom."""
    plan = load_review(workspace)
    replay = _verify(workspace, 'reproduce')
    decisions = review_decisions(workspace, plan, replay)
    return {'replay_run': replay['run'],
            'rtl_cases': [node for node, row in decisions.items() if row['verdict'] == 'rtl']}


def _review_outcome(workspace):
    """Read the verified replay and optional rebuild used by both outcome and publication checks."""
    plan = load_review(workspace)
    replay = _verify(workspace, 'reproduce')
    decisions = review_decisions(workspace, plan, replay)
    rtl = [node for node, row in decisions.items() if row['verdict'] == 'rtl']
    result = 'reproduction_only' if plan['mode'] == 'reproduce' else 'no_rtl_fix'
    fixed = None
    if plan['mode'] == 'fix' and rtl:
        if len(rtl) != len(decisions):
            raise ValueError('存在混合诊断：确认 RTL 的用例需要单独准备一个试修复核工作区，'
                             '不能在同一工作区里把非 RTL 结论和 RTL 修复混在一起。')
        fixed = _verify(workspace, 'fix')
        result = 'targeted_pass' if fixed['targeted_pass'] else 'still_failing'
    evidence = {'outcome': result, 'replay_run': replay['run'], 'fix_run': fixed['run'] if fixed else None}
    return evidence, plan, decisions, fixed


@stage('fix', 'UT_REVIEW_FIX_INVALID', _REVIEW_ACTION)
def review_fix(workspace):
    """Check the reproduced RTL diagnoses and the rebuilt candidate outcome when authorized."""
    evidence, _, _, _ = _review_outcome(workspace)
    return evidence


@stage('publish', 'UT_REVIEW_PUBLICATION_INVALID', _REVIEW_ACTION)
def review_publish(workspace):
    """Check the delivered notes against the verified replay and optional rebuilt result."""
    evidence, plan, decisions, fixed = _review_outcome(workspace)
    for node, decision in decisions.items():
        name = case_directory(plan, node) + '/fix.md'
        path = local_path(workspace, name)
        if decision.get('waveform_evidence'):
            sample, = decision['waveform_evidence']
            folder = Path('review/waveforms') / Path(evidence['replay_run']).name / path.parent.name
            wave = waveform_name(path.parent.name, Path(sample['waveform']).suffix.lower(), replay=True)
            meta = (folder / (wave + '.json')).as_posix()
            source = local_path(workspace, f"baseline/{plan['project']}/{sample['waveform']}")
            target = direct_path(local_path(workspace, (folder / wave).as_posix()))
            message = f'{node}：请用 ReviewCase(action="record_reproduction") 保存本次复跑的信号和窗口。'
            if not target.is_file() or cached_digest(source) != cached_digest(target):
                raise ValueError(message)
            _, payload = load_waveform_metadata(workspace, meta)
            viewers = view_urls(folder, {wave, wave + '.json'})
            originals = {Path(p).name for p in plan['handoff_files'] if Path(p).parent.as_posix() == case_directory(plan, node)}
            note = path.with_name('reproduce.md').read_text(encoding='utf-8')
            validate_case_links(note, originals, 'original.log', viewers=viewers)
            if (payload.get('test_case') != node
                    or any(payload.get(k) != v for k, v in viewer_focus(sample).items())):
                raise ValueError(message)
        if not fixed:
            if path.exists():
                raise ValueError(f'{name}：本例没有已核实的 RTL 修复执行，不能发布修复记录；'
                                 '请删除该文件，或先完成获准的候选修改与重编复验。')
            continue
        _, report = parse_review_note(path.read_text(encoding='utf-8'), path.with_name('report.md'),
                                      plan['dut'], node, 'fix')
        expected = {**evidence, 'nodeid': node,
                    'outcome': case_fix_outcome(fixed['statuses'][node])}
        if any(report.get(key) != value for key, value in expected.items()):
            raise ValueError(f'{name} 必须如实记录已核实的执行结果：{expected}。'
                             '请逐项对照实际 run、nodeid、复现结论和试修结果，不能用手写结论替代。')
    return evidence


STAGES = {'intake': review_intake, 'reproduce': review_reproduce,
          'fix': review_fix, 'publish': review_publish}
