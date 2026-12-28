"""Batch author maintained UT contracts without changing their evidence or acceptance rules."""

from collections import Counter
from copy import deepcopy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, WithJsonSchema, model_validator
import yaml

from .specifications import ContractLoader, REVIEW_KEYS_WITH_RUN
from ..simulation.native_coverage import collection_issues, configured_thresholds, coverage_data, coverage_index
from .layout import project_layout
from .paths import direct_path, local_path, review_source
from ..simulation.pytest_runner import configured_seed, current_run


# Only author-maintained sections are writable; receipts, counters and CASE
# publication remain exclusively behind their existing tools.
COLLECTIONS = {
    'design': {'requirements': ('id',), 'behavior_groups': ('id',), 'checkpoints': ('id',),
               'channels': ('id',), 'objects_state': ('id',), 'operations': ('id',),
               'hazards': ('id',), 'events': ('id',), 'lemma_dispositions': ('id',)},
    'verification': {'checkpoints': ('id',), 'scenarios': ('id',), 'behavior_matrix': ('id',)},
    'line_map': {'sources': ('path',)},
    'static_review': {'sources': ('path',), 'candidates': ('id',)},
    'stage_evidence': {'reviews.random.strategies': ('__selector__',)},
    'spec_ledger': {'entries': ('id',)},
    'handoff_inventory': {'items': ('id',)},
}
REVIEW_SECTIONS = {'reviews.' + name for name in (
    'env_spec_review', 'env_review', 'refine_tests', 'random', 'review')}
FENCE = re.compile(r'^```yaml[^\S\n]*\n(.*?)^```[^\S\n]*(?:\n|$)', re.M | re.S)


class SectionUpdate(BaseModel):
    """Upsert complete list records or merge explicitly supplied review fields."""

    model_config = ConfigDict(extra='forbid')
    section: str = Field(description='Supported section from guide_doc/ut_batch_writing.md, e.g. requirements or reviews.random.strategies.')
    items: list[dict[str, Any]] | None = Field(default=None, description='Complete records to insert or replace by their canonical identity; unmentioned records remain.')
    fields: dict[str, Any] | None = Field(default=None, description='Fields to merge into a supported review section, or handoff metadata; no evidence is inferred.')

    @model_validator(mode='after')
    def one_payload(self):
        """Keep list upserts distinct from mapping updates."""
        if (self.items is None) == (self.fields is None):
            raise ValueError('Supply exactly one of items or fields')
        return self


class CoverageRule(BaseModel):
    """Apply one explicit disposition to actual zeros in an exact source scope."""

    model_config = ConfigDict(extra='forbid', strict=True)
    metric: Literal['line', 'branch', 'toggle'] = Field(description='Native metric to select.')
    build: str = Field(min_length=1, description='Exact build returned by CoverageInfo.')
    source: str = Field(min_length=1, description='Exact source returned by CoverageInfo; no path rewriting or glob.')
    line: int | None = Field(default=None, ge=0, description='Optional first physical source line, inclusive.')
    end_line: int | None = Field(default=None, ge=0, description='Optional final source line, inclusive; requires line.')
    point: str | None = Field(default=None, min_length=1, description='Optional exact branch/toggle point; requires line and excludes end_line.')
    status: Literal['gap', 'justified', 'optional'] = Field(description='User-analyzed disposition; justified/optional require an independent basis applying to every selected point.')
    reason: str = Field(min_length=1, description='Reason and corrective action or independent applicability basis for the entire selected scope.')

    @model_validator(mode='after')
    def exact_scope(self):
        """Reject ambiguous point/range combinations before expanding counters."""
        if self.end_line is not None and (self.line is None or self.end_line < self.line):
            raise ValueError('end_line requires line and must not precede it')
        if self.point is not None and (self.metric == 'line' or self.line is None or self.end_line is not None):
            raise ValueError('point requires branch/toggle and one exact line')
        if not self.reason.strip():
            raise ValueError('reason must be nonempty')
        return self


