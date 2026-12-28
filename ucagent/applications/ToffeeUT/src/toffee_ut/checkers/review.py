"""UCAgent Checker adapters for the isolated toffee-ut:bug_review workflow."""

from ucagent import Checker

from .rules.bug_review import STAGES
from ..waveforms.readers import configured_readers, reader_scope


class ToffeeUTReviewChecker(Checker):
    """Require review-specific receipts independently of the original UT stage progression."""

    accepted_phases = frozenset(STAGES)
    default_phase = None

    def __init__(self, phase=None, cfg=None):
        """Bind a named review phase without inspecting workspace state during configuration."""
        super().__init__()
        phase = phase or self.default_phase
        if phase not in self.accepted_phases:
            raise ValueError('未知的复核阶段；可用阶段为 intake、reproduce、fix、publish。')
        self.phase, self.cfg = phase, cfg

    def do_check(self, is_complete=False, **kwargs):
        """Compare the review narrative against immutable input and actual run/build results."""
        with reader_scope(configured_readers(self.cfg)):
            result = STAGES[self.phase](self.workspace)
        return result['ok'], result


class ToffeeUTReviewIntakeChecker(ToffeeUTReviewChecker):
    """Check only that the recorded plan names the DUT, mode, original run and selection."""

    accepted_phases = frozenset({'intake'})
    default_phase = 'intake'


class ToffeeUTReviewReproduceChecker(ToffeeUTReviewChecker):
    """Check only the replayed invocation and each case's original-symptom decision."""

    accepted_phases = frozenset({'reproduce'})
    default_phase = 'reproduce'


class ToffeeUTReviewFixChecker(ToffeeUTReviewChecker):
    """Check only the reproduced RTL diagnoses and the rebuilt candidate outcome."""

    accepted_phases = frozenset({'fix'})
    default_phase = 'fix'


class ToffeeUTReviewPublishChecker(ToffeeUTReviewChecker):
    """Check only the delivered notes against the verified replay and rebuilt result."""

    accepted_phases = frozenset({'publish'})
    default_phase = 'publish'
