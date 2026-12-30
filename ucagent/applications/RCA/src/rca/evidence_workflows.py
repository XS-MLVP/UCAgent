"""Operator-scoped UCAgent workflows for claim review and validation of existing fixes."""
import json
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

from ucagent import Checker, UCTool, resolve_agent_config
from .claim_review import AUDIT_SCHEMA, AuditPlan, Contract, Review, adjudicate, inventory
from .claim_review.intent import pending
from toffee_ut.workspace.paths import direct_path, local_path
from .review_reporting import publish, read, verify
from toffee_ut.workspace.write_permissions import require_writable
from .validation import fingerprint
from .validation.attempts import check, validate
from .validation.native import NativeValidation, ValidationPlan


CASE_READ_TOOLS = ('ReadTextFile', 'PathList', 'SearchText', 'FindFiles', 'GetFileInfo')


def _published_links(facts, record):
    # A later authorized fix is outside the original audit snapshot.
    for key, case in facts['cases'].items():
        if 'fix_report' in case and record['cases'].get(key, {}).get('fix_report') is None:
            case['fix_report'] = None


def checked_audit(workspace, project, dut, folder):
    """Rebuild the human decisions against current files and authenticated CASE facts."""
    record = read(workspace, folder / 'evidence.json')
    plan = AuditPlan.model_validate(record['plan'])
    if folder.name != plan.review_id:
        raise ValueError('Review ID differs from the requested publication')
    facts = inventory(workspace, project, dut, plan, schema=record['schema'])
    _published_links(facts, record)
    return verify(workspace, folder, adjudicate(workspace, facts, Review.model_validate(record['review'])))


def bind(workspace, project, dut, cfg, mode):
    """Read the operator plan again on each invocation and bind all derived evidence."""
    return bind_plan(workspace, project, dut, cfg.get_value('runtime_options.ut_evidence_plan', None), mode)


def bind_plan(workspace, project, dut, name, mode):
    """Recreate the same binding for the workflow and offline evidence exchange."""
    path = direct_path(local_path(workspace, name))
    if path.suffix != '.json' or '.ucagent' in path.parts:
        raise ValueError('Select a workspace-relative JSON plan')
    results = direct_path(local_path(workspace, (Path(project) / 'results').as_posix()))
    if mode == 'audit':
        plan = AuditPlan.model_validate_json(path.read_bytes())
        folder = results / 'bug-review' / plan.review_id
        schema = read(workspace, folder / 'evidence.json')['schema'] if folder.is_dir() else AUDIT_SCHEMA
        data = inventory(workspace, project, dut, plan, schema=schema)
        if folder.is_dir():
            _published_links(data, read(workspace, folder / 'evidence.json'))
        value = data
    elif mode == 'validate-fix':
        plan = ValidationPlan.model_validate_json(path.read_bytes())
        folder = results / 'repair-validation' / plan.task_id
        value = NativeValidation(workspace, project, dut, plan)
        if plan.review_id:
            audit = checked_audit(workspace, project, dut, results / 'bug-review' / plan.review_id)
            if audit['status'] == 'incomplete_sources':
                raise ValueError('Resolve unreadable review sources before linking the repair')
            refs = root_selectors(audit, plan.root_id, value.scope['original'])
            if refs != set(plan.triggers) or any(
                    not value.scope['cases'][k].items() <= audit['cases'][k].items() for k in refs):
                raise ValueError('Review root does not match the complete trigger selection')
            value.scope['audit_sha256'] = fingerprint(audit)
        data = value.binding
    else:
        raise ValueError('Select audit or validate-fix')
    token = fingerprint([mode, plan.model_dump(), data])
    return direct_path(folder), value, token


def root_selectors(audit, root_id, original):
    if audit['schema'] >= 5:
        group = audit['attribution'].get(root_id)
        if not group:
            raise ValueError('No independently bound mechanism for this root')
        return set(group['tasks'].get(original, []))
    return {ref for c in audit['review']['claims'] if c['root_id'] == root_id and c['decision'] == 'confirmed'
            for ref in c['case_refs'] if audit['cases'][ref]['original_signature'] == original}