class CoverageWrite(BaseModel):
    """Prepare current-run zero dispositions without asking the model to copy counters."""

    model_config = ConfigDict(extra='forbid')
    run: str = Field(min_length=1, description='Exact current full run from UTProject(action="runs"); a changed run requires a fresh preview.')
    source: str = Field(min_length=1, description='Existing independent workspace-relative reference for this review, optionally with #section.')
    observation: str = Field(min_length=1, description='What was actually examined; enumerating zeros alone is not semantic review.')
    next_action: str = Field(min_length=1, description='Next analysis or testing action; writing records does not complete the stage.')
    gap_reason: str | None = Field(default=None, min_length=1, description='Explicit pending-analysis reason for remaining zeros. Omit to keep them unreviewed; never implies reviewed or justified.')
    rules: list[Annotated[CoverageRule, WithJsonSchema(CoverageRule.model_json_schema())]] = Field(default_factory=list, description='Nonoverlapping analyzed scopes to expand; each must match at least one current zero.')
    reset: bool = Field(default=False, description='Explicitly discard old-run dispositions when rebuilding for a different full run. Reanalyze exclusions before supplying rules.')


class BatchWriteArgs(BaseModel):
    """One atomic document batch, available equally through a tool and a Skill script."""

    model_config = ConfigDict(extra='forbid')
    action: Literal['preview', 'apply'] = Field(default='preview', description='Preview counts and a revision token without writing, or atomically apply the same batch.')
    kind: Literal['design', 'verification', 'line_map', 'static_review', 'stage_evidence', 'spec_ledger', 'handoff_inventory'] = Field(description='Canonical artifact kind; the registered project determines its destination.')
    updates: list[SectionUpdate] = Field(default_factory=list, description='Supported list/mapping sections to update in this document.')
    coverage: CoverageWrite | None = Field(default=None, description='For stage_evidence only: expand actual current full-run zeros and apply analyzed dispositions.')
    expected_sha256: str | None = Field(default=None, pattern=r'^(missing|[0-9a-f]{64})$', description='Required for apply: current_sha256 returned by preview, or missing for a new document.')

    @model_validator(mode='after')
    def valid_batch(self):
        """Require useful work and reject overlapping section updates."""
        if not self.updates and self.coverage is None:
            raise ValueError('Supply updates or coverage')
        if self.coverage is not None and self.kind != 'stage_evidence':
            raise ValueError('coverage requires kind=stage_evidence')
        if self.action == 'apply' and self.expected_sha256 is None:
            raise ValueError('Preview first and supply expected_sha256 for apply')
        sections = [item.section for item in self.updates]
        if len(set(sections)) != len(sections):
            raise ValueError('Each section may occur only once in a batch')
        return self


def _read_document(raw, kind, dut):
    """Read exactly one typed fence, preserving surrounding prose and other DUTs."""
    text = raw.decode('utf-8') if raw is not None else f'\n# {dut} {kind}\n\n```yaml\nkind: {kind}\ndut: {json.dumps(dut)}\n```\n'
    newline = '\r\n' if '\r\n' in text else '\n'
    text = text.replace('\r\n', '\n')
    matches = []
    for match in FENCE.finditer(text):
        value = yaml.load(match[1], Loader=ContractLoader)
        if isinstance(value, dict) and (value.get('kind'), value.get('dut')) == (kind, dut):
            matches.append((match, value))
    if len(matches) != 1:
        raise ValueError(f'Expected exactly one closed YAML block with kind={kind} and dut={dut}')
    match, data = matches[0]
    return text, newline, match, data


def _identity(row, keys):
    """Use canonical nonempty string identities, supporting polymorphic random strategy selectors."""
    if not isinstance(row, dict):
        raise ValueError(f'Each record needs nonempty identity fields: {", ".join(keys)}')
    if keys == ('__selector__',):
        present = [key for key in ('scenario', 'operation', 'hazard', 'tier') if key in row]
        if len(present) != 1 or not isinstance(row[present[0]], str) or not row[present[0]].strip():
            raise ValueError('Each random strategy needs exactly one nonempty selector: scenario, operation, hazard or tier')
        return (present[0], row[present[0]])
    if any(not isinstance(row.get(key), str) or not row[key].strip() for key in keys):
        raise ValueError(f'Each record needs nonempty identity fields: {", ".join(keys)}')
    return tuple(row[key] for key in keys)


