"""Shared process execution boundaries for UCAgent-owned commands."""

from ucagent.core.execution.sandbox import (
    SandboxBackend,
    SandboxExecutor,
    get_sandbox_executor,
    register_sandbox_backend,
)

__all__ = ["SandboxBackend", "SandboxExecutor", "get_sandbox_executor", "register_sandbox_backend"]