def reviewer_inputs(facts):
    """Show the second reviewer sources and selectors without the operator's answers."""
    if facts.get('schema', 0) < 5:
        return facts
    source = {k: v for k, v in facts.items() if k not in ('independent', 'model_inputs', 'intent_evidence')}
    source['plan'] = {k: v for k, v in facts['plan'].items()
                      if k not in ('operator', 'bindings', 'model_inputs', 'test_checks', 'intent_supplement')}
    if 'intent_evidence' in facts:
        source['design_sources'] = {k: facts['intent_evidence'][k] for k in ('design', 'clarification')}
    source['assignments'] = {k: {'sources': v['sources'], 'cases': v['cases']}
                             for k, v in facts['plan'].get('bindings', {}).items()}
    source['cases'] = {k: {field: value for field, value in row.items()
                           if field not in ('same_native_failure', 'verdict', 'fix_report')}
                       for k, row in facts['cases'].items()}
    source['semantics'] = {'tests': facts['semantics']['tests']}
    if facts['schema'] >= 7:
        # Locations are part of the checklist. Withhold judgments and test rationales.
        operator = facts['plan'].get('operator') or {}
        source['clause_locations'] = {
            key: [dict(path=r['source']['path'], line=r['source']['line']) for r in rules]
            for key, rules in operator.get('clauses', {}).items()
        }
    return source


def configure_delegation(cfg, mode, waveforms):
    """Use the installed Super contract without replacing global queue or retry limits."""
    from .claim_review.protocol import ROLES
    key = 'profile'
    import shlex
    option = 'common.agent.backend.codex.args.extra_args'
    existing = cfg.get_value(option, cfg.get_value('common.agent.cli_backend.extra_args', '')) or ''
    effort = cfg.get_value('common.agent.openai.reasoning_effort', None)
    if effort and 'model_reasoning_effort' not in existing:
        cfg.set_value(option, shlex.join([*shlex.split(existing), '-c',
                                         'model_reasoning_effort=' + json.dumps(effort)]))
    default = 'rca_publisher' if mode == 'audit' else 'rca_validator'
    catalog = {default: dict(system=('核对各原子义务、测试和反证，独占签发并复验。' if mode == 'audit'
                                    else '只验证已授权候选，禁止修改原始审计。'),
                             allowed_tools=[*CASE_READ_TOOLS, 'ReviewEvidence'])}
    if mode == 'audit':
        for name, task in {
            **{'initial_' + role: prompt for role, prompt in ROLES.items()},
            'investigator': '根据证据缺口选择来源、驱动、采样及对照，报告可证伪假设及工具结果。',
            'challenger': '独立寻找相反条款、保持、旁路、不可达条件和无效采样。',
            'reviewer': '独立复核补证的版本、适用范围、测试质量与反证，逐项保留冲突。',
        }.items():
            allowed = ['InitialEvidence' if name.startswith('initial_') else 'InspectEvidence']
            if name in ('investigator', 'challenger'):
                allowed.extend(CASE_READ_TOOLS)
                if waveforms:
                    allowed.append('WaveInfo')
            catalog['rca_' + name] = dict(system=task, allowed_tools=allowed)
        default = 'rca_initial_a'
    cfg.set_value('multi.sub.' + key + 's', catalog)
    cfg.set_value('multi.super.delegation.default_' + key, default)
    stage = 'audit' if mode == 'audit' else 'validate_fix'
    cfg.set_value('multi.super.delegation.stage_' + key + 's', {stage: default})