def _update_sections(data, updates, kind):
    """Upsert selected collections and merge supported mapping fields in memory."""
    counts = Counter(added=0, updated=0, unchanged=0)
    for update in updates:
        keys = COLLECTIONS[kind].get(update.section)
        mapping = (kind == 'stage_evidence' and update.section in REVIEW_SECTIONS
                   or kind == 'handoff_inventory' and update.section == 'metadata')
        if keys is None and not mapping:
            raise ValueError(f'Unsupported section for {kind}: {update.section}; use guide_doc/ut_batch_writing.md')
        if (keys is not None) != (update.items is not None):
            raise ValueError(f'{update.section}: use items for collections and fields for review metadata')
        parts = [] if update.section == 'metadata' else update.section.split('.')
        parent = data
        for name in parts[:-1]:
            parent = parent.setdefault(name, {})
            if not isinstance(parent, dict):
                raise ValueError(f'{update.section}: expected a mapping parent')
        if keys:
            rows = parent.setdefault(parts[-1], [])
            if not isinstance(rows, list):
                raise ValueError(f'{update.section}: expected a list')
            index = {}
            for i, row in enumerate(rows):
                identity = _identity(row, keys)
                if identity in index:
                    raise ValueError(f'{update.section}: duplicate existing identity {identity}')
                index[identity] = i
            seen = set()
            for row in update.items:
                identity = _identity(row, keys)
                if identity in seen:
                    raise ValueError(f'{update.section}: duplicate batch identity {identity}')
                seen.add(identity)
                if identity not in index:
                    index[identity] = len(rows)
                    rows.append(deepcopy(row))
                    counts['added'] += 1
                else:
                    i = index[identity]
                    counts['unchanged' if rows[i] == row else 'updated'] += 1
                    rows[i] = deepcopy(row)
        else:
            allowed = {'schema_version', 'run', 'scope_review'} if kind == 'handoff_inventory' else REVIEW_KEYS_WITH_RUN
            if set(update.fields) - allowed:
                raise ValueError(f'{update.section}: supported fields are {sorted(allowed)}')
            target = parent.setdefault(parts[-1], {}) if parts else parent
            if not isinstance(target, dict):
                raise ValueError(f'{update.section}: expected a mapping')
            for key, value in update.fields.items():
                if key == 'schema_version':
                    if type(value) is not int or value != 2:
                        raise ValueError('handoff_inventory schema_version must be 2')
                elif not isinstance(value, str) or not value.strip():
                    raise ValueError(f'{update.section}.{key}: expected nonempty text')
                counts['added' if key not in target else 'unchanged' if target[key] == value else 'updated'] += 1
                target[key] = value
    return dict(counts)


