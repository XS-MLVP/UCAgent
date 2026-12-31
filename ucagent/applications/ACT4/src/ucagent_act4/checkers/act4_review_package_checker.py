"""Final delivery step shared by the two ACT4 suite generation workflows."""

from pathlib import Path
import subprocess

import yaml

from ucagent import Checker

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
        """Prepare expert review questions, ISA references, verified drafts and fault evidence, or publish the handoff."""
        try:
            if self.stage_manager is None:
                raise ValueError('Verify accepted mutation evidence from the active generation workflow')
            workspace = Path(self.workspace).resolve()
            if self.phase == 'prepare':
                files = draft_series(workspace, self.output, self.suite, self.smanager_get_value, prepare=True)
                return True, {'drafts': sorted(files), 'report': f'{self.output}/final.md'}
            archive = publish_review_package(workspace, self.output, self.suite, self.smanager_get_value)
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, yaml.YAMLError) as error:
            return False, {'error_code': 'act4_review_package', 'error': str(error), 'artifact': self.output,
                           'next_action': 'Correct the named plan entry, issue-to-path grouping, report markers or reviewed input as described in guide_doc/act4_checker_guide/act4_review_package_checker.md; retry Check before hashing final.md. Do not edit published drafts or receipts.'}
        return True, {'archive': str(archive), 'bytes': archive.stat().st_size}
