"""Backend-independent logical Agent sessions shared by supervised and delegated work."""

from pathlib import Path

from ucagent.core.backends import get_backend
from ucagent.core.tools.budget import ToolBudgetGovernor, resolve_tool_budget_config
from ucagent.core.tools.ledger import ToolLedger, resolve_tool_ledger_config


def _read_backend_tokens(backend) -> int:
    """Return a non-negative integer total token count, or -1 if unavailable."""
    metric = getattr(backend, "token_total", None)
    if not callable(metric):
        return -1
    try:
        value = metric()
    except Exception:
        return -1
    return value if type(value) is int and value >= 0 else -1


class AgentSession:
    """Bind one owner, tool view and execution lifecycle without rebuilding workflow resources."""

    def __init__(self, owner, *, directory, endpoint_factory=None, before_turn=None,
                 before_model=None, yielded=None, yield_timeout_seconds=5, command=(),
                 tool_ledger=None, tool_governor=None):
        """Reuse the owner's backend when present; otherwise use the shared backend factory."""
        self.owner = owner
        self.directory = Path(directory)
        self.before_turn = before_turn
        self.before_model = before_model or (lambda: None)
        self.yielded = yielded or (lambda: False)
        self.endpoint_factory = endpoint_factory or (lambda: self.mcp_factory)
        self.mcp_factory = None
        self.yield_timeout_seconds = yield_timeout_seconds
        ledger = tool_ledger
        if ledger is None:
            ledger = getattr(owner, "tool_ledger", None)
        if ledger is None:
            workspace = getattr(owner, "ledger_workspace", None) or getattr(owner, "workspace", None)
            cfg = getattr(owner, "cfg", None)
            enable, record_args_sha = resolve_tool_ledger_config(cfg)
            if enable and workspace is not None:
                raw_session = getattr(owner, "session_id", None)
                session_key = raw_session.hex if hasattr(raw_session, "hex") else (str(raw_session) if raw_session else self.directory.name)
                owner_label = getattr(owner, "message_sender", None) or "Agent"
                backend_name = (
                    cfg.get_value("backend.key_name", "unknown")
                    if cfg is not None and callable(getattr(cfg, "get_value", None))
                    else "unknown"
                )
                ledger = ToolLedger(
                    workspace,
                    session_key,
                    owner=owner_label,
                    backend=backend_name,
                    stage_manager=getattr(owner, "stage_manager", None),
                    record_args_sha=record_args_sha,
                )
        self.tool_ledger = ledger
        owner.tool_ledger = ledger
        if ledger is not None:
            for tool in getattr(owner, "test_tools", ()):
                if hasattr(tool, "set_tool_ledger"):
                    tool.set_tool_ledger(ledger)
        governor = tool_governor
        if governor is None:
            governor = getattr(owner, "tool_governor", None)
        if governor is None:
            cfg = getattr(owner, "cfg", None)
            if resolve_tool_budget_config(cfg)["enable"]:
                governor = ToolBudgetGovernor.from_config(
                    cfg, stage_manager=getattr(owner, "stage_manager", None)
                )
        self.tool_governor = governor
        owner.tool_governor = governor
        if governor is not None:
            for tool in getattr(owner, "test_tools", ()):
                if hasattr(tool, "set_tool_governor"):
                    tool.set_tool_governor(governor)
        owner.execution_session = self
        if owner.backend is None:
            if command:
                from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
                owner.backend = UCAgentCmdLineBackend(owner, owner.cfg, argv=command)
            else:
                owner.backend = get_backend(owner, owner.cfg)
            owner.backend.init()

    @property
    def backend(self):
        """Keep the public Agent backend reference authoritative, including explicit replacement."""
        return self.owner.backend

    def run_turn(self, instructions, config=None, *, stream=False):
        """Count a backend turn and observe managed CLI errors without setting a run deadline."""
        if self.before_turn is not None:
            self.before_turn()
        governor = self.tool_governor
        if governor is not None:
            governor.reset_turn()
        ledger = self.tool_ledger
        turn_id = None
        reason = "error"
        if ledger is not None:
            cfg = getattr(self.owner, "cfg", None)
            backend_key = (
                cfg.get_value("backend.key_name", None)
                if cfg is not None and callable(getattr(cfg, "get_value", None))
                else None
            )
            turn_id = ledger.open_turn(
                backend=backend_key,
                tokens_before=_read_backend_tokens(self.backend),
            )
        try:
            result = self.backend.run_turn(instructions, config, stream=stream)
        except Exception as error:
            reason = "cancelled" if isinstance(error, InterruptedError) else "error"
            # LangChain records provider failures at its request boundary; command
            # backends expose failures only after their managed turn returns.
            if not self.backend.capabilities.model_rounds:
                observer = getattr(self.owner, "observe_backend_failure", None)
                if callable(observer):
                    observer(error, phase="turn")
                else:
                    service = getattr(self.owner, "multi_agent", None)
                    observer = getattr(service, "observe_supervisor_failure", None)
                    if callable(observer):
                        observer("supervisor_backend", error=error, phase="turn")
            raise
        else:
            reason = getattr(result, "reason", "finished")
            if not self.backend.capabilities.model_rounds:
                observer = getattr(self.owner, "observe_backend_success", None)
                if callable(observer):
                    observer()
                else:
                    service = getattr(self.owner, "multi_agent", None)
                    observer = getattr(service, "observe_supervisor_success", None)
                    if callable(observer):
                        observer("supervisor_backend")
            return result
        finally:
            if ledger is not None and turn_id is not None:
                ledger.close_turn(
                    turn_id,
                    reason=reason,
                    tokens_after=_read_backend_tokens(self.backend),
                )

    def close(self):
        """Drain the backend before revoking its owned process, model or endpoint resources."""
        return self.backend.close()