def _coverage_review(workspace, project, dut, path, data, request, cfg):
    """Expand authoritative zero identities and retain only same-run, valid dispositions."""
    required = cfg.get_value('runtime_options.ut_line_coverage', None) if cfg is not None else None
    if required is False:
        raise ValueError('Native line coverage is disabled. Omit coverage and write only the required stage evidence.')
    checked = current_run(workspace, project, dut, full=True, seed=configured_seed(cfg))
    if not checked['record']['line_coverage_required']:
        raise ValueError('This full run did not request native line coverage. Omit coverage or acquire a new full with line coverage enabled.')
    if checked['record']['run'] != request.run:
        raise ValueError('coverage.run must equal the current full run; call UTProject(action="runs") and preview again')
    index = coverage_index(workspace, project, dut, checked)
    counters, locations, _ = index
    missing = collection_issues(counters, configured_thresholds(cfg))
    if missing:
        raise ValueError(f'Current run lacks required native counters: {missing}; inspect CoverageInfo before writing')
    for key in ('observation', 'next_action'):
        if not getattr(request, key).strip():
            raise ValueError(f'coverage.{key} must be nonempty')
    if request.gap_reason is not None and not request.gap_reason.strip():
        raise ValueError('coverage.gap_reason must be nonempty')
    review_source(workspace, path, request.source)
    reviews = data.setdefault('reviews', {})
    if not isinstance(reviews, dict):
        raise ValueError('stage_evidence.reviews must be a mapping')
    old = reviews.get('line_coverage')
    reset = 0
    dispositions = {}
    if old is not None:
        if not isinstance(old, dict):
            raise ValueError('reviews.line_coverage must be a mapping')
        if old.get('run') != request.run:
            if not request.reset:
                raise ValueError('Review belongs to another run. Reanalyze changed points and explicitly set coverage.reset=true to rebuild; old exclusions are not carried forward')
            reset = len(old.get('uncovered', []))
        else:
            existing = coverage_data(workspace, project, dut, checked, index=index, review_document=data)['review']
            if existing['state'] == 'invalid' and existing.get('issue_kind') != 'review_incomplete':
                raise ValueError(existing['error'])
            for row in old['uncovered']:
                position = (row.get('metric', 'line'), row.get('build', next(iter(index[2]))), row['source'], row['line'])
                points = locations[position] if 'group' in row else {row.get('point')}
                for point in points:
                    dispositions[(*position, point)] = (row['status'], row['reason'])
    assigned = set()
    for rule in request.rules:
        matches = []
        for position, points in locations.items():
            metric, build, source, line = position
            if (metric, build, source) != (rule.metric, rule.build, rule.source):
                continue
            if rule.line is not None and not rule.line <= line <= (rule.end_line if rule.end_line is not None else rule.line):
                continue
            for point in points:
                if rule.point is None or point == rule.point:
                    matches.append((*position, point))
        if not matches:
            raise ValueError(f'Coverage rule matches no current zeros: {rule.metric} {rule.source}:{rule.line}')
        if assigned.intersection(matches):
            raise ValueError('Coverage rules overlap; split scopes or submit one disposition per point')
        assigned.update(matches)
        dispositions.update({key: (rule.status, rule.reason) for key in matches})
    rows = []
    seeded = 0
    for position, points in sorted(locations.items()):
        metric, build, source, line = position
        values = {}
        for point in sorted(points, key=lambda value: value or ''):
            key = (*position, point)
            if key not in dispositions and request.gap_reason is not None:
                dispositions[key] = ('gap', request.gap_reason)
                seeded += 1
            if key in dispositions:
                values[point] = dispositions[key]
        selector = dict(metric=metric, build=build, source=source, line=line)
        if metric != 'line' and source and line > 0 and len(values) == len(points) and len(set(values.values())) == 1:
            status, reason = next(iter(values.values()))
            rows.append({**selector, 'group': {'scope': 'source-line'}, 'status': status, 'reason': reason})
        else:
            for point, (status, reason) in values.items():
                rows.append({**selector, **({'point': point} if metric != 'line' else {}), 'status': status, 'reason': reason})
    reviews['line_coverage'] = dict(run=request.run, source=request.source, observation=request.observation,
                                    next_action=request.next_action, uncovered=rows)
    audited = coverage_data(workspace, project, dut, checked, index=index,
                            thresholds=configured_thresholds(cfg), review_document=data)
    state = audited['review']
    if state['state'] == 'invalid' and state.get('issue_kind') != 'review_incomplete':
        raise ValueError(state['error'])
    return checked, {'run': request.run, 'entries': len(rows), 'seeded_gap_points': seeded,
                     'reset_entries': reset, 'by_status': dict(Counter(row['status'] for row in rows)),
                     'unreviewed_total': state['unreviewed_total'], 'review_state': state['state'],
                     'issue_kind': state.get('issue_kind'), 'targets': audited['targets']}


def _render_changed_mapping(body, old, new):
    """Replace only changed mapping branches; retain unrelated YAML and all prose verbatim."""
    node = yaml.compose(body, Loader=ContractLoader)
    edits = []

    def visit(mapping, before, after):
        """Descend through block mappings, replacing changed leaves as one YAML field."""
        pairs = {key.value: (i, key, value) for i, (key, value) in enumerate(mapping.value)}
        for key, value in after.items():
            if key in before and before[key] == value:
                continue
            if key in pairs:
                i, key_node, value_node = pairs[key]
                if (isinstance(before.get(key), dict) and isinstance(value, dict)
                        and isinstance(value_node, yaml.MappingNode) and not value_node.flow_style):
                    visit(value_node, before[key], value)
                    continue
                start = body.rfind('\n', 0, key_node.start_mark.index) + 1
                boundary = mapping.value[i + 1][0].start_mark.index if i + 1 < len(mapping.value) else mapping.end_mark.index
                end = body.rfind('\n', 0, boundary) + 1 if boundary < len(body) else len(body)
                indent = key_node.start_mark.column
            else:
                boundary = mapping.end_mark.index
                start = end = body.rfind('\n', 0, boundary) + 1 if boundary < len(body) else len(body)
                indent = mapping.start_mark.column
            dumped = yaml.safe_dump({key: value}, sort_keys=False, allow_unicode=True, width=120)
            edits.append((start, end, ''.join(' ' * indent + line if line.strip() else line for line in dumped.splitlines(keepends=True))))

    if not isinstance(node, yaml.MappingNode) or node.flow_style:
        return yaml.safe_dump(new, sort_keys=False, allow_unicode=True, width=120)
    visit(node, old, new)
    for start, end, replacement in sorted(edits, key=lambda edit: edit[0], reverse=True):
        body = body[:start] + replacement + body[end:]
    # Serialization must preserve the exact intended object; reject ambiguous
    # aliases/indentation rather than publishing a subtly different contract.
    if yaml.load(body, Loader=ContractLoader) != new:
        raise ValueError('Cannot preserve this YAML layout; use block mappings without shared aliases and preview again')
    return body


