"""Synchronous process execution for command-based verification tools."""

import os
import subprocess
from dataclasses import dataclass, field
from typing import Mapping, Protocol


@dataclass(frozen=True)
class ExecutionRequest:
    """Describe one command with literal arguments and per-call environment overrides."""

    argv: tuple[str, ...]
    cwd: str | None = None
    env_overrides: Mapping[str, str] = field(default_factory=dict, repr=False)
    timeout_s: float | None = None


@dataclass(frozen=True)
class ExecutionResult:
    """Keep both output streams even when a command exits unsuccessfully."""

    returncode: int
    stdout: str
    stderr: str


class ProcessExecutor(Protocol):
    """Execute commands without interpreting tool-specific success criteria."""

    def run(self, request: ExecutionRequest) -> ExecutionResult:
        """Return any exit code, raising TimeoutExpired on timeout or OSError on launch failure."""
        ...


class LocalExecutor:
    """Run commands on the host without adding an implicit shell."""

    def run(self, request: ExecutionRequest) -> ExecutionResult:
        """Inherit a fresh environment for each command and capture its text output."""
        env = os.environ.copy()
        env.update(request.env_overrides)
        process = subprocess.run(
            request.argv,
            cwd=request.cwd,
            env=env,
            timeout=request.timeout_s,
            capture_output=True,
            text=True,
        )
        return ExecutionResult(process.returncode, process.stdout, process.stderr)


class ProcessDispatcher:
    """Select an executor by profile for each process invocation."""

    def __init__(self, profiles: Mapping[str, ProcessExecutor] | None = None):
        """Use local execution by default, or only the profiles supplied by the caller."""
        self._profiles: dict[str, ProcessExecutor] = (
            {"default": LocalExecutor()} if profiles is None else dict(profiles)
        )

    def resolve(self, profile: str = "default") -> ProcessExecutor:
        """Return the requested executor or fail before launching an unmapped command."""
        try:
            return self._profiles[profile]
        except KeyError:
            raise ValueError(f"Unknown process profile {profile!r}") from None

    def run(self, request: ExecutionRequest, *, profile: str = "default") -> ExecutionResult:
        """Run once on the selected executor and propagate any launch error or timeout."""
        return self.resolve(profile).run(request)
