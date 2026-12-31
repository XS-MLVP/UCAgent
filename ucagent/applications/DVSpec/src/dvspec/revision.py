"""Describe and evaluate evidence-backed changes without opening a project or editing a file."""

import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import Field, JsonValue, model_validator

from .model_views import is_generated
from .model_yaml import dump_model, load_yaml_record
from .package import Package, authored_body, read_file
from .verification_model import Binding, Digest, Record, TargetId, VerificationModel, parse_model


class Evidence(Record):
    """Identify a feedback artifact by a portable relative path and its byte digest."""

    path: str
    sha256: Digest

    @model_validator(mode='after')
    def check_path(self):
        """Keep feedback references relative to the evidence provider's root."""
        path = PurePosixPath(self.path)
        if (not path.parts or path.is_absolute() or '..' in path.parts or path.as_posix() != self.path
                or ':' in self.path or '\\' in self.path):
            raise ValueError('expected a relative evidence path without traversal')
        return self


class Change(Record):
    """Edit a mapping by stable keys; replace complete lists rather than indexing rows."""

    op: Literal['add', 'replace', 'remove']
    path: list[str] = Field(min_length=1)
    value: JsonValue = None

    @model_validator(mode='after')
    def check_operation(self):
        """Require explicit values and forbid moving a revision to another design baseline."""
        if (self.op == 'remove') == ('value' in self.model_fields_set):
            raise ValueError('add and replace require value; remove forbids value')
        if self.path[0] in {'version', 'module', 'config', 'parameters', 'generation_status', 'baseline', 'rtl_sha256'}:
            raise ValueError(f'{self.path[0]}: capture a new design baseline instead')
        return self


class Revision(Record):
    """Separate an external observation from the proposed correction and its rationale."""

    base_sha256: Digest
    producer: str
    observation: str
    reason: str
    evidence: list[Evidence] = Field(min_length=1)
    changes: list[Change]

    @model_validator(mode='after')
    def check_paths(self):
        """Reject overlapping edits and conflicting evidence records before applying the batch."""
        paths = sorted(change.path for change in self.changes)
        for first, second in zip(paths, paths[1:]):
            if second[:len(first)] == first:
                raise ValueError(f'overlapping changes: {first} and {second}')
        if len({item.path for item in self.evidence}) != len(self.evidence):
            raise ValueError('duplicate evidence path')
        return self


def _lookup(data: dict, path: list[str]):
    """Resolve exact mapping keys, never sequence positions or guessed names."""
    current = data
    for key in path:
        if not isinstance(current, dict) or key not in current:
            raise ValueError(f'{path}: missing mapping key {key}')
        current = current[key]
    return current


def query(package: Package, path: list[str]):
    """Read an independent copy of the specified YAML field or complete record."""
    return _lookup(load_yaml_record(package.raw), path)


def apply_revision(package: Package, revision: Revision) -> str:
    """Apply all edits in memory, validating the complete new graph before returning YAML."""
    if package.sha256 != revision.base_sha256:
        raise ValueError('stale package: reload the base and review the proposed changes')
    if not revision.changes:
        return package.raw
    data = load_yaml_record(package.raw)
    for change in revision.changes:
        parent = _lookup(data, change.path[:-1])
        key = change.path[-1]
        if not isinstance(parent, dict):
            raise ValueError(f'{change.path}: replace the complete list or scalar')
        if change.op == 'add' and key in parent:
            raise ValueError(f'{change.path}: field already exists')
        if change.op != 'add' and key not in parent:
            raise ValueError(f'{change.path}: missing field')
        if change.op == 'remove':
            del parent[key]
        else:
            if key in parent and parent[key] == change.value:
                raise ValueError(f'{change.path}: no change')
            parent[key] = change.value
    raw = dump_model(data)
    parse_model(raw)
    return raw