def _commit(path, before, payload, authorize, recheck):
    """Serialize writers and reject changed targets immediately before atomic replacement."""
    path.parent.mkdir(parents=True, exist_ok=True)
    authorize([path])
    direct_path(path)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.ut-batch-', delete=False) as pending:
            name = Path(pending.name)
            try:
                pending.write(payload)
                pending.flush()
                os.fsync(pending.fileno())
                authorize([path])
                direct_path(path)
                recheck()
                current = path.read_bytes() if path.exists() else None
                if current != before:
                    raise ValueError('Target changed during the batch; preserve the new content and preview again')
                if path.exists():
                    os.chmod(name, path.stat().st_mode & 0o777)
                os.replace(name, path)
            finally:
                name.unlink(missing_ok=True)
    finally:
        os.close(directory)


def write_batch(workspace, project, dut, request, cfg, *, authorize):
    """Prepare or atomically apply one authoring batch; never execute tests or declare acceptance."""
    args = BatchWriteArgs.model_validate(request)
    layout = project_layout(workspace, dut, project)
    root = layout['root']
    relative = {'design': layout['design_spec'], 'verification': layout['verification_spec'],
                'line_map': f'docs/spec/verification/{dut}-line-map.md',
                'static_review': f'docs/reviews/{dut}-static-review.md',
                'stage_evidence': f'docs/reviews/{dut}-stage-evidence.md',
                'spec_ledger': f'docs/reviews/{dut}-spec-ledger.md',
                'handoff_inventory': f'docs/reviews/{dut}-handoff-inventory.md'}[args.kind]
    path = direct_path(local_path(root, relative))
    if not path.is_relative_to(root / 'docs/spec') and not path.is_relative_to(root / 'docs/reviews'):
        raise ValueError('Batch writing is limited to declared docs/spec and docs/reviews artifacts')
    authorize([path])
    raw = path.read_bytes() if path.exists() else None
    revision = hashlib.sha256(raw).hexdigest() if raw is not None else 'missing'
    if args.expected_sha256 is not None and args.expected_sha256 != revision:
        raise ValueError('Target differs from expected_sha256; read the current document and preview again')
    text, newline, match, original = _read_document(raw, args.kind, dut)
    data = deepcopy(original)
    counts = _update_sections(data, args.updates, args.kind)
    checked, coverage = None, None
    if args.coverage is not None:
        checked, coverage = _coverage_review(workspace, project, dut, path, data, args.coverage, cfg)
    body = _render_changed_mapping(match[1], original, data)
    payload = (text[:match.start(1)] + body + text[match.end(1):]).replace('\n', newline).encode('utf-8')

    def recheck():
        """Keep coverage writes bound to the same current validated full run."""
        if checked is not None:
            now = current_run(workspace, project, dut, full=True, seed=configured_seed(cfg))
            if now['record'] != checked['record']:
                raise ValueError('Current full run changed during the batch; preview again')
            # Recheck native bytes as well as the run's source/evidence binding.
            from ..simulation.native_coverage import native_artifacts, native_revisions
            native_revisions(workspace, project, now, native_artifacts(workspace, project, dut, now))

    changed = raw != payload
    if args.action == 'apply' and changed:
        _commit(path, raw, payload, authorize, recheck)
    else:
        recheck()
        if (path.read_bytes() if path.exists() else None) != raw:
            raise ValueError('Target changed during preview; preview again')
    return {'ok': True, 'action': args.action, 'path': path.relative_to(Path(workspace).resolve()).as_posix(),
            'current_sha256': revision, 'result_sha256': hashlib.sha256(payload).hexdigest(),
            'changed': changed, 'written': args.action == 'apply' and changed, 'updates': counts,
            **({'coverage': coverage} if coverage is not None else {}),
            'next_action': ('Apply this batch with expected_sha256=current_sha256, then run the original stage Check.'
                            if args.action == 'preview' else 'Run the original stage Check; writing succeeded, acceptance has not been granted.')}
