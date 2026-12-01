"""Workflow gates for independent CASE reproduction and optional rebuilt-DUT validation."""

from glob import escape as glob_escape
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
import yaml

from ucagent import Checker, UCTool

from .case_pack import parse_review_note, review_note_title
from .paths import local_path
from .review_execution import execute_review, first_failure, verify_execution
from .review_intake import case_directory, load_review
from .runner import archived_run
from .waveform import validate_waveform_evidence


def prepare_bug_review(cfg, context):
    """Bind the workflow to an isolated, operator-prepared review, with mode-specific edit scope."""
    plan = load_review(context['WORKSPACE'])
    if plan['dut'] != context['DUT'] or context['OUT'] != 'review':
        raise ValueError('Select the prepared DUT and use --output review')
    dirs = {node: case_directory(plan, node) for node in plan['nodes']}
    reproductions = [folder + '/reproduce.md' for folder in dirs.values()]
    fixes = [folder + '/fix.md' for folder in dirs.values()] if plan['mode'] == 'fix' else []
    allowed = reproductions + fixes
    if plan['mode'] == 'fix':
        allowed.extend('candidate/' + name for name in plan['rtl_inputs'])
    cfg.un_freeze()
    cfg.set_value('write_dirs', [glob_escape(p) for p in allowed])
    # Generic file tools only get the allowlist. Do not chmod the whole workspace:
    # the managed simulator needs to create run directories and native output.
    cfg.set_value('un_write_dirs', ['.ucagent/toffee_ut.key', 'handoff', 'Guide_Doc', 'review-plan.json'])
    for stage in cfg.stage:
        if stage.name == 'reproduce_and_diagnose':
            stage.set_value('output_files', reproductions)
        if stage.name == 'rebuild_and_verify_fix':
            stage.skip = plan['mode'] != 'fix'
    cfg.freeze()
    return {'REVIEW_MODE': plan['mode'], 'REVIEW_PROJECT': plan['project'],
            'REVIEW_CASES': '\n'.join(f'{folder} : {node}' for node, folder in dirs.items()),
            'REVIEW_RTL': '\n'.join(plan['rtl_inputs'])}


def review_decisions(workspace, plan, execution):
    """Check that the reviewer assessed the selected invocation, each original symptom and its oracle."""
    rows = {}
    for node in plan['nodes']:
        path = local_path(workspace, case_directory(plan, node) + '/reproduce.md')
        _, decision = parse_review_note(path.read_text(encoding='utf-8'), path.with_name('report.md'),
                                        plan['dut'], node, 'reproduce')
        if decision.get('replay_run') != execution['run']:
            raise ValueError(f'{path.name}: reference the actual replay run for {node}')
        row = rows[node] = decision['cases'][node]
        if row['same_failure'] and execution['statuses'][node] != plan['nodes'][node]['status']:
            raise ValueError(f'{node}: replay outcome differs from the original')
        if row['same_failure']:
            original = plan['nodes'][node]
            before, after = first_failure(original['failure']), first_failure(execution['failures'][node])
            failed_at = next((p for p in ('setup', 'call', 'teardown') if execution['phases'][node].get(p) == 'failed'), None)
            if not before or before != after or failed_at != original['phase']:
                raise ValueError(f'{node}：复跑的首个诊断与原失败不一致或不足以证明一致。'
                                 f'原先：{str(before)[:350]}；本次：{str(after)[:350]}。'
                                 '分别说明原错误和本次错误，不填写 same_failure: true。')
        if row['verdict'] == 'rtl':
            original = plan['nodes'][node]
            if (not row['same_failure'] or execution['statuses'][node] != 'FAIL' or original['selftest']
                    or original['phase'] != 'call' or not original['native_bound'] or not execution['native_bound'][node]
                    or execution['native_seeds'][node] != plan['seed']
                    or execution['phases'][node] != {'setup': 'passed', 'call': 'failed', 'teardown': 'passed'}):
                raise ValueError(f'{node}: RTL attribution requires the reproduced DUT failure in call, '
                                 'with its original native package, selected seed and clean setup/teardown')
        refs = row.get('refs')
        if not isinstance(refs, list) or not refs:
            raise ValueError(f'{node}: cite the inspected model/test/spec files from the baseline workspace')
        allowed = {'baseline/' + (label[10:] if label.startswith('workspace:') else
                                  (Path(plan['project']) / label).as_posix())
                   for label in plan['source_identity']}
        for name in refs:
            if not isinstance(name, str) or name not in allowed or not local_path(workspace, name).is_file():
                raise ValueError(f'{node}: invalid baseline reference {name}')
        if 'waveform_evidence' in row:
            baseline = Path(workspace) / 'baseline'
            run = (Path('results') / Path(execution['run']).name).as_posix()
            checked = archived_run(baseline, plan['project'], run)
            validate_waveform_evidence(baseline, plan['project'], plan['dut'], checked, [node], row['waveform_evidence'])
    return rows


