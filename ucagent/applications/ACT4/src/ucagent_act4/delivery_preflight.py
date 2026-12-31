"""Read-only planning for the final delivery stage; never publishes or accepts evidence."""

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict
import yaml

from ucagent import UCTool

from .pr_message import render_pr_message
from .pr_plan import plan_entries
from .run_config import RunConfigLoader
from .xiangshan_bundle import safe_path


class DeliveryArgs(BaseModel):
    """Use only the configured suite and output; accept no paths from the caller."""

    model_config = ConfigDict(extra='forbid')


class ACT4DeliveryPreflight(UCTool):
    """Collect independent final delivery gaps without replaying checks or producing drafts."""

    name: str = 'ACT4DeliveryPreflight'
    description: str = 'List final-report prerequisites, missing inputs, native PR drafts and when to hash the manifest. Read-only; not acceptance.'
    args_schema: type[BaseModel] = DeliveryArgs
    workspace: str
    output: str
    suite: str
    privileged: bool

    def _run(self):
        """Inspect independent inputs even when another input is absent or malformed."""
        root = safe_path(Path(self.workspace), self.output)
        prefix = f'intermediate/{self.suite}/'
        issues = []

        def issue(step, path, action):
            """Add an ordered repair action without stopping the remaining independent checks."""
            issues.append({'step': step, 'artifact': path, 'next_action': action})

        def document(name, step, action, *, structured=False):
            """Report a missing or malformed input at its dependent preparation step."""
            try:
                text = safe_path(root, name).read_text(encoding='utf-8')
                if not structured:
                    return text
                data = json.loads(text) if name.endswith('.json') else yaml.load(text, Loader=RunConfigLoader)
                if not isinstance(data, dict):
                    raise ValueError('expected a mapping')
                return data
            except (OSError, ValueError, yaml.YAMLError) as error:
                issue(step, name, f'{action} ({error})')
                return None

        accepted = document(prefix + 'review/final-accepted.json', 'evidence', 'Finish review_repair; do not create a receipt.', structured=True)
        for name in ('review/isa-plan-accepted.json', 'review-results/final.md', 'native-validation/receipt.json', 'mutation/receipt.json',
                     'completion-validation/receipt.json', 'asset-validation/receipt.json'):
            if not safe_path(root, prefix + name).is_file():
                issue('evidence', prefix + name, 'Finish the corresponding evidence stage; do not fabricate this file.')
        report = document('final.md', 'author', 'Create the final review entry point.')
        if report is not None:
            if accepted and accepted.get('summary') and accepted['summary'] not in report:
                issue('author', 'final.md', 'Include the accepted review summary, including unresolved findings.')
            start, end = '<!-- ACT4 pr_series -->', '<!-- /ACT4 pr_series -->'
            if any(report.splitlines().count(marker) != 1 for marker in (start, end)) or report.index(start) > report.index(end):
                issue('author', 'final.md', 'Place one matching pair of pr_series marker lines after the title.')
        plan_name = prefix + 'pr-series/plan.yaml'
        drafts = []
        if (accepted and accepted.get('changed_paths')) or safe_path(root, plan_name).exists():
            plan = document(plan_name, 'author', 'Write independent PR drafts against the accepted changes.', structured=True)
            if plan is not None:
                entries = plan.get('prs')
                if not isinstance(entries, list) or bool(entries) != bool((accepted or {}).get('changed_paths')):
                    issue('author', plan_name, 'List one or more focused PRs for changed source, or [] for no changes.')
                else:
                    for index, entry in enumerate(entries, 1):
                        for name in ('changes.patch', 'message.md'):
                            draft = f'prs/PR-{index:02d}/{name}'
                            drafts.append(draft)
                            if not safe_path(root, draft).is_file():
                                issue('evidence', draft, 'Repeat validate_native_contribution and validate_pr_mutations; do not author generated drafts.')
                        if not isinstance(entry, dict):
                            issue('author', plan_name, f'Provide a mapping for PR-{index:02d}.')
                            continue
                        if entry.get('partial') is True:
                            filename = prefix + f'pr-series/PR-{index:02d}.patch'
                            if not safe_path(root, filename).is_file():
                                issue('author', filename, 'Provide this PR alone against the original imported baseline.')
                        try:
                            render_pr_message(entry.get('title'), entry.get('body'), f'PR-{index:02d}')
                        except ValueError as error:
                            issue('author', plan_name, str(error))
                    if accepted and not any(row['artifact'] == plan_name for row in issues):
                        try:
                            plan_entries(safe_path(root, prefix), accepted)
                        except (ValueError, KeyError, TypeError) as error:
                            issue('author', plan_name, str(error))
        if self.privileged:
            review = prefix + f'reports/{self.suite}_ai_review.yaml'
            data = document(review, 'author', 'Record the final AI review without rewriting earlier stages.', structured=True)
            if data is not None and (not isinstance(data.get('stages'), dict) or not isinstance(data['stages'].get('07_final_report'), dict)):
                issue('author', review, 'Review final evidence and add stages.07_final_report.')
        manifest = prefix + f'reports/{self.suite}_file_manifest.yaml'
        if not safe_path(root, manifest).is_file():
            issue('author', manifest, 'Locate the contribution manifest from preparation. Record report hashes after Check renders the index.')
        return {'ready_for_check': not issues, 'issues': issues, 'next_action': issues[0]['next_action'] if issues else 'Run Check.',
                'generated_by_check': [{'path': 'changes.patch', 'present': safe_path(root, 'changes.patch').is_file()}],
                'hash_after_render': ['final.md', 'changes.patch', *drafts],
                'after_authoring': ['Run Check to render Expert review focus and changes.patch and verify the native drafts and mutation evidence.',
                                    'Once report and patches are stable, record their final hashes in the manifest where required; rerun Check, then Complete.']}
