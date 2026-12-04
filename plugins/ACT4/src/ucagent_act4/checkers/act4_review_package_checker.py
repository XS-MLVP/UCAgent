"""Final delivery step shared by the two ACT4 suite generation workflows."""

from pathlib import Path
import subprocess

import yaml

from ucagent.checkers.base import Checker

from ..review_package import publish_review_package
from ..pr_series import draft_series


class ACT4ReviewPackageChecker(Checker):
    """Publish an expert archive only after the final report and evidence gates pass."""

    def __init__(self, suite: str, output: str, phase: str = 'publish', cfg=None):
        """Store the selected suite and workspace-relative output directory."""
        super().__init__()
        if phase not in {'prepare', 'publish'}:
            raise ValueError('Use prepare or publish for the expert handoff')
        self.suite, self.output, self.phase = suite, output, phase

    def do_check(self, is_complete=False, **kwargs):
        """Prepare issue drafts before report hashing, or publish the verified report and drafts together."""
        try:
            workspace = Path(self.workspace).resolve()
            if self.phase == 'prepare':
                files, _ = draft_series(workspace, self.output, self.suite, prepare=True)
                return True, {'drafts': sorted(files), 'report': f'{self.output}/final.md'}
            archive = publish_review_package(workspace, self.output, self.suite)
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, yaml.YAMLError) as error:
            return False, {'error_code': 'act4_review_package', 'error': str(error), 'artifact': self.output,
                           'next_action': 'Correct the named plan entry, partial patch, report markers or reviewed input as described in Guide_Doc/ACT4_Checker_Guide/ACT4ReviewPackageChecker.md; retry Check before hashing final.md. Do not edit published drafts or receipts.'}
        return True, {'archive': str(archive), 'bytes': archive.stat().st_size}
