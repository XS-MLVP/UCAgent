"""Stage checkers for accepted CASE publications."""

from ucagent import Checker

from .rules.case_publication import STAGES
from ..waveforms.readers import configured_readers, reader_scope


class ToffeeUTCasePublicationChecker(Checker):
    """Verify that each selected CASE already owns an accepted delivery for one stage."""

    stage_phase = None

    def __init__(self, project, dut, cfg=None):
        """Bind the project, DUT and resolved options without reading task state."""
        super().__init__()
        self.project, self.dut, self.cfg = project, dut, cfg

    def do_check(self, is_complete=False, **kwargs):
        """Verify accepted publications without replaying tests, rebuilding, or writing files."""
        with reader_scope(configured_readers(self.cfg)):
            result = STAGES[self.stage_phase](self.workspace, self.project, self.dut, self.cfg)
        return result['ok'], result


class ToffeeUTCaseReproductionChecker(ToffeeUTCasePublicationChecker):
    """Check the review workflow's accepted reproduction records for the selected CASEs."""

    stage_phase = 'reproduce_cases'


class ToffeeUTCandidateFixChecker(ToffeeUTCasePublicationChecker):
    """Check authorized candidate publications against their accepted reproductions and patches."""

    stage_phase = 'verify_candidate_cases'


class ToffeeUTFollowupChecker(ToffeeUTCasePublicationChecker):
    """Require checked, per-case notes before the managed follow-up stage completes."""

    stage_phase = 'follow_up_failed_cases'
