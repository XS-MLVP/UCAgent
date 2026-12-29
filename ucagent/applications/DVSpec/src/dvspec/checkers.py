"""Expose the portable checks as optional, read-only UCAgent stage gates."""

from pathlib import Path

from ucagent import Checker
from ucagent.util.file_policy import normalize_relative_path, resolve_workspace_path

from .model_views import model_files
from .package import load_package, read_file, validate_model
from .planning import plan_audit
from .revision import validate_revision


class DVSpecModelChecker(Checker):
    """Check a YAML record independently of the tool that produced it."""

    def __init__(self, module: str, directory: str, config: str | None = None, cfg=None):
        """Store the expected design identity and workspace-relative location."""
        super().__init__()
        self.source = model_files(module)[0]
        self.directory = normalize_relative_path(directory, allow_workspace=True)
        self.module, self.config, self.cfg = module, config, cfg

    def _folder(self) -> Path:
        """Resolve the directory on every check, including after a workspace change."""
        return Path(resolve_workspace_path(self.workspace, self.directory))

    def do_check(self, is_complete: bool = False, **kwargs):
        """Validate the DVSpec YAML identity, definitions, references and planning constraints."""
        try:
            raw = read_file(self._folder(), self.source).decode()
            model = validate_model(raw, self.module, self.config)
        except (OSError, ValueError) as exc:
            return False, dict(error_code='DVSPEC_MODEL_INVALID', error=str(exc)[:600],
                               artifact=f'{self.directory}/{self.source}',
                               next_action='Repair the indicated YAML field or restore the requested model; rerun Check.')
        return True, dict(module=model.module, config=model.config, testpoints=len(model.testpoints),
                          planning=plan_audit(model))


class DVSpecPackageChecker(DVSpecModelChecker):
    """Check a complete, optionally pinned document handoff without executing RTL tools."""

    def __init__(self, module: str, directory: str, config: str | None = None,
                 expected_sha256: str | None = None, cfg=None):
        """Pin a particular reviewed snapshot when its digest is known."""
        super().__init__(module, directory, config, cfg)
        self.expected_sha256 = expected_sha256

    def do_check(self, is_complete: bool = False, **kwargs):
        """Check the model, design binding, plan, reverse index and optional package digest."""
        try:
            package = load_package(self._folder(), self.module, self.config, expected_sha256=self.expected_sha256)
        except (OSError, ValueError) as exc:
            return False, dict(error_code='DVSPEC_PACKAGE_INVALID', error=str(exc)[:600], artifact=self.directory,
                               next_action='Restore the requested snapshot or reconcile the model and design, '
                                           'regenerate the plan and index, then rerun Check.')
        return True, dict(module=self.module, config=package.model.config, sha256=package.sha256,
                          planning=plan_audit(package.model))


class DVSpecRevisionChecker(DVSpecPackageChecker):
    """Check both endpoints and the declared changes without opening the producer's workspace."""

    def __init__(self, module: str, directory: str, base_directory: str, config: str | None = None,
                 expected_sha256: str | None = None, cfg=None):
        """Require the caller to supply the parent, rather than trusting a path in a document."""
        super().__init__(module, directory, config, expected_sha256, cfg)
        self.base_directory = normalize_relative_path(base_directory, allow_workspace=True)

    def do_check(self, is_complete: bool = False, **kwargs):
        """Replay revision.yaml and verify package digests, assets, object changes and affected TP IDs."""
        try:
            folder = self._folder()
            parent = Path(resolve_workspace_path(self.workspace, self.base_directory))
            base = load_package(parent, self.module, self.config)
            current = load_package(folder, self.module, self.config, expected_sha256=self.expected_sha256)
            record = validate_revision(base, current, folder)
        except (OSError, ValueError) as exc:
            return False, dict(error_code='DVSPEC_REVISION_INVALID', error=str(exc)[:600],
                               artifact=f'{self.directory}/revision.yaml',
                               next_action='Restore the matching parent and release or review and publish the revision again.')
        report = record.impact
        return True, dict(sha256=current.sha256, base_sha256=base.sha256, artifact=f'{self.directory}/revision.yaml',
                          scope=report.scope, fallback_reasons=report.fallback_reasons, changed_files=report.changed_files,
                          changed_objects=len(report.objects), changed_bindings=len(report.bindings),
                          affected_count=len(record.affected_testpoints), affected_testpoints=record.affected_testpoints[:20])
