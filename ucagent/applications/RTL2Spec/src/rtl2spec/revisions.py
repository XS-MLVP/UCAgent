"""Prepare, review and publish a correction in a separate, evidence-backed RTL2Spec workspace."""

from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from ._standard import (
    Package, Revision, RevisionRecord, RevisionReview, apply_revision, authored_body, dump_model,
    load_package, model_files, parse_model, render_views, revision_impact, seal_document, validate_package, validate_revision,
)
from .delivery import Delivery, delivery_files
from .documents import model_navigation
from .evidence import digest, output_root
from .expert_review import workspace_file
from .review import behavior_ids, document_projection
from .validation import validate


def _check_design(base: Package, current: Package) -> None:
    """Require prose changes for revised design rules, and reject empty revisions."""
    old, new = base.model, current.model
    old_body, new_body = authored_body(base.design), authored_body(current.design)
    if document_projection(old_body) != document_projection(new_body):
        return
    fields = {'overview', 'terms', 'features', 'connections', 'clock_reset', 'ports', 'behaviors'}
    exclude = {'behaviors': {'__all__': {'checks'}}}
    if old.model_dump(include=fields, exclude=exclude) != new.model_dump(include=fields, exclude=exclude):
        raise ValueError('Design rules changed: update the affected design prose before review')
    if old == new:
        raise ValueError('No design or model change to publish')


def _result(record: dict, package: Package, directory: Path, status: str) -> dict:
    """Keep local paths and handoff state out of the portable review and publication record."""
    return dict(record, delivery=dict(status=status, directory=str(directory.resolve()),
                                      module=package.model.module, config=package.model.config,
                                      file_sha256=package.file_sha256))


@dataclass(frozen=True)
class DocumentRevision:
    """A trusted caller supplies a read-only base and a distinct workspace with current evidence."""

    source: Path
    module: str
    request: Revision
    workspace: Path
    output_dir: str = 'outputs'
    generic: bool = False
    analysis: bool = False
    export_figures: bool = False
    feedback_root: Path | None = None

    def _request_bytes(self) -> bytes:
        return dump_model(self.request.model_dump(exclude_unset=True)).encode()

    def _verify_feedback(self):
        feedback = (self.feedback_root or self.workspace).resolve(strict=True)
        for item in self.request.evidence:
            path = workspace_file(feedback, item.path)
            if not path.is_file() or not path.stat().st_size or digest(path) != item.sha256:
                raise ValueError(f'{item.path}: missing, empty or changed feedback evidence')
            if self.feedback_root is not None:
                staged = workspace_file(self.workspace, f'revision-input/feedback/{item.path}')
                if not staged.is_file() or digest(staged) != item.sha256:
                    raise ValueError(f'{item.path}: missing or changed task feedback evidence')

    def _inputs(self) -> tuple[Package, str, Path]:
        """Recheck evidence, old package bytes and the entire proposed model on every operation."""
        root = self.workspace.resolve(strict=True)
        folder = output_root(root, self.output_dir)
        source = self.source.resolve(strict=True)
        if (folder != root / self.output_dir or folder.is_relative_to(source) or source.is_relative_to(folder)):
            raise ValueError('Use a separate revision output directory without symbolic links')
        self._verify_feedback()
        original = delivery_files(source, self.module, include_specs=False)
        raw = apply_revision(original.package, self.request)
        if self.feedback_root is not None:
            staged = {f'original/{name}': data for name, data in original.files.items()}
            staged['request.yaml'] = self._request_bytes()
            staged[model_files(self.module)[0]] = raw.encode()
            for name, data in staged.items():
                path = workspace_file(root, f'revision-input/{name}')
                if not path.is_file() or path.read_bytes() != data:
                    raise ValueError(f'{name}: missing or changed revision input; start a new revision')
        return original.package, raw, folder

    def prepare(self, *, design: str | None = None) -> Package:
        """Stage a consistent four-file draft, preserving all existing files and never copying acceptance."""
        base, raw, folder = self._inputs()
        model = parse_model(raw)
        source, document, _, _ = model_files(self.module)
        body = authored_body(base.design if design is None else design)
        if sorted(behavior_ids(body)) != sorted(model.behaviors):
            raise ValueError(f'{document}: reconcile the BEH headings with the revised model')
        updated = seal_document(model_navigation(body, model), self.module, raw)
        views = render_views(model, raw, preview=False)
        files = {name: text.encode() for name, text in {source: raw, document: updated, **views}.items()}
        draft = validate_package(files, self.module, model.config)
        _check_design(base, draft)
        Delivery({Path(name): data for name, data in files.items()}, draft).copy_to(folder)
        return draft

    def _review(self) -> tuple[Delivery, dict]:
        """Bind a successful live final check to the actual files, request and retest scope."""
        base, raw, folder = self._inputs()
        config = base.model.config
        receipt = folder / 'validation.json'
        if receipt.is_symlink() or not receipt.is_file():
            raise ValueError('Missing final acceptance for the revision; review and finalize first')
        accepted = digest(receipt)
        result = validate(self.workspace.resolve(), self.module, config, 'final', output_dir=self.output_dir,
                          generic=self.generic, analysis=self.analysis, export_figures=self.export_figures)
        if not result['ok']:
            raise ValueError(f"{result['artifact']}: {result['error']}; {result['next_action']}")
        delivery = delivery_files(folder, self.module, config, include_specs=False)
        current = delivery.package
        if current.raw != raw or digest(receipt) != accepted:
            raise ValueError('Revision differs from the proposed YAML or acceptance changed during review')
        _check_design(base, current)
        report = revision_impact(base, current)
        review = RevisionReview(request=self.request, package_sha256=current.sha256, validation_sha256=accepted,
                                affected_testpoints=report.targets(base.model, current.model), impact=report,
                                assets=delivery.asset_hashes())
        return delivery, dict(**review.model_dump(exclude_unset=True), review_sha256=review.checksum())

    def review(self) -> dict:
        """Return the checked candidate, impact and review token, not a published release."""
        delivery, record = self._review()
        return _result(record, delivery.package, self.workspace / self.output_dir, 'ready_for_review')

    def _destination(self, destination: Path) -> Path:
        target = destination.absolute()
        if target.exists() or target.resolve() != target or target.is_symlink() or not target.parent.is_dir():
            raise ValueError(f'{target}: choose a new release directory without symlinks')
        if target.is_relative_to(self.source.resolve()) or target.is_relative_to(self.workspace.resolve() / self.output_dir):
            raise ValueError('Publish outside the base and working documents')
        return target

    def publish(self, destination: Path, *, review_sha256: str, reviewer: str, conclusion: str) -> dict:
        """Revalidate the reviewed bytes and publish one new directory, never replacing a previous release."""
        target = self._destination(destination)
        delivery, record = self._review()
        if record['review_sha256'] != review_sha256:
            raise ValueError('Stale review: inspect the current revision before publishing')
        record = RevisionRecord(**record, reviewer=reviewer, conclusion=conclusion).model_dump(exclude_unset=True)
        with TemporaryDirectory(dir=target.parent) as temporary:
            staged = Path(temporary) / 'release'
            delivery.copy_to(staged)
            (staged / 'revision.yaml').write_text(dump_model(record), encoding='utf-8')
            base, _, _ = self._inputs()
            validate_revision(base, load_package(staged, self.module), staged)
            staged.rename(target)
        return _result(record, delivery.package, target, 'published')
