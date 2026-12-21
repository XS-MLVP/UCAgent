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
