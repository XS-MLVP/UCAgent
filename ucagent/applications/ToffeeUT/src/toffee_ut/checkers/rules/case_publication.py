"""Check per-CASE publications for toffee-ut:review, toffee-ut:fix and the main UT follow-up.

The whole-project review audit is in delivery.py; the isolated bug_review workflow uses bug_review.py.
"""

from pathlib import Path

from ..results import failure, stage
from ...failure_review.project_followup import selected_cases
from ...failure_review.publication_records import verified_publications


_CASE_ACTIONS = {
    'reproduce_cases': ('用 ReviewUTCase(action="list") 核对所选 CASE 和独立复核授权，'
                        '再按 guide_doc/ut_bug_review.md 重新发布本例的复现记录。'),
    'verify_candidate_cases': ('确认已选 toffee-ut:fix 且 ut_authorize_fix=true，'
                               '再核对已验收的原版复现、候选构建和原节点复验记录。'),
    'follow_up_failed_cases': ('从 ReviewUTCase(action="list") 核对所选用例和授权，补齐对应记录；'
                               '确认本轮没有选中失败后，再按空列表完成 UT 尾阶段。'),
}


def _require_project_case_session(cfg):
    """ut_review_standalone denotes a project review/fix launch, not the isolated bug_review plan."""
    if cfg.get_value('runtime_options.ut_review_standalone', False) is not True:
        raise ValueError('独立 CASE 阶段需要操作者准备的复核工作区（ut_review_standalone=true）；'
                         '请不要借用主工作流或临时目录放行。')


def _publication_evidence(workspace, project, cases, *, phase, mode):
    """Require a nonempty selection and verify each published reproduction or authorized fix."""
    action = _CASE_ACTIONS[phase]
    if not cases:
        return failure(phase, 'UT_CASE_EVIDENCE',
                       '本阶段没有选中任何 CASE；独立复核或试修必须由操作者明确选择至少一个在册失败用例。',
                       action, expected='至少一个由操作者选定的在册 CASE。')
    for node, (original, row) in cases.items():
        # Closing a CASE preserves its old publications for reading, not for a new review.
        if Path(row['path']).is_relative_to('docs/bugs/closed'):
            return failure(phase, 'UT_CASE_EVIDENCE',
                           f'{row["path"]}：{node} 已关闭，历史记录不能用于本次复核或试修验收。',
                           '请操作者核对所选 CASE，保留关闭档案并选择需要复核的开放 CASE 后重新启动任务。',
                           artifact=row['path'], expected='docs/bugs/open/')
        accepted, fixed = verified_publications(workspace, project, original, row, node)
        if not accepted:
            return failure(phase, 'UT_CASE_EVIDENCE',
                           f'{row["path"]}：本例还没有已验收的复现记录；'
                           '无法证明本次复跑出现了同一首错。', action,
                           artifact=row['path'],
                           expected='与本 nodeid 绑定、有效的已验收复现记录。')
        if phase == 'verify_candidate_cases' and accepted['decision']['verdict'] != 'rtl':
            return failure(phase, 'UT_CASE_EVIDENCE',
                           f'{row["path"]}：{node} 的已验收复现未确认 RTL 首错，不能作为独立试修交付。',
                           '请操作者只选择已确认同一 RTL 首错的开放 CASE 后重启试修。保留其他结论，不修改候选。',
                           artifact=row['path'], observed={'verdict': accepted['decision']['verdict']},
                           expected={'verdict': 'rtl', 'same_failure': True})
        if mode == 'fix' and accepted['decision']['verdict'] == 'rtl' and not fixed:
            return failure(phase, 'UT_CASE_EVIDENCE',
                           f'{row["path"]}：已确认原首错在 RTL，但还没有发布经重编的候选复验；'
                           '不能以复现代替试修交付。', action,
                           artifact=row['path'],
                           expected='绑定同一复现和实编补丁的已验收候选修复记录。')
    return {'reviewed': list(cases)}


@stage('reproduce_cases', 'UT_CASE_EVIDENCE', _CASE_ACTIONS['reproduce_cases'])
def verify_review_publications(workspace, project, dut, cfg):
    """Check that the review workflow published an accepted reproduction for every CASE."""
    _require_project_case_session(cfg)
    if (cfg.get_value('runtime_options.ut_case_followup', 'none') != 'reproduce'
            or cfg.get_value('runtime_options.ut_authorize_fix', False) is True):
        raise ValueError('复核工作区只接受已验收的原版复现；'
                         '请不要用 ut_authorize_fix=true 或 fix 模式把试修结论带进本阶段。')
    cases = selected_cases(workspace, project, dut, cfg)
    return _publication_evidence(workspace, project, cases, phase='reproduce_cases', mode='reproduce')


@stage('verify_candidate_cases', 'UT_CASE_EVIDENCE', _CASE_ACTIONS['verify_candidate_cases'])
def verify_candidate_publications(workspace, project, dut, cfg):
    """Check the fix workflow's accepted reproductions and rebuilt candidate verifications."""
    _require_project_case_session(cfg)
    if (cfg.get_value('runtime_options.ut_case_followup', 'none') != 'fix'
            or cfg.get_value('runtime_options.ut_authorize_fix', False) is not True):
        raise ValueError('试修需由操作者选择 toffee-ut:fix 并设置 ut_authorize_fix=true；'
                         '缺少授权时不能修改候选 RTL、重编或发布修复记录。')
    cases = selected_cases(workspace, project, dut, cfg)
    return _publication_evidence(workspace, project, cases, phase='verify_candidate_cases', mode='fix')


@stage('follow_up_failed_cases', 'UT_CASE_EVIDENCE', _CASE_ACTIONS['follow_up_failed_cases'])
def verify_followup_publications(workspace, project, dut, cfg):
    """An enabled UT tail with no selected failures has no per-CASE publication to check."""
    mode = cfg.get_value('runtime_options.ut_case_followup', 'none')
    if mode not in {'reproduce', 'fix'}:
        raise ValueError('本次任务未启用 CASE 跟进（ut_case_followup=none）；'
                         'UT 尾阶段只在本轮明确授权 reproduce 或 fix 时检查逐例交付。')
    project_case_session = cfg.get_value('runtime_options.ut_review_standalone', False) is True
    cases = selected_cases(workspace, project, dut, cfg)
    if not cases and not project_case_session:
        return {'reviewed': [], 'note': '本次 UT 尾阶段没有选中失败用例，无需逐例复现或试修。'}
    return _publication_evidence(workspace, project, cases, phase='follow_up_failed_cases', mode=mode)


STAGES = {'reproduce_cases': verify_review_publications,
          'verify_candidate_cases': verify_candidate_publications,
          'follow_up_failed_cases': verify_followup_publications}
