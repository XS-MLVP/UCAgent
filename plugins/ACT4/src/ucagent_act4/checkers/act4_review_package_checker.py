"""Final delivery step shared by the two ACT4 suite generation workflows."""

from pathlib import Path

from ucagent.checkers.base import Checker

from ..review_package import publish_review_package


class ACT4ReviewPackageChecker(Checker):
    """Publish an expert archive only after the final report and evidence gates pass."""

    def __init__(self, suite: str, output: str, cfg=None):
        """Store the selected suite and workspace-relative output directory."""
        super().__init__()
        self.suite, self.output = suite, output

    def do_check(self, is_complete=False, **kwargs):
        """Build a fresh review ZIP from the final reports and verified contribution."""
        try:
            archive = publish_review_package(Path(self.workspace).resolve(), self.output, self.suite)
        except (OSError, ValueError, TypeError, KeyError) as error:
            return False, {'error_code': 'act4_review_package', 'error': str(error), 'artifact': self.output,
                           'next_action': 'Restore the named reviewed input or revalidate its change, then retry the final stage.'}
        return True, {'archive': str(archive), 'bytes': archive.stat().st_size}
