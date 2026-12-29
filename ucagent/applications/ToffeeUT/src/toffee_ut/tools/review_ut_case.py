"""The ReviewUTCase tool for follow-up on the current UT project."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
import yaml

from ucagent import UCTool

from ..failure_review.project_followup import CaseFollowup
from ..failure_review.publication_records import PublicationEvidenceError
from ..simulation.waveform import Observations
from ..waveforms.readers import configured_readers, reader_scope


class FollowupArgs(BaseModel):
    """Constrain each review action to a current, explicitly named test case."""

    model_config = ConfigDict(extra='forbid')
    action: Literal['list', 'compare_batch', 'reproduce', 'replay_wave', 'record_reproduction', 'prepare_fix', 'edit_rtl', 'fix', 'record_fix',
                      'publish_reproduction', 'publish', 'check_format'] = Field(description='Select one action allowed by this workflow.')
    case_offset: int = Field(default=0, ge=0, strict=True, description='For compare_batch: read up to 20 selected cases from this offset.')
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
    budget_category: str = Field(default="execution", exclude=True)
    description: str = ('List selected cases, compare existing replays with compare_batch, check Markdown format, reproduce an exact nodeid with the original DUT, '
                        'inspect the replay with replay_wave, record its observation and analysis, optionally edit authorized candidate RTL and rebuild, '
                        'and publish checked notes beside report.md. '
                        'The tool prepares its own isolated copy. See guide_doc/ut_bug_review.md.')
    args_schema: type[BaseModel] = FollowupArgs
    workspace: str
    project: str
    dut: str
    cfg: Any
    observations: Observations = Field(default_factory=Observations, exclude=True)

    def _run(self, action, run_manager=None, **kwargs):
        """Execute one scoped action; report input or tool errors without claiming completion."""
        try:
            args = FollowupArgs(action=action, **kwargs)
            case = CaseFollowup(self.workspace, self.project, self.dut, self.cfg, observations=self.observations,
                                cancelled=self.is_force_exit, progress=self.stream_queue.put)
            with reader_scope(configured_readers(self.cfg)):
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
