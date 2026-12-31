"""Gate ACT4 PRs on new fault detection relative to the authenticated import."""

import json
import os
import subprocess
import time
from pathlib import Path

import yaml

from ..environment import prepared_environment
from ..generation_run import import_receipt, reviewed_generation
from ..mutation import (
    mutation_basis,
    read_mutation_plan,
    run_mutations,
    verified_mutations,
)
from ..pr_plan import build_prs
from ..pr_series import sync_drafts
from ..run_config import run_settings
from ..xiangshan_bundle import safe_path, sha256, write_json
from .act4_environment_checker import ACT4EnvironmentChecker


class ACT4MutationChecker(ACT4EnvironmentChecker):
    """Compare the baseline and each independent PR without changing the submitted assets."""

    def __init__(self, suite: str, output: str, cfg=None):
        """Defer loading the reviewed split and mutation plan until Check."""
        super().__init__(f'{output}/intermediate/{suite}/environment', cfg=cfg)
        self.suite, self.output = suite, output

    def do_check(self, is_complete=False, action='', timeout=3600, **kwargs):
        """Inject faults only on explicit validation; replay the authenticated comparison on Complete."""
        artifact = f'{self.output}/intermediate/{self.suite}/mutation'
        try:
            if (kwargs or action not in ('', 'validate') or (action and is_complete) or self.stage_manager is None
                    or type(timeout) is not int or not 1 <= timeout <= 86400):
                raise ValueError('Use Check with action validate and timeout 1..86400; Complete takes no action')
            workspace = Path(self.workspace).resolve()
            directory = safe_path(workspace, artifact)
            base = directory.parent
            key = f'act4_mutation:{directory}'
            if action:
                self.smanager_set_value(key, None)
            settings = run_settings(self.cfg)
            if not settings or settings['suite'] != self.suite or settings['output'] != self.output:
                raise ValueError('Use the active suite generation run and its output directory')
            imported = import_receipt(workspace, settings, self.smanager_get_value)['repositories']['act4']
            review = reviewed_generation(workspace, settings, self.smanager_get_value)
            baseline = safe_path(workspace, imported['baseline'])
            drafts, _ = build_prs(base, review, baseline, safe_path(base, 'review-results/changes.patch'))
            sync_drafts(safe_path(workspace, self.output), drafts, prepare=False)
            if action:
                self._cancelled = False
                basis = mutation_basis(base, drafts, self.smanager_get_value)
                native = json.loads((base / 'native-validation/receipt.json').read_bytes())
                assets = json.loads((base / 'asset-validation/receipt.json').read_bytes())
                if (native['validation_complete'] is not True or native['basis']['pr_patches'] != basis['patches']
                        or native['basis']['pr_issues'] != {draft['label']: sorted(draft['issues']) for draft in drafts}
                        or native['basis']['audit_snapshot'] != review['audit_snapshot']
                        or native['basis']['head'] != imported['upstream_head']
                        or assets['basis']['plan'] != basis['asset_plan']):
                    raise ValueError('PR split or inputs changed; repeat asset and native validation')
                shared = set(assets['basis']['shared_repairs'])
                required = {draft['label'] for draft in drafts if set(draft['paths']) - shared}
                plans = read_mutation_plan(base, required, native['basis'].get('validation_configs', []))
                env = prepared_environment(safe_path(workspace, self.environment_dir), self.smanager_get_value)
                env['PATH'] = os.pathsep.join(part for part in env['PATH'].split(os.pathsep)
                                              if part and not Path(part).resolve().is_relative_to(workspace))
                deadline = time.monotonic() + timeout
                results, logs, gaps = {}, {}, {}
                for draft in drafts:
                    label = draft['label']
                    if label not in required:
                        results[label] = {'exemption': 'repair_only', 'paths': draft['paths']}
                        continue
                    record = run_mutations(baseline, imported['baseline_state']['files'], draft, native, plans[label],
                                           safe_path(directory, label), env, deadline, self._track, logs)
                    results[label] = record
                    outcomes = [fault['outcome'] for fault in record['faults']]
                    if 'new_detection' not in outcomes or 'regression' in outcomes:
                        gaps[label] = outcomes
                if mutation_basis(base, drafts, self.smanager_get_value) != basis:
                    raise ValueError('Mutation inputs changed during execution; validate again')
                receipt = safe_path(directory, 'receipt.json')
                write_json(receipt, {'basis': basis, 'prs': results, 'logs': logs})
                if gaps:
                    return False, {'error_code': 'act4_mutation_gap', 'artifact': f'{artifact}/receipt.json',
                                   'error': 'Each non-exempt PR needs a new detection and no lost detection',
                                   'observed': dict(list(gaps.items())[:8]),
                                   'next_action': 'Check trigger operands and test observations. For source edits repeat review_repair and native validation; rerun Check with action validate.'}
                self.smanager_set_value(key, sha256(receipt))
            results, _ = verified_mutations(base, drafts, self.smanager_get_value)
            return True, {'receipt': f'{artifact}/receipt.json', 'prs': {label: row.get('exemption') or
                          [fault['outcome'] for fault in row['faults']] for label, row in results.items()}}
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, yaml.YAMLError) as error:
            return False, {'error_code': 'act4_mutation', 'error': str(error)[:1500], 'artifact': artifact,
                           'next_action': 'Check the named PR, plan or log using guide_doc/act4_checker_guide/act4_mutation_checker.md. Repair prerequisites, then Check(stage_args={"action":"validate"}).'}