def prepare(cfg, context, mode):
    workspace = Path(context['WORKSPACE']).resolve()
    if cfg.get_value('runtime_options.ut_authorize_fix', False) is not False:
        raise ValueError('Only toffee-ut:fix accepts ut_authorize_fix')
    if resolve_agent_config(cfg).get_value('agent.backend.key_name') not in {'blank', 'codex', 'langchain', 'opencode'}:
        raise ValueError('Choose a tool-restricted backend: codex, opencode, langchain, or blank')
    timeout = cfg.get_value('runtime_options.ut_timeout', 1200)
    if type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError('ut_timeout must be 1 to 3600 seconds')
    folder, data, token = bind(workspace, context['OUT'], context['DUT'], cfg, mode)
    require_writable(workspace, cfg, [folder], tree=True)
    tools = [*CASE_READ_TOOLS, 'ReviewEvidence', 'CurrentTips', 'RoleInfo', 'Status', 'Detail', 'Check',
             'Complete', 'SetCurrentStageJournal', 'StageJournal', 'Exit']
    if mode == 'audit':
        tools.extend(['InitialEvidence', 'InspectEvidence'])
    if mode == 'audit' and data['plan']['waveforms']:
        tools.append('WaveInfo')
    panel_digest = None
    if mode == 'audit' and cfg.get_value('runtime_options.agent_mode', 'single') == 'multi':
        manifest = cfg.get_value('runtime_options.ut_panel_binding', None)
        if manifest:
            panel_digest = sha256(panel_bytes(workspace, manifest)).hexdigest()
    cfg.un_freeze()
    cfg.set_value('runtime_options.ut_panel_digest', panel_digest)
    configure_delegation(cfg, mode, mode == 'audit' and data['plan']['waveforms'])
    cfg.set_value('runtime_options.ut_evidence_mode', mode)
    cfg.set_value('runtime_options.ut_evidence_binding', token)
    cfg.set_value('runtime_options.required_mcp_tools', ['ReviewEvidence', 'Check'])
    cfg.set_value('tools.selected_tools', tools)
    cfg.set_value('tools.mcp_only', True)
    cfg.set_value('manager_tools', [])
    cfg.set_value('skill.enabled' if cfg.get_value('skill.enabled', None) is not None else 'skill.use_skill', False)
    cfg.set_value('vmanager.progress_file', f'rca-{mode}-{token[:24]}.json')
    cfg.freeze()
    return {'UT_EVIDENCE_ID': folder.name}


def prepare_audit(cfg, context):
    return prepare(cfg, context, 'audit')


def prepare_validation(cfg, context):
    return prepare(cfg, context, 'validate-fix')


def bound(workspace, project, dut, cfg):
    mode = cfg.get_value('runtime_options.ut_evidence_mode')
    folder, value, token = bind(workspace, project, dut, cfg, mode)
    if token != cfg.get_value('runtime_options.ut_evidence_binding'):
        raise ValueError('Task inputs changed. Resolve a new operator selection.')
    return folder, value


def panel_bytes(workspace, path):
    source = direct_path(local_path(workspace, path))
    if source.suffix != '.json' or '.ucagent' in source.parts:
        raise ValueError('Select a workspace-relative ABC manifest')
    return source.read_bytes()


def check_panel(workspace, value, cfg):
    """Only operator-pinned ABC results can satisfy the managed publication gate."""
    from .claim_review.receipts import verify_binding
    if cfg.get_value('runtime_options.agent_mode', 'single') == 'multi':
        path = cfg.get_value('runtime_options.ut_panel_binding', None)
        if not path:
            raise ValueError('Missing operator-pinned ABC binding')
        raw = panel_bytes(workspace, path)
        if sha256(raw).hexdigest() != cfg.get_value('runtime_options.ut_panel_digest', None):
            raise ValueError('ABC manifest changed after task preparation')
        manifest = json.loads(raw)
        verify_binding(workspace, value, manifest, cfg.get_value('runtime_options.ut_evidence_binding'))


def checked(workspace, project, dut, folder, value):
    if isinstance(value, NativeValidation):
        return check(value, folder)
    record = checked_audit(workspace, project, dut, folder)
    if record['schema'] < AUDIT_SCHEMA:
        value = inventory(workspace, project, dut, AuditPlan.model_validate(value['plan']), schema=record['schema'])
    if any(record.get(key) != expected for key, expected in value.items()):
        raise ValueError('Review plan differs from the pinned task')
    return record


class InspectArgs(Contract):
    action: Literal['inspect'] = 'inspect'


class InspectEvidence(UCTool):
    """No publish, validation, arbitrary command or path argument."""
    name: str = 'InspectEvidence'
    description: str = 'Inspect the bound audit materials without operator verdicts. Read only.'
    args_schema: type[Contract] = InspectArgs
    workspace: str
    project: str
    dut: str
    cfg: Any

    def _run(self, action='inspect', run_manager=None):
        InspectArgs(action=action)
        _, value = bound(Path(self.workspace).resolve(), self.project, self.dut, self.cfg)
        if isinstance(value, NativeValidation) or value.get('schema', 0) < 5:
            raise ValueError('Requires a current blind audit')
        return dict(ok=True, inputs=reviewer_inputs(value))


class InitialEvidence(InspectEvidence):
    """First-pass projection hides design supplements and their attachments."""
    name: str = 'InitialEvidence'
    description: str = 'Inspect only an original audit. Supplementary plans are not accepted.'

    def _run(self, action='inspect', run_manager=None):
        InspectArgs(action=action)
        _, value = bound(Path(self.workspace).resolve(), self.project, self.dut, self.cfg)
        if (isinstance(value, NativeValidation) or value.get('schema', 0) < 5
                or value.get('intent_evidence') or value['plan'].get('intent_supplement')):
            raise ValueError('Initial review requires a separate original plan')
        return dict(ok=True, inputs=reviewer_inputs(value))


