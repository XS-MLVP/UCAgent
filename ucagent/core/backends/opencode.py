"""OpenCode command backend that selects the installed CLI's major-version contract."""

from __future__ import annotations

import re
import subprocess

from ucagent.core.backends.cmdline import SessionCommandBackend


_VERSION = re.compile(r"(?<!\d)(\d+)\.(\d+)\.(\d+)(?!\d)")


class OpenCodeSessionCommandBackend(SessionCommandBackend):
    """Run OpenCode V1 or V2 by detecting the executable's major version."""

    def __init__(self, vagent, config, *, version="auto", v1=None, v2=None, **kwargs):
        """Keep both declarative variants; select one before the first CLI turn."""
        if not isinstance(v1, dict) or not isinstance(v2, dict):
            raise ValueError("OpenCode backend requires v1 and v2 variant mappings")
        if version not in ("auto", 1, 2, "1", "2"):
            raise ValueError("OpenCode backend version must be auto, 1 or 2")
        self._opencode_version = version
        self._opencode_variants = {1: v1, 2: v2}
        self._opencode_major = None
        self._opencode_release = None
        super().__init__(vagent, config, **v2, **kwargs)

    def prepare(self):
        """Select the CLI contract before rendering client configuration."""
        self._select_variant()
        return super().prepare()

    def build_argv(self):
        """Select the CLI contract even when a caller builds arguments directly."""
        self._select_variant()
        return super().build_argv()

    def _select_variant(self):
        """Apply one version's argv, templates, validation and event mapping once."""
        if self._opencode_major is not None:
            return
        if self._opencode_version in (1, "1"):
            major = 1
        elif self._opencode_version in (2, "2"):
            major = 2
        else:
            major = self._probe_major()
        variant = self._opencode_variants[major]
        for name in ("argv", "new_args", "resume_args", "inspect", "validate", "files", "output"):
            if name in variant:
                setattr(self, name, variant[name])
        self._opencode_major = major

    def _probe_major(self):
        """Read `opencode --version` without a shell and parse its release tuple."""
        if not isinstance(self.executable, str) or not self.executable:
            raise RuntimeError("OpenCode backend needs an executable to detect its version")
        try:
            result = subprocess.run([self.executable, "--version"], cwd=self.vagent.workspace,
                                    capture_output=True, text=True, timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError(
                "Unable to run 'opencode --version'; install OpenCode or set "
                "backend.opencode.args.version to 1 or 2"
            ) from error
        match = _VERSION.search(result.stdout or "") or _VERSION.search(result.stderr or "")
        if result.returncode or match is None:
            raise RuntimeError(
                "Unable to determine OpenCode version; run 'opencode --version' or set "
                "backend.opencode.args.version to 1 or 2"
            )
        self._opencode_release = match.group(0)
        major = int(match.group(1))
        if major not in self._opencode_variants:
            raise RuntimeError(f"Unsupported OpenCode major version: {major}")
        return major