def review_gate(workspace, phase):
    """Evaluate review progress without launching simulations, rebuilding, or altering evidence."""
    plan = load_review(workspace)
    if phase == 'intake':
        return {'mode': plan['mode'], 'original_run': plan['original_run'], 'nodes': list(plan['nodes'])}
    replay = verify_execution(workspace, 'reproduce')
    decisions = review_decisions(workspace, plan, replay)
    rtl = [n for n, d in decisions.items() if d['verdict'] == 'rtl']
    if phase == 'reproduce':
        return {'replay_run': replay['run'], 'rtl_cases': rtl}
    if phase not in {'fix', 'publish'}:
        raise ValueError(f'Unknown review phase: {phase}')
    result = 'reproduction_only' if plan['mode'] == 'reproduce' else 'no_rtl_fix'
    fixed = None
    if plan['mode'] == 'fix' and rtl:
        if len(rtl) != len(decisions):
            raise ValueError('Mixed diagnoses: prepare a separate fix workspace for the confirmed RTL cases')
        fixed = verify_execution(workspace, 'fix')
        result = 'targeted_pass' if all(fixed['statuses'].get(n) == 'PASS' for n in rtl) else 'still_failing'
    evidence = {'outcome': result, 'replay_run': replay['run'], 'fix_run': fixed['run'] if fixed else None}
    if phase == 'publish':
        for node in decisions:
            name = case_directory(plan, node) + '/fix.md'
            path = local_path(workspace, name)
            if not fixed:
                if path.exists():
                    raise ValueError(f'{name}: no verified RTL fix for this case')
                continue
            _, report = parse_review_note(path.read_text(encoding='utf-8'), path.with_name('report.md'),
                                          plan['dut'], node, 'fix')
            expected = {**evidence, 'nodeid': node,
                        'outcome': 'targeted_pass' if fixed['statuses'][node] == 'PASS' else 'still_failing'}
            if any(report.get(k) != v for k, v in expected.items()):
                raise ValueError(f'{name} must report the verified result: {expected}')
    return evidence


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
                    raise ValueError('Supply an exact selected nodeid and document to check_format')
                if args.document == 'fix' and plan['mode'] != 'fix':
                    raise ValueError('Fix notes require fix mode')
                name = case_directory(plan, args.nodeid) + f'/{args.document}.md'
                path = local_path(self.workspace, name)
                report = path.with_name('report.md')
                parse_review_note(path.read_text(encoding='utf-8'), report, plan['dut'], args.nodeid, args.document)
                return {'ok': True, 'nodeid': args.nodeid, 'path': name,
                        'title': review_note_title(report, plan['dut'], args.document)}
            if args.action == 'fix':
                if plan['mode'] != 'fix':
                    raise ValueError('A reproduce-only workspace cannot build or apply a fix')
                rows = review_decisions(self.workspace, plan, verify_execution(self.workspace, 'reproduce'))
                if any(r['verdict'] != 'rtl' for r in rows.values()):
                    raise ValueError('Fix requires every selected case to have a reproduced RTL diagnosis')
            return execute_review(self.workspace, args.action, timeout=args.timeout, cancelled=self.is_force_exit,
                                  progress=lambda message: self.stream_queue.put(message))
        except (KeyError, ValueError, OSError, TypeError, yaml.YAMLError) as error:
            if action == 'check_format':
                return {'ok': False, 'error_code': 'UT_REVIEW_FORMAT', 'error': str(error)[:2400],
                        'next_action': 'Use the selected CASE path and the template in Guide_Doc/ut-bug-review.md, then check again.'}
            return {'ok': False, 'error_code': 'UT_REVIEW_EXECUTION', 'error': str(error)[:2400],
                    'next_action': 'Inspect the selected case, baseline/candidate inputs and attempt logs; preserve the raw outcome.'}


class ToffeeUTReviewChecker(Checker):
    """Require review-specific receipts independently of the original UT stage progression."""

    def __init__(self, phase, cfg=None):
        """Bind a named review phase without inspecting workspace state during configuration."""
        super().__init__()
        self.phase = phase

    def do_check(self, is_complete=False, **kwargs):
        """Compare the review narrative against immutable input and actual run/build results."""
        try:
            return True, review_gate(self.workspace, self.phase)
        except (ValueError, KeyError, OSError, TypeError, yaml.YAMLError) as error:
            return False, {'error_code': 'UT_REVIEW_EVIDENCE_MISSING', 'error': str(error)[:2400],
                           'next_action': 'Follow Guide_Doc/ut-bug-review.md for this phase; fix the named evidence and recheck.'}