def _dependencies(model: VerificationModel, target: str) -> set[tuple[str, str]]:
    """Walk a TP's design and coverage references, including parent features and cross members."""
    refs = {('testpoints', target)}
    behaviors, points, issues = set(), set(), set()
    checks = {row.check for row in model.testpoints[target].bindings}
    for name, view in model.csr_views.items():
        for field in view.fields.values():
            if checks.intersection(field.checks):
                refs.update({('csr_views', name), ('sources', view.decode), ('sources', field.source)})
                if field.reset in model.issues:
                    issues.add(field.reset)
    for row in model.testpoints[target].bindings:
        behaviors.add(row.behavior_id)
        if row.scenario:
            refs.add(('scenarios', row.scenario))
        issues.update(row.coverage_issues)
        for slot in row.bins:
            name = slot.partition('.')[0]
            if name in model.crosses:
                cross = model.crosses[name]
                refs.add(('crosses', name))
                points.update(cross.points)
                behaviors.update(cross.behaviors)
                refs.update(('sources', source) for source in cross.sources)
                for item in cross.bins.values():
                    refs.update(('sources', source) for source in item.sources)
            else:
                points.add(name)
    for name in points:
        point = model.coverpoints[name]
        refs.add(('coverpoints', name))
        behaviors.update(point.behaviors)
        refs.update(('sources', source) for source in point.sources)
        for item in point.bins.values():
            refs.update(('sources', source) for source in item.sources)
    for name in behaviors:
        behavior = model.behaviors[name]
        refs.add(('behaviors', name))
        refs.update(('sources', source) for source in behavior.sources)
        refs.update(('ports', port) for port in behavior.ports)
        issues.update(behavior.issues)
        feature = behavior.feature
        while feature:
            refs.add(('features', feature))
            issues.update(model.features[feature].issues)
            feature = model.features[feature].parent
    for review in model.reviews:
        if any(link.target == target for link in review.plans):
            refs.update(('sources', source) for source in review.sources)
    for review in model.scenario_reviews:
        if review.behavior in behaviors:
            refs.add(('scenarios', review.scenario))
            if review.issue:
                issues.add(review.issue)
    for name in issues:
        issue = model.issues[name]
        refs.add(('issues', name))
        refs.update(('sources', source) for source in issue.sources)
        refs.update(('ports', port) for port in issue.ports)
        if issue.scenario:
            refs.add(('scenarios', issue.scenario))
    return refs


class ObjectChange(Record):
    """Identify a changed definition separately from the targets that depend on it."""

    kind: str
    id: str
    change: Literal['added', 'modified', 'removed']
    testpoints: list[TargetId]


class BindingChange(Record):
    """Compare a stable (target, scenario, check) association, not its sequence position."""

    target: TargetId
    before: Binding | None
    after: Binding | None


class RevisionImpact(Record):
    """Describe observed differences and explain any conservative expansion of their scope."""

    scope: Literal['targeted', 'all']
    fallback_reasons: list[Literal['design_body', 'global_fields', 'unmapped_objects']]
    changed_files: list[str]
    global_fields: list[str]
    objects: list[ObjectChange]
    bindings: list[BindingChange]

    def targets(self, before: VerificationModel, after: VerificationModel) -> list[str]:
        """Include retired IDs so a consumer can locate obsolete associations."""
        if self.scope == 'all':
            return sorted(before.testpoints.keys() | after.testpoints.keys())
        return sorted({target for item in self.objects for target in item.testpoints})


def _edits(old: dict, new: dict):
    """Classify a mapping change by actual key presence rather than the request operation."""
    for key in old.keys() | new.keys():
        if key not in old:
            yield key, 'added'
        elif key not in new:
            yield key, 'removed'
        elif old[key] != new[key]:
            yield key, 'modified'


def _binding_changes(before: VerificationModel, after: VerificationModel) -> list[BindingChange]:
    """A change in row order alone does not create or retire a binding."""
    old = {row.identity(target): row for target, row in before.obligations()}
    new = {row.identity(target): row for target, row in after.obligations()}
    keys = sorted(old.keys() | new.keys(), key=lambda item: (item[0], item[1] or '', item[2]))
    return [BindingChange(target=key[0], before=old.get(key), after=new.get(key))
            for key in keys if old.get(key) != new.get(key)]


