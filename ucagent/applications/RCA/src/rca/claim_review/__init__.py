"""Review independent documents against exact, signed ToffeeUT CASE publications."""
from rca.run_records import reference as run_reference
import hashlib
from collections import Counter
from pathlib import Path
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from rca.case_review import publication_id
from rca.case_review import select_history, verified_publications
from toffee_ut.workspace.paths import direct_path, local_path, digest
from rca.case_review import first_failure
from rca.run_records import archived_run
from .oracle_probe import inspect_probe
from .transactions import TransactionCheck
from .premise import PremiseCheck
from .isolation import IsolationCheck
from .progress_proof import ProgressProof
from .selector_scope import ScopeCheck
from .source_context import source_context
from .semantics import inspect_claims, span_key, split_claims
from ..validation import fingerprint
from ..validation.oracle import load_json, verify_diagnostic
from toffee_ut.simulation.waveform import validate_waveform_evidence

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Id = Annotated[str, StringConstraints(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$')]


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class OracleProbe(Contract):
    workspace: Text
    run: Text
    line: int = Field(ge=1)
    controls: list[Text] = Field(min_length=1)


class ClaimBinding(Contract):
    sources: list[Text] = Field(min_length=1)
    cases: list[Text]
    stimulus: Text
    observed: Text
    expected: Text
    spec_path: Text
    spec_line: int = Field(ge=1)
    version: Text
    applicability: Text
    derivation: Text
    adopted: bool
    signal: Id | None = None
    failure_mode: Id | None = None


class Citation(Contract):
    path: Text
    line: int = Field(ge=1)
    quote: Text


class ClauseReview(Contract):
    """Effect of an original clause on this particular expectation."""
    source: Citation
    version: Text
    applicability: Text
    effect: Literal['requires_expected', 'allows_observed', 'unspecified', 'inapplicable', 'unresolved']


class OperatorReview(Contract):
    reviewer: Id
    clauses: dict[Id, list[ClauseReview]]


class ModelInput(Contract):
    request: Text
    receipt: Text
    receipt_sha256: Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{64}$')]


class IntentSource(Contract):
    """A separately archived source, pinned by revision, bytes and exact lines."""
    path: Text
    url: Text
    revision: Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{40}$')]
    sha256: Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{64}$')]
    lines: list[Annotated[int, Field(ge=1)]] = Field(min_length=1)


class IntentSupplement(Contract):
    previous_review_id: Id
    previous_evidence: Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{64}$')]
    claim_id: Id
    design: IntentSource
    clarification: IntentSource


class ReferenceTarget(Contract):
    """An exact physical range or an unambiguous registered anchor."""
    path: Text | None = None
    line: int | None = Field(default=None, ge=1)
    end: int | None = Field(default=None, ge=1)
    anchor: Text | None = None

    @model_validator(mode='after')
    def exact(self):
        if self.anchor:
            if self.line is not None or self.end is not None:
                raise ValueError('An anchor cannot replace a supplied line')
        elif not self.path or not self.line or (self.end is not None and self.end < self.line):
            raise ValueError('Specify path and an exact range or a named anchor')
        return self


class ClauseDependency(Contract):
    source: Citation
    target: ReferenceTarget


Pin = Annotated[str, StringConstraints(pattern=r'^[a-zA-Z_]\w{0,127}$')]


class InterfaceRange(Contract):
    path: Text
    line: int = Field(ge=1)
    end: int = Field(ge=1)


class InterfaceContract(Contract):
    """Ports and exact source alternatives, independent of any assessment."""
    context: list[InterfaceRange] = Field(default_factory=list, max_length=128)
    inputs: list[Pin] = []
    outputs: list[Pin] = []
    producer: list[Citation] = []
    consumer: list[Citation] = []
    timing_source: list[Citation] = []


class ReferenceLimits(Contract):
    max_depth: int = Field(default=3, ge=1, le=8)
    max_lines: int = Field(default=512, ge=1, le=4096)
    max_chars: int = Field(default=64000, ge=1, le=512000)
    max_refs: int = Field(default=128, ge=1, le=1024)


class PathCheck(Contract):
    """A necessary condition on one documented producer-to-consumer route."""

    condition: PremiseCheck
    producer: Citation
    consumer: Citation
    links: list[Citation] = Field(default_factory=list, max_length=64)

    @model_validator(mode='after')
    def integration_only(self):
        if self.condition.scope != 'integration':
            raise ValueError('Path checks require an integration predicate')
        refs = [(v.path, v.line) for v in (self.producer, *self.links, self.consumer)]
        if len(set(refs)) != len(refs):
            raise ValueError('Distinct path evidence locations required')
        return self


class AuditPlan(Contract):
    path_checks: dict[Text, PathCheck] = {}
    source_roles: dict[Text, Literal['architecture', 'module', 'interface', 'design_intent']] = {}
    claim_scopes: dict[Id, Literal['unit', 'integration']] = {}
    premise_checks: dict[Text, PremiseCheck] = {}
    reference_limits: ReferenceLimits | None = None
    clause_dependencies: list[ClauseDependency] = []
    interface_contracts: dict[Text, InterfaceContract] = {}
    scope_checks: dict[Text, ScopeCheck] = {}
    intent_supplement: IntentSupplement | None = None
    operator: OperatorReview | None = None
    model_inputs: dict[Id, ModelInput] = {}
    progress_proofs: dict[Text, ProgressProof] = {}
    isolation_checks: dict[Text, IsolationCheck] = {}
    transactions: dict[Text, TransactionCheck] = {}
    interface_rtl: list[Text] = []
    interface_anchor: Text | None = None
    intervention_evidence: dict[Id, list[Text]] = {}
    trace_signals: dict[Id, Text] = {}
    semantic_review: bool = False
    markdown_sections: bool = False
    triage: bool = False
    observations: list[Text] = []
    bindings: dict[Id, ClaimBinding] = {}
    test_checks: dict[Text, dict[Text, Text]] = {}
    review_id: Id
    documents: list[Text] = []
    specifications: list[Text]
    rtl: list[Text] = []
    cases: list[Text] = []
    waveforms: bool = False
    oracle_diagnostics: dict[Text, Text] = {}
    oracle_probes: dict[Text, OracleProbe] = {}


class InterfaceReview(Contract):
    """Evidence for the sampled transaction, independent of its pytest outcome."""
    stimulus: Literal['reachable', 'invalid', 'unknown']
    producer: Citation
    observation: Literal['consumed', 'required_output', 'inactive', 'unknown']
    consumer: Citation
    timing: Literal['sampled', 'deadline', 'extra_response', 'nonprogress', 'invalid', 'unknown']
    timing_source: Citation
    reasoning: Text


class Assessment(Contract):
    clauses: list[ClauseReview]
    checks: dict[Text, InterfaceReview] = {}


class Claim(Contract):
    claim_id: Id
    sources: list[Citation] = Field(min_length=1)
    spec: list[Citation]
    expected: Text
    observed: Text
    stimulus: Text
    fixture: Text
    oracle: Text
    sampling: Text
    case_refs: list[Text]
    decision: Literal['assess', 'confirmed', 'refuted', 'inconclusive'] = 'assess'
    rationale: Text
    counterevidence: list[Citation] = []
    gaps: list[Text] = []
    next_action: Text
    root_id: Id | None = None


class Root(Contract):
    root_id: Id
    rtl: Citation
    mechanism: Text
    alternatives: list[Text] = Field(min_length=1)


class TestReview(Contract):
    source: Citation
    test_expected: Text
    validity: Literal['valid', 'invalid', 'uncertain']
    rationale: Text


class TriageGroup(Contract):
    group_id: Id
    claim_ids: list[Id] = Field(min_length=1)
    disposition: Literal['supported_candidate', 'likely_test_issue', 'unsupported', 'unresolved']
    mechanism: Text
    evidence: list[Citation] = Field(min_length=1)
    gaps: list[Text] = Field(min_length=1)


class Review(Contract):
    reviewer: Id | None = None
    assessments: dict[Id, Assessment] = {}
    claims: list[Claim]
    test_reviews: dict[Text, TestReview] = {}
    excluded_sections: dict[Text, Text] = {}
    roots: list[Root] = []
    excluded: dict[Text, Text] = {}
    waveforms: dict[Text, dict] = {}
    triage_groups: list[TriageGroup] = []


def distinct(items, description):
    if len(items) != len(set(items)):
        raise ValueError(f'Duplicate {description}')


def case_facts(workspace, project, dut, selectors, *, audit_detail=False, independent=False):
    """Keep the archived failure, the independent replay and its human verdict separate."""
    facts = {}
    if not selectors:
        return facts
    selected = select_history(workspace, project, dut, selectors)
    for selector, (node, (record, issue)) in zip(selectors, selected.items(), strict=True):
        replay, _ = verified_publications(workspace, project, record, issue, node)
        checked = archived_run(workspace, project, record['run'], current=False, historical=True)
        row = checked['cases']['cases'][node]
        failure = first_failure(row['phases'].get('call', {}).get('failure', ''))
        execution = replay['execution'] if replay else None
        reproduced = bool(execution and (independent or replay['decision'].get('same_failure') is True)
                       and row['status'] == 'FAIL' and not row['selftest'] and row['native_duts']
                       and row.get('declared_native_seed') == record['seed'] == execution['seed']
                       and execution['native_seeds'][node] == record['seed'] and execution['native_bound'][node]
                       and execution['statuses'][node] == 'FAIL' and failure
                       and first_failure(execution['failures'][node]) == failure
                       and execution['phases'][node] == {k: v['outcome'] for k, v in row['phases'].items()}
                       == {'setup': 'passed', 'call': 'failed', 'teardown': 'passed'})
        matched = reproduced and replay['decision'] == {'verdict': 'rtl', 'same_failure': True}
        facts[selector] = dict(nodeid=node, run=record['run'], original_signature=run_reference(record),
            report=(Path(project) / issue['path']).as_posix(), report_sha256=issue['report_sha256'],
            seed=record['seed'], status=row['status'], phases={k: v['outcome'] for k, v in row['phases'].items()},
            native_classes=[item['class'] for item in row['native_duts']], source_scope_id=fingerprint(record['source_after']),
            first_failure=fingerprint(failure) if failure else None, same_native_failure=matched,
            replay_signature=execution['run_signature'] if execution else None,
            publication=publication_id(replay) if replay else None, verdict=replay['decision'] if replay else None,
            waveforms=[(Path(project) / item['path']).as_posix() for item in row['waveforms']])
        if audit_detail or independent:
            facts[selector]['reproduced_failure'] = reproduced
        if audit_detail:
            facts[selector]['source_context'] = source_context(workspace, project, node, record['source_after'])
    return facts


def report_sections(lines):
    """Locate explicit bug labels. Unstructured text remains available for manual splitting."""
    marker = re.compile(r'^\s*(?:#{1,6}\s*|[-*]\s+)?(?:\*\*)?(?:bug|claim|问题|缺陷)[\s#:_-]*\d+', re.I)
    starts = []
    fence = None
    for number, line in enumerate(lines, 1):
        if line.lstrip().startswith(('```', '~~~')):
            token = line.lstrip()[:3]
            if not fence or fence == token:
                fence = None if fence else token
        elif not fence and marker.match(line):
            starts.append(number)
    return [dict(line=start, end=end - 1, title=lines[start - 1].strip()[:240])
            for start, end in zip(starts, starts[1:] + [len(lines) + 1])]


def markdown_report_sections(lines):
    """Preserve Markdown blocks and explicit claim labels, including preamble text."""
    starts = {section['line'] for section in report_sections(lines)}
    first = next((number for number, line in enumerate(lines, 1) if line.strip()), None)
    if first is None:
        return []
    starts.add(first)
    fence = None
    for number, line in enumerate(lines, 1):
        stripped = line.lstrip()
        if stripped.startswith(('```', '~~~')):
            if not fence or stripped.startswith(fence):
                fence = None if fence else stripped[:3]
        elif not fence and re.match(r'^#{1,6}\s+', stripped):
            starts.add(number)
    starts = sorted(starts)
    return [dict(line=start, end=end - 1, title=lines[start - 1].strip()[:240])
            for start, end in zip(starts, starts[1:] + [len(lines) + 1])]


AUDIT_SCHEMA = 9


def inventory(workspace, project, dut, plan, *, schema=AUDIT_SCHEMA, preparing=False):
    """Index free text, Markdown and JSON by physical line, preserving duplicate sources."""
    if schema not in range(1, AUDIT_SCHEMA + 1):
        raise ValueError('Unsupported audit schema')
    if schema < 5 and (plan.operator or plan.progress_proofs or plan.isolation_checks or plan.model_inputs
                       or plan.intent_supplement):
        raise ValueError('Use audit schema 5 for independent evidence')
    if schema < 9 and plan.path_checks:
        raise ValueError('Independent path checks require audit schema 9')
    if plan.path_checks and not (plan.interface_anchor and plan.interface_rtl):
        raise ValueError('Select the corresponding DUT and registered companion RTL')
    for selector, path_check in plan.path_checks.items():
        local = plan.premise_checks.get(selector)
        if local is None or local.scope != 'unit':
            raise ValueError('Pair the path condition with a unit premise')
        if local.model_dump(exclude={'scope','requires'}) != path_check.condition.model_dump(exclude={'scope','requires'}):
            raise ValueError('Unit and path must refer to the same observed event window')
        def samples(condition):
            return {(v.pin, v.offset, v.phase or condition.phase, v.value) for v in condition.requires}
        if not samples(path_check.condition) - samples(local):
            raise ValueError('A path must add a distinct requirement')
    if schema < 8 and (plan.source_roles or plan.claim_scopes or plan.premise_checks):
        raise ValueError('Premises, scope and authority declarations require audit schema 8')
    if plan.source_roles.keys() - set(plan.specifications):
        raise ValueError('Only registered specification sources may define a duty')
    if plan.claim_scopes.keys() - plan.bindings.keys():
        raise ValueError('Select scope for a registered claim')
    intent_files = set()
    if plan.intent_supplement:
        intent_files = {plan.intent_supplement.design.path, plan.intent_supplement.clarification.path}
    for name, role in plan.source_roles.items():
        if (name in intent_files) != (role == 'design_intent'):
            raise ValueError('Design intent requires verified source and independent clarification')
    if schema < 7 and (plan.reference_limits or plan.clause_dependencies or plan.interface_contracts or
                       any(getattr(x, 'response_mode', 'ready_valid') != 'ready_valid' for x in plan.transactions.values())):
        raise ValueError('Contract evidence and valid-only response checks require audit schema 7')
    if plan.interface_contracts.keys() - set(plan.cases):
        raise ValueError('Unknown CASE in interface contracts')
    if schema < 6 and plan.scope_checks:
        raise ValueError('Scope comparisons require audit schema 6')
    for checks in (plan.progress_proofs, plan.isolation_checks, plan.scope_checks, plan.premise_checks):
        if checks and (not plan.waveforms or not checks.keys() <= set(plan.cases)):
            raise ValueError('Select a signed CASE and enable waveforms for each proof')
    if schema < 4 and (plan.interface_rtl or plan.interface_anchor or plan.transactions):
        raise ValueError('Interface and transaction evidence requires audit schema 4')
    if bool(plan.interface_rtl) != bool(plan.interface_anchor):
        raise ValueError('Pin interface RTL together with its matching DUT source')
    if plan.transactions and (not plan.waveforms or not plan.transactions.keys() <= set(plan.cases)):
        raise ValueError('Enable waveforms and select each transaction CASE')
    cases = case_facts(workspace, project, dut, plan.cases, audit_detail=schema >= 4, independent=schema >= 5)
    if not plan.documents:
        if not cases:
            raise ValueError('Select original reports or ToffeeUT CASEs')
        plan = plan.model_copy(update={'documents': [case['report'] for case in cases.values()]})
    paths = plan.documents + plan.specifications + plan.rtl + plan.observations
    if plan.interface_anchor:
        paths += [plan.interface_anchor, *plan.interface_rtl]
    distinct(paths, 'source or independent specification')
    files = {}
    for name in paths:
        path = direct_path(local_path(workspace, name))
        if schema >= 4 and name in plan.specifications and path.name.lower() == 'catalog.json':
            raise ValueError('Cite an original standard clause, not its provenance catalog')
        if name in [plan.interface_anchor, *plan.interface_rtl] and path.suffix.lower() not in {'.sv', '.v', '.svh', '.vh'}:
            raise ValueError('Interface evidence must be RTL')
        if (path.relative_to(workspace).as_posix() != name or '.ucagent' in path.parts
                or (path.suffix.lower() not in {'.md', '.txt', '.rst', '.adoc', '.json', '.log', '.v', '.sv', '.vh', '.svh', '.yaml', '.yml'}
                    and not (name in plan.observations and path.suffix.lower() in {'.py', '.xml'})
                    and not (plan.intent_supplement and name == plan.intent_supplement.design.path
                             and path.suffix.lower() in {'.scala', '.bsv', '.vhd', '.vhdl'}))):
            raise ValueError(f'Unsupported review source {name}')
        try:
            if schema >= 3 and (path.stat().st_nlink != 1 or not path.is_file()):
                raise ValueError('Review documents require a unique local file')
            content = path.read_bytes()
            lines = content.decode('utf-8').splitlines()
        except (FileNotFoundError, PermissionError, UnicodeDecodeError) as error:
            if schema < 3 or name not in plan.documents or path.name == 'toffee_report.json':
                raise
            files[name] = dict(error=type(error).__name__, sections=[], lines=None,
                               sha256=digest(path) if isinstance(error, UnicodeDecodeError) else None)
            continue
        if schema >= 3 and path.name == 'toffee_report.json':
            report = load_json(path)
            tests = report.get('tests')
            if not isinstance(tests, list) or not tests or not all(isinstance(row, dict) and row.get('nodeid') for row in tests):
                raise ValueError('Missing or invalid Toffee test collection')
        files[name] = dict(sha256=hashlib.sha256(content).hexdigest(), lines=len(lines),
                           headings=[i for i, line in enumerate(lines, 1)
                                     if re.match(r'^\s*(?:#|BUG[-_ ]|问题|缺陷|Claim)', line, re.I)])
        if schema >= 2 and name in plan.specifications and any(files[n]['sha256'] == files[name]['sha256'] for n in plan.documents):
            raise ValueError('Independent specification duplicates a report')
        if schema >= 2 and name in plan.documents:
            sections = markdown_report_sections(lines) if plan.markdown_sections else report_sections(lines)
            if schema >= 3 and not sections:
                sections = [dict(line=i, end=i, title=line.strip()[:240]) for i, line in enumerate(lines, 1)
                            if line.strip() and not line.startswith('    ')]
            files[name]['sections'] = split_claims(lines) if plan.semantic_review else sections
    if schema >= 8:
        # A copied testcase, companion or implementation cannot attest its own contract.
        nonrules = {files[p]['sha256'] for p in plan.observations + plan.rtl + plan.interface_rtl}
        for name in plan.specifications:
            if files[name]['sha256'] in nonrules:
                raise ValueError('A contract duplicates observation or implementation evidence')
            if name not in intent_files and Path(name).suffix.lower() in {'.sv', '.v', '.svh', '.vh'}:
                raise ValueError('Use a separate obligation, not a raw RTL implementation')
    if plan.interface_anchor:
        anchor = plan.interface_anchor
        expected = files[anchor]['sha256']
        matches = [p for p in plan.rtl if Path(p).name == Path(anchor).name and files[p]['sha256'] == expected]
        if len(matches) != 1 or Path(anchor).stem != dut:
            raise ValueError('Companion DUT must match the selected top RTL by name and content')
    if schema >= 2:
        for case in cases.values():
            relative = case['nodeid'].partition('::')[0]
            name = (Path(project) / relative).as_posix()
            path = direct_path(local_path(workspace, name))
            original = archived_run(workspace, project, case['run'], current=False, historical=True)['record']
            if plan.interface_anchor and original['source_after'].get('workspace:' + matches[0]) != expected:
                raise ValueError('Interface companion differs from the signed DUT')
            if path.is_file() and digest(path) == original['source_after'].get(relative):
                if name in paths:
                    raise ValueError('Test sources cannot double as independent review documents')
                files[name] = dict(sha256=digest(path), lines=len(path.read_text().splitlines()))
            if schema >= 4:
                case['signed_rtl'] = [p for p in plan.rtl
                                      if original['source_after'].get('workspace:' + p) == files[p]['sha256']]
                for helper in case['source_context']['helper_refs']:
                    if helper['path'] not in files:
                        file = direct_path(local_path(workspace, helper['path']))
                        files[helper['path']] = dict(sha256=digest(file), lines=len(file.read_text().splitlines()))
                    if helper['path'] in plan.specifications:
                        raise ValueError('Test helpers cannot serve as independent specifications')
    interventions = {}
    if plan.intervention_evidence:
        from ..interventions import reconcile
        interventions = {root: reconcile(workspace, paths) for root, paths in plan.intervention_evidence.items()}
    serialized = plan.model_dump()
    for field in ('path_checks', 'premise_checks', 'source_roles', 'claim_scopes', 'reference_limits', 'clause_dependencies', 'interface_contracts', 'scope_checks', 'intent_supplement', 'operator', 'model_inputs', 'progress_proofs', 'isolation_checks',
                  'transactions', 'interface_anchor', 'interface_rtl',
                  'bindings', 'test_checks', 'trace_signals', 'semantic_review', 'intervention_evidence',
                  'markdown_sections', 'triage', 'observations'):
        if not serialized[field]:
            serialized.pop(field)
    if schema < 3:
        for selector, case in cases.items():
            run = archived_run(workspace, project, case['run'], current=False, historical=True)
            detail = first_failure(run['cases']['cases'][case['nodeid']]['phases'].get('call', {}).get('failure', ''))
            if detail:
                location = (Path(detail[1][0]).name, detail[1][1]) if detail[1] else None
                case['first_failure'] = fingerprint((detail[0], location))
    if schema >= 3:
        for selector, case in cases.items():
            run = archived_run(workspace, project, case['run'], current=False, historical=True)
            detail = run['cases']['cases'][case['nodeid']]['phases'].get('call', {}).get('failure', '')
            failure = first_failure(detail)
            case['assertion'] = list(failure[0]) if failure else []
            case['location'] = list(failure[1]) if failure and failure[1] else None
            case['signed_xml'] = 'junit.xml' in run['record']['files']
            if schema >= 6:
                from .packet import native_context
                case['evidence_context'] = native_context(
                    workspace, project, dut, run, case['nodeid'], waveforms=plan.waveforms)
            if selector in plan.premise_checks:
                from .premise import verify_premise
                case['premise_check'] = verify_premise(workspace, project, dut, run, case, plan.premise_checks[selector])
            if selector in plan.path_checks:
                from .domains import verify_path
                case['path_check'] = verify_path(workspace, project, dut, run, case,
                                                 plan.path_checks[selector], plan.interface_rtl, files)
            if selector in plan.scope_checks:
                from .selector_scope import verify_scope
                case['scope_check'] = verify_scope(workspace, project, dut, run, case, plan.scope_checks[selector])
            if selector in plan.transactions:
                from .assessment import transaction_facts
                case['transactions'] = transaction_facts(workspace, project, dut, run, case, plan.transactions[selector])
            if selector in plan.progress_proofs:
                from .progress_proof import verify_progress
                case['progress_proof'] = verify_progress(workspace, project, dut, run, case,
                                                         plan.progress_proofs[selector])
            if selector in plan.isolation_checks:
                from .isolation import verify_isolation
                case['isolation'] = verify_isolation(workspace, project, dut, run, case,
                                                     plan.isolation_checks[selector])
            case['fix_report'] = str(Path(case['report']).with_name('fix.md')) if (workspace / case['report']).with_name('fix.md').is_file() else None
    if not plan.oracle_diagnostics:
        serialized.pop('oracle_diagnostics')
    if not plan.oracle_probes:
        serialized.pop('oracle_probes')
    for selector, probe in plan.oracle_probes.items():
        if selector not in cases or selector in plan.oracle_diagnostics:
            raise ValueError('Select one Oracle diagnostic per CASE')
        case = cases[selector]
        case['oracle_diagnostic'] = inspect_probe(workspace, project, case, probe)
    for selector, name in plan.oracle_diagnostics.items():
        if selector not in cases:
            raise ValueError('Oracle diagnostic requires an explicit CASE binding')
        path = direct_path(local_path(workspace, name))
        data = verify_diagnostic(load_json(path), workspace)
        target = data['control_target']
        rows = [row for task in target.get('tasks', []) for row in task['cases']] or target.get('cases') or [target]
        nodes = {row.get('nodeid') or row.get('case_id') for row in rows}
        case = cases[selector]
        if case['nodeid'] not in nodes or case['seed'] != data['seed']:
            raise ValueError('Oracle diagnostic does not match the CASE and seed')
        original = archived_run(workspace, project, case['run'], current=False, historical=True)['record']
        rtl = {key.removeprefix('workspace:'): sha for key, sha in original['source_after'].items()
               if key.startswith('workspace:') and Path(key).suffix in {'.v', '.sv', '.vh', '.svh'}}
        control = Path(data['diagnostic_scope']['control_root'])
        observed = {Path(item['path']).relative_to(control).as_posix(): item['sha256']
                    for item in data['rtl']['control_files']}
        if observed != rtl or not rtl:
            raise ValueError('Oracle diagnostic differs from the signed RTL closure')
        if schema >= 2:
            changed = data['diagnostic_scope']['changed_files']
            signed = original['source_after']
            for changed_file in changed:
                relative = Path(changed_file).relative_to(project).as_posix()
                if (not relative.endswith('.py') or digest(control / changed_file) != signed.get(relative)):
                    raise ValueError('Original oracle is not part of the signed Python test inputs')
            if not any(Path(p).relative_to(project).as_posix() == case['nodeid'].partition('::')[0] for p in changed):
                raise ValueError('This CASE does not use the selected oracle test file')
        case['oracle_diagnostic'] = dict(status=data['status'], path=name, sha256=digest(path), grade='external')
    facts = dict(kind='audit', schema=schema, project=project, dut=dut, plan=serialized, files=files, cases=cases)
    if interventions:
        facts['interventions'] = interventions
    if plan.semantic_review or schema >= 4:
        facts['semantics'] = inspect_claims(workspace, facts, plan)
    if plan.trace_signals:
        from .rtl_trace import drivers
        if not plan.trace_signals.keys() <= plan.bindings.keys():
            raise ValueError('Bind every traced claim before selecting its observed output')
        for case in cases.values():
            original = archived_run(workspace, project, case['run'], current=False, historical=True)['record']
            if any(original['source_after'].get('workspace:' + p) != files[p]['sha256'] for p in plan.rtl):
                raise ValueError('Trace inputs differ from the signed RTL')
        facts['drivers'] = drivers(dut, {p: (workspace / p).read_text() for p in plan.rtl})
    if schema >= 7:
        from .coverage import collect_contracts
        facts['contracts'] = collect_contracts(workspace, facts, plan)
    if schema >= 5:
        from .independent import bind_operator, bind_models
        if plan.intent_supplement:
            from .intent import bind_supplement
            facts['intent_evidence'] = bind_supplement(workspace, facts, plan)
        if plan.operator:
            facts['independent'] = bind_operator(workspace, facts, plan, preparing=preparing)
        if plan.model_inputs:
            facts['model_inputs'] = bind_models(workspace, facts, plan)
    return facts


def adjudicate(workspace, facts, review):
    """Reject unsupported decisions while allowing a confirmed violation with no known root."""
    plan = AuditPlan.model_validate(facts['plan'])
    if facts['schema'] < 5 and (review.reviewer or any(c.decision == 'assess' for c in review.claims)
                               or any(x.timing == 'nonprogress' for a in review.assessments.values()
                                      for x in a.checks.values())):
        raise ValueError('Legacy review cannot carry new decisions')
    cases = facts['cases']
    unreadable = {name for name in plan.documents if 'error' in facts['files'][name]}
    readable = set(plan.documents) - unreadable
    referenced, used_cases, used_roots = set(), set(), set()
    distinct([c.claim_id for c in review.claims], 'claim')
    distinct([r.root_id for r in review.roots], 'root')

    def check(citation, allowed):
        if citation.path not in allowed or citation.path not in facts['files']:
            raise ValueError(f'Unexpected citation source {citation.path}')
        path = direct_path(local_path(workspace, citation.path))
        lines = path.read_text(encoding='utf-8').splitlines()
        if (digest(path) != facts['files'][citation.path]['sha256'] or citation.line > len(lines)
                or citation.quote not in lines[citation.line - 1]):
            raise ValueError(f'Citation mismatch at {citation.path} line {citation.line}')

    if facts['schema'] >= 2:
        if not review.claims and (cases or set(review.excluded) != readable):
            raise ValueError('An empty review requires a reason for every report and no selected CASE')
        for selector, assessment in review.test_reviews.items():
            if selector not in cases:
                raise ValueError('Unknown test assessment')
            test_path = Path(facts['project']) / cases[selector]['nodeid'].partition('::')[0]
            sources = [test_path.as_posix()]
            if facts['schema'] >= 4:
                sources.extend(ref['path'] for ref in cases[selector]['source_context']['helper_refs'])
            check(assessment.source, sources)
        sections = {}
        for name in set(plan.documents) - review.excluded.keys():
            for section in facts['files'][name]['sections']:
                key = f"{name}#{section['line']}"
                if plan.semantic_review:
                    key += f":{section['column']}"
                sections[key] = (name, section)
        covered = {key for key, (name, section) in sections.items()
                   for claim in review.claims for ref in claim.sources
                   if ref.path == name and section['line'] <= ref.line <= section['end']
                   and (not plan.semantic_review or span_key(ref, facts) == key)}
        if set(sections) - covered != review.excluded_sections.keys():
            raise ValueError('Cite or explicitly exclude each labelled claim section using path#line')
    if facts['schema'] >= 5:
        from .independent import evaluate
        review, assessments, decisions = evaluate(workspace, facts, plan, review, check)
        facts = {**facts, 'assessment': assessments, 'decisions': decisions}
    for claim in review.claims:
        for ref in claim.sources:
            check(ref, readable)
            referenced.add(ref.path)
        for ref in claim.spec:
            check(ref, plan.specifications)
        for ref in claim.counterevidence:
            check(ref, plan.specifications + plan.rtl)
        distinct(claim.case_refs, 'CASE reference')
        if not set(claim.case_refs) <= cases.keys():
            raise ValueError('Unknown CASE reference')
        used_cases.update(claim.case_refs)
        if claim.decision == 'confirmed':
            if facts['schema'] >= 2 and claim.gaps:
                raise ValueError('Resolve evidence gaps before confirmation')
            if 2 <= facts['schema'] < 5 and any(k not in review.test_reviews or review.test_reviews[k].validity != 'valid'
                                             for k in claim.case_refs):
                raise ValueError('Confirmation requires a cited test correctness review for every CASE')
            if any('oracle_diagnostic' in cases[k] for k in claim.case_refs):
                raise ValueError('Resolve the recorded oracle contradiction before confirming an RTL violation')
            replay_key = 'reproduced_failure' if facts['schema'] >= 5 else 'same_native_failure'
            if not claim.spec or not claim.case_refs or not all(cases[k][replay_key] for k in claim.case_refs):
                raise ValueError('Confirmation requires independent specification and matching signed native replays')
        if claim.decision == 'refuted' and (not claim.spec or not claim.counterevidence):
            raise ValueError('Refutation requires independent specification and explicit counterevidence')
        if claim.decision == 'inconclusive' and not claim.gaps and facts['schema'] < 5:
            raise ValueError('Record evidence gaps for an inconclusive claim')
        if claim.root_id:
            if claim.decision == 'refuted' and facts['schema'] < 5:
                raise ValueError('A refuted claim cannot establish an RTL root')
            used_roots.add(claim.root_id)
    if referenced & review.excluded.keys() or referenced | review.excluded.keys() != readable:
        raise ValueError('Attribute or explicitly exclude every source exactly once')
    if used_cases != cases.keys() or used_roots != {r.root_id for r in review.roots}:
        raise ValueError('Unmapped CASE or root')
    for root in review.roots:
        check(root.rtl, plan.rtl)
        for claim in review.claims:
            if claim.root_id == root.root_id:
                for selector in claim.case_refs:
                    run = archived_run(workspace, facts['project'], cases[selector]['run'], current=False, historical=True)
                    if run['record']['source_after'].get('workspace:' + root.rtl.path) != facts['files'][root.rtl.path]['sha256']:
                        raise ValueError('Root is not bound to this signed RTL revision')
    if review.waveforms and not plan.waveforms:
        raise ValueError('Waveforms disabled by operator')
    for selector, entry in review.waveforms.items():
        case = cases[selector]
        checked = archived_run(workspace, facts['project'], case['run'])
        validate_waveform_evidence(workspace, facts['project'], facts['dut'], checked, [case['nodeid']], [entry])
    if facts['schema'] == 4:
        from .assessment import assess_claims
        facts = {**facts, 'assessment': assess_claims(workspace, facts, plan, review, check)}
    elif facts['schema'] < 4 and review.assessments:
        raise ValueError('Cannot attach new assessments to legacy evidence')
    if facts['schema'] >= 3:
        from .attribution import assess
        facts = {**facts, 'attribution': assess(workspace, facts, plan, review)}
    if plan.triage:
        distinct([group.group_id for group in review.triage_groups], 'triage group')
        unresolved = {claim.claim_id for claim in review.claims if claim.decision == 'inconclusive'}
        members = [claim_id for group in review.triage_groups for claim_id in group.claim_ids]
        distinct(members, 'triage claim')
        if set(members) != unresolved:
            raise ValueError('Triage groups must cover every inconclusive claim exactly once')
        for group in review.triage_groups:
            for citation in group.evidence:
                check(citation, plan.specifications + plan.rtl + plan.observations)
        counts = Counter(group.disposition for group in review.triage_groups)
        facts = {**facts, 'triage_summary': {key: counts[key] for key in
                 ('supported_candidate', 'likely_test_issue', 'unsupported', 'unresolved')}}
    elif review.triage_groups:
        raise ValueError('Triage was not selected in the operator plan')
    payload = review.model_dump()
    if facts['schema'] < 5:
        payload.pop('reviewer')
    if facts['schema'] < 4:
        payload.pop('assessments')
    if not plan.triage:
        payload.pop('triage_groups')
    if facts['schema'] == 1:
        payload.pop('excluded_sections')
        payload.pop('test_reviews')
    status = 'reviewed' if cases else 'historical_only'
    return {**facts, 'review': payload, 'status': 'incomplete_sources' if unreadable else status}