class EvidenceArgs(Contract):
    action: Literal['inspect', 'citations', 'preflight', 'publish', 'validate', 'retry', 'verify']
    review: Review | None = None


class ReviewEvidence(UCTool):
    """One tool with operator-controlled mode and no general write or command API."""
    name: str = 'ReviewEvidence'
    description: str = ('Inspect the pinned plan. In audit, check citations and preflight a review before publish. '
                        'In validate-fix, validate resumes checkpoints and retry starts a new attempt. '
                        'Verify only reads existing evidence.')
    args_schema: type[Contract] = EvidenceArgs
    workspace: str
    project: str
    dut: str
    cfg: Any

    def _run(self, action, review=None, run_manager=None):
        try:
            workspace = Path(self.workspace).resolve()
            args = EvidenceArgs(action=action, review=review)
            def resolve():
                return bound(workspace, self.project, self.dut, self.cfg)
            folder, value = resolve()
            native = isinstance(value, NativeValidation)
            if action == 'inspect':
                return {'ok': True, 'inputs': value.binding if native else reviewer_inputs(value)}
            if action in ('citations','preflight','publish') and not native and args.review and value['schema']>=9:
                from .claim_review.citations import review_citations
                report=review_citations(workspace,value,args.review)
                if action=='citations' or report['issues']:
                    return dict(ok=not report['issues'],citations=report,status=report['status'])
            if action == 'preflight' and not native and args.review:
                record = adjudicate(workspace, value, args.review)
                return dict(ok=True, status='draft', assessment=record['assessment'],
                            decisions=record.get('decisions'),
                            triage_summary=record.get('triage_summary'), **pending(record))
            if action == 'verify':
                if not native:
                    check_panel(workspace, value, self.cfg)
                record = checked(workspace, self.project, self.dut, folder, value)
            else:
                require_writable(workspace, self.cfg, [folder], tree=True)
                if native and action in {'validate', 'retry'} and not args.review:
                    record = validate(value, folder, fresh=action == 'retry', rebind=lambda: resolve()[1],
                                      timeout=self.cfg.get_value('runtime_options.ut_timeout', 1200),
                                      cancelled=self.is_force_exit, progress=self.stream_queue.put)
                elif not native and action == 'publish' and args.review:
                    check_panel(workspace, value, self.cfg)
                    record = adjudicate(workspace, value, args.review)
                    resolve()
                    if not folder.exists():
                        publish(workspace, folder, record)
                    verify(workspace, folder, record)
                else:
                    raise ValueError('Action or payload outside selected workflow')
            if native:
                folder = folder / record['start']['attempt'] / 'report'
            return dict(ok=True, status=record['status'], report=(folder / 'index.html').relative_to(workspace).as_posix(),
                        decisions=record.get('decisions'),
                        probe_only=record.get('scope', {}).get('probe_only', False),
                        confirmation_eligible=record.get('confirmation_eligible'),
                        evidence=fingerprint(record), lifecycle=record.get('lifecycle'), full=record.get('full'),
                        targeted=record.get('targeted'), **pending(record))
        except (KeyError, TypeError, ValueError, OSError) as error:
            return dict(ok=False, error=str(error)[:2400])


class RCAEvidenceChecker(Checker):
    """Never creates runs, compiles RTL or accepts an unverified cache."""
    def __init__(self, project, dut, cfg=None):
        super().__init__()
        self.project, self.dut, self.cfg = project, dut, cfg

    def do_check(self, is_complete=False, **kwargs):
        """Verify the pinned publication and all referenced CASE and run receipts."""
        try:
            workspace = Path(self.workspace).resolve()
            folder, value = bound(workspace, self.project, self.dut, self.cfg)
            if not isinstance(value, NativeValidation):
                check_panel(workspace, value, self.cfg)
            record = checked(workspace, self.project, self.dut, folder, value)
            return True, dict(status=record['status'], evidence=fingerprint(record))
        except (KeyError, TypeError, ValueError, OSError) as error:
            return False, dict(error_code='UT_REVIEW_EVIDENCE', error=str(error)[:2400])