def _model_impact(before: VerificationModel, after: VerificationModel, *, changed_files: list[str],
                  design_changed: bool) -> RevisionImpact:
    """Compare validated objects, including whole-map replacements, against both dependency graphs."""
    original, revised = before.model_dump(), after.model_dump()
    global_fields = []
    changed = {}
    for field, old in original.items():
        if isinstance(old, dict):
            for key, change in _edits(old, revised[field]):
                changed[field, key] = change
        elif old != revised[field]:
            global_fields.append(field)
    owners = {key: set() for key in changed}
    for model in (before, after):
        for target in model.testpoints:
            for key in changed.keys() & _dependencies(model, target):
                owners[key].add(target)

    objects = [ObjectChange(kind=field, id=key, change=change, testpoints=sorted(owners[field, key]))
               for (field, key), change in changed.items()]
    old_refs, new_refs = before.targets_by_ref(), after.targets_by_ref()
    for field, key in changed:
        child = {'behaviors': 'checks', 'coverpoints': 'bins', 'crosses': 'bins'}.get(field)
        if not child:
            continue
        old = original[field].get(key, {}).get(child, {})
        new = revised[field].get(key, {}).get(child, {})
        for name, change in _edits(old, new):
            ref = f'{key}.{name}'
            targets = sorted(set(old_refs.get(ref, ())) | set(new_refs.get(ref, ())))
            objects.append(ObjectChange(kind=child, id=ref, change=change, testpoints=targets))

    reasons = []
    if design_changed:
        reasons.append('design_body')
    if global_fields:
        reasons.append('global_fields')
    if any(not targets for targets in owners.values()):
        reasons.append('unmapped_objects')
    return RevisionImpact(scope='all' if reasons else 'targeted', fallback_reasons=reasons,
                          changed_files=changed_files, global_fields=sorted(global_fields),
                          objects=sorted(objects, key=lambda item: (item.kind, item.id)),
                          bindings=_binding_changes(before, after))


def impact(before: VerificationModel, after: VerificationModel) -> list[str]:
    """Estimate the TP scope of a model proposal, without assuming any design prose edits."""
    return _model_impact(before, after, changed_files=[], design_changed=False).targets(before, after)


def revision_impact(base: Package, current: Package) -> RevisionImpact:
    """Compute the portable impact report from the snapshots, never from the proposed edit paths."""
    if base.model.module != current.model.module:
        raise ValueError('Compare document packages for the same module')
    changed = sorted(name for name, digest in current.file_sha256.items() if base.file_sha256[name] != digest)
    generated = is_generated(base.design) and is_generated(current.design)
    body_changed = not generated and authored_body(base.design) != authored_body(current.design)
    return _model_impact(base.model, current.model, changed_files=changed, design_changed=body_changed)


class RevisionReview(Record):
    """Portable review snapshot; the producer owns the contents of its validation receipt."""

    request: Revision
    package_sha256: Digest
    validation_sha256: Digest
    affected_testpoints: list[TargetId]
    impact: RevisionImpact
    assets: dict[str, Digest]

    def checksum(self) -> str:
        """Pin the review inputs without depending on YAML presentation or the later decision."""
        data = self.model_dump(include=set(RevisionReview.model_fields), exclude_unset=True)
        encoded = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
        return hashlib.sha256(encoded).hexdigest()


class RevisionRecord(RevisionReview):
    """A published review decision, separate from DUT verification results."""

    review_sha256: Digest
    reviewer: str
    conclusion: str

    @model_validator(mode='after')
    def check_review(self):
        """Keep the review token and attachment paths verifiable without access to the parent."""
        if self.checksum() != self.review_sha256:
            raise ValueError('revision.yaml: stale review digest')
        for name, checksum in self.assets.items():
            Evidence(path=name, sha256=checksum)
        return self

    @classmethod
    def parse_for(cls, raw: str, current: Package) -> 'RevisionRecord':
        """Bind the declared release to the four files that will actually be used."""
        record = cls.model_validate(load_yaml_record(raw))
        if record.package_sha256 != current.sha256:
            raise ValueError('revision.yaml: stale package digest')
        return record


def validate_revision(base: Package, current: Package, directory: Path) -> RevisionRecord:
    """Replay a release against its parent and check the retest scope and delivered attachments."""
    raw = read_file(directory, 'revision.yaml').decode()
    record = RevisionRecord.parse_for(raw, current)
    replay = apply_revision(base, record.request)
    if base.sha256 == current.sha256 or load_yaml_record(replay) != load_yaml_record(current.raw):
        raise ValueError('revision.yaml: declared changes do not produce this model')
    expected = revision_impact(base, current)
    if record.impact != expected or record.affected_testpoints != expected.targets(base.model, current.model):
        raise ValueError('revision.yaml: impact report or affected TP list differs from the two packages')
    for name, checksum in record.assets.items():
        path = directory / name
        if (path.resolve() != directory.resolve() / name or not path.is_file()
                or hashlib.sha256(path.read_bytes()).hexdigest() != checksum):
            raise ValueError(f'{name}: missing, linked or changed revision asset')
    return record
