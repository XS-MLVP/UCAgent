"""Present authenticated import modes to baseline review without changing protected inputs."""

from copy import copy
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from ..generation_run import reconcile_protected_modes
from .act4_review_checker import ACT4ReviewChecker, copy_sources, safe_path, tree_state


class ACT4GenerationReviewChecker(ACT4ReviewChecker):
    """Review imported references using the same source identity as the generation checkout."""

    def _baseline(self, state, scope):
        """Give the baseline verifier a private reference view; keep all source and evidence checks intact."""
        workspace = Path(self.workspace)
        names = scope["reference_files"]
        if stat.S_IMODE(self.source.stat().st_mode) != 0o555:
            return super()._baseline(state, scope)
        imported = {name: path.relative_to(self.source).as_posix() for name in names
                    if (path := safe_path(workspace, name)).is_relative_to(self.source)}
        if not imported:
            return super()._baseline(state, scope)
        references = tree_state(workspace, names)
        reconcile_protected_modes(self.source, {relative: references[name] for name, relative in imported.items()},
                                  self._imported_files)
        with TemporaryDirectory(prefix="act4-review-refs-") as directory:
            view = Path(directory)
            copy_sources(workspace, view, references)
            if tree_state(view) != references:
                raise ValueError("Reference inputs changed while preparing the baseline; retry review")
            verifier = copy(self)
            verifier.workspace = directory
            ACT4ReviewChecker._baseline(verifier, state, scope)
