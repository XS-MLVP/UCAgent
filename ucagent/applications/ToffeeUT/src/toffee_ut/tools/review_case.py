"""The ReviewCase tool for independent CASE review."""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
import yaml

from ucagent import UCTool

from ..failure_review.diagnosis import review_decisions
from ..waveforms.readers import configured_readers, reader_scope
from ..failure_review.report_documents import parse_review_note, review_note_title
from ..workspace.paths import local_path
from ..failure_review.replay_and_rebuild import execute_review, verify_execution
from ..failure_review.review_workspace import case_directory, load_review
from ..checkers.results import exception_failure


class ReviewArgs(BaseModel):
    """Run one scoped review operation."""

    model_config = ConfigDict(extra='forbid')
    action: Literal['reproduce', 'fix', 'check_format'] = Field(description='Reproduce, test a rebuilt candidate, or check the format of one saved note.')
    timeout: int = Field(default=1200, ge=1, le=3600, description='Timeout budget in seconds for a build or test invocation.')
    nodeid: str | None = Field(default=None, description='Exact selected nodeid for check_format.')
    document: Literal['reproduce', 'fix'] | None = Field(default=None, description='Document type for check_format.')


class ReviewCase(UCTool):
    """Operate on the immutable intake and its isolated baseline/candidate workspaces."""

    name: str = 'ReviewCase'
    description: str = 'Reproduce selected UT failures, check a saved review note, or compile and test candidate RTL after attribution.'
    args_schema: type[BaseModel] = ReviewArgs
    workspace: str
    cfg: Any

    def _run(self, action, timeout=1200, nodeid=None, document=None, run_manager=None):
        """Authorize a fix only after independent per-case review and return real execution outcomes."""
        try:
            args = ReviewArgs(action=action, timeout=timeout, nodeid=nodeid, document=document)
            plan = load_review(self.workspace)
            if args.action == 'check_format':
                if args.nodeid not in plan['nodes'] or args.document is None:
                    raise ValueError('check_format 需要提供选定的精确 nodeid 和文档类型（reproduce 或 fix）。')
                if args.document == 'fix' and plan['mode'] != 'fix':
                    raise ValueError('fix.md 只能在试修模式（mode=fix）下检查。')
                name = case_directory(plan, args.nodeid) + f'/{args.document}.md'
                path = local_path(self.workspace, name)
                report = path.with_name('report.md')
                parse_review_note(path.read_text(encoding='utf-8'), report, plan['dut'], args.nodeid, args.document)
                return {'ok': True, 'nodeid': args.nodeid, 'path': name,
                        'title': review_note_title(report, plan['dut'], args.document)}
            if args.action == 'fix':
                if plan['mode'] != 'fix':
                    raise ValueError('当前工作区是复现模式，未获准编译或应用候选修改。')
                with reader_scope(configured_readers(self.cfg)):
                    rows = review_decisions(self.workspace, plan, verify_execution(self.workspace, 'reproduce'))
                if any(r['verdict'] != 'rtl' for r in rows.values()):
                    raise ValueError('试修前必须让每个选定用例都得到已复现的 RTL 归因；当前仍有用例不是 RTL 结论。')
            return execute_review(self.workspace, args.action, timeout=args.timeout, cancelled=self.is_force_exit,
                                  progress=lambda message: self.stream_queue.put(message))
        except (KeyError, ValueError, OSError, TypeError, yaml.YAMLError) as error:
            phase = 'publish' if action == 'check_format' else action
            if action == 'check_format':
                return exception_failure(
                    phase, 'UT_REVIEW_FORMAT', error,
                    '按选定 CASE 的路径和 guide_doc/ut_bug_review.md 的模板修正复核记录，再检查格式；'
                    '不要改动 report.md、原始日志或验收记录。')
            return exception_failure(
                phase, 'UT_REVIEW_EXECUTION', error,
                '核对选定用例、baseline/candidate 输入和尝试日志；保留原始诊断与实际结果，'
                '不要在复现模式改动候选 RTL，也不要在未获准时重编。')
