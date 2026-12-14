"""The ReviewUTCase tool for follow-up on the current UT project."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
import yaml

from ucagent import UCTool

from ..failure_review.project_followup import CaseFollowup
from ..failure_review.publication_records import PublicationEvidenceError


class FollowupArgs(BaseModel):
    """Constrain each review action to a current, explicitly named test case."""

    model_config = ConfigDict(extra='forbid')
    action: Literal['list', 'reproduce', 'replay_wave', 'record_reproduction', 'prepare_fix', 'edit_rtl', 'fix', 'record_fix',
                     'publish_reproduction', 'publish', 'check_format'] = Field(description='Select one action allowed by this workflow.')
    nodeid: str | None = None
    markdown: str | None = Field(default=None, min_length=1, max_length=80000)
    document: Literal['reproduce', 'fix'] | None = Field(default=None, description='Document type for check_format.')
    source: str | None = Field(default=None, description='Exact RTL path returned by the tool; edit_rtl only.')
    old: str | None = Field(default=None, min_length=1, max_length=20000, description='Text that appears exactly once in the candidate source.')
    new: str | None = Field(default=None, max_length=20000, description='Replacement text, edit_rtl only.')
    wave: dict[str, Any] | None = Field(default=None, description='WaveInfo arguments for replay_wave; omit nodeid, test_case_name and run.')


class ReviewUTCase(UCTool):
    """Manage a recorded case review in the same mission that ran UT."""

    name: str = 'ReviewUTCase'
    description: str = ('List selected cases, check Markdown format, reproduce an exact nodeid with the original DUT, '
                        'record the review, optionally edit authorized candidate RTL and rebuild, '
                        'and publish checked notes beside report.md. '
                        'The tool prepares its own isolated copy. See guide_doc/ut_bug_review.md.')
    args_schema: type[BaseModel] = FollowupArgs
    workspace: str
    project: str
    dut: str
    cfg: Any

    def _run(self, action, nodeid=None, markdown=None, source=None, old=None, new=None, wave=None, document=None, run_manager=None):
        """Execute one scoped action; report input or tool errors without claiming completion."""
        try:
            args = FollowupArgs(action=action, nodeid=nodeid, markdown=markdown, source=source, old=old, new=new, wave=wave,
                                document=document)
            case = CaseFollowup(self.workspace, self.project, self.dut, self.cfg,
                                cancelled=self.is_force_exit, progress=self.stream_queue.put)
            return case.execute(args)
        except PublicationEvidenceError as error:
            standalone = self.cfg.get_value('runtime_options.ut_review_standalone', False)
            return {'ok': False, 'error_code': 'UT_CASE_REVIEW', 'error': error.problem[:2400],
                    'next_action': error.next_action if standalone else error.followup_action}
        except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as error:
            if action == 'check_format':
                return {'ok': False, 'error_code': 'UT_REVIEW_FORMAT', 'error': str(error)[:2400],
                        'next_action': 'Use the title returned by list and the template in guide_doc/ut_bug_review.md, then check again.'}
            return {'ok': False, 'error_code': 'UT_CASE_REVIEW', 'error': str(error)[:2400],
                    'next_action': '用 ReviewUTCase(action="list") 核对 CASE、原始运行和精确 nodeid，按提示修正后重试。'}
