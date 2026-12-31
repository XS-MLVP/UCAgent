"""Backend-independent logical Agent sessions shared by supervised and delegated work."""

from contextlib import ExitStack
from pathlib import Path
from threading import Lock, Event

from ucagent.core.backends import get_backend, run_backend_startup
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


def _resolve_backend_name(cfg, fallback: str = "unknown") -> str:
    """Read the active backend name from resolved or raw config."""
    if cfg is None or not callable(getattr(cfg, "get_value", None)):
        return fallback
    return cfg.get_value("agent.backend.key_name", cfg.get_value("backend.key_name", fallback))


def attach_tool_governance(
    cfg,
    tools,
    *,
    workspace=None,
    session_id: str | None = None,
    owner: str = "Agent",
    backend: str | None = None,
    stage_manager=None,
    tool_ledger=None,
    tool_governor=None,
):
    """Create (when enabled) and attach ToolLedger and ToolBudgetGovernor to tools."""
    ledger = tool_ledger
    if ledger is None and workspace is not None and session_id:
        enable, record_args_sha = resolve_tool_ledger_config(cfg)
        if enable:
            ledger = ToolLedger(
                workspace,
                session_id,
                owner=owner,
                backend=backend or _resolve_backend_name(cfg),
                stage_manager=stage_manager,
                record_args_sha=record_args_sha,
            )
    if ledger is not None:
        for tool in tools:
            if hasattr(tool, "set_tool_ledger"):
                tool.set_tool_ledger(ledger)

    governor = tool_governor
    if governor is None and resolve_tool_budget_config(cfg)["enable"]:
        governor = ToolBudgetGovernor.from_config(cfg, stage_manager=stage_manager)
    if governor is not None:
        for tool in tools:
            if hasattr(tool, "set_tool_governor"):
                tool.set_tool_governor(governor)
    return ledger, governor


class BackendStartup:
    """Share completed setup across the Super and the Sub profiles it actually uses."""

    def __init__(self):
        self.lock = Lock()
        self.completed = []

    def run(self, workspace, cfg):
        key = cfg.agent.as_dict()
        with self.lock:
            if key not in self.completed:
                run_backend_startup(workspace, cfg)
                self.completed.append(key)


class AgentSession:
    """Bind one owner, tool view and execution lifecycle without rebuilding workflow resources."""

    def __init__(self, owner, *, directory, endpoint_factory=None, before_turn=None,
                 before_model=None, yielded=None, yield_timeout_seconds=5, command=(), configure=None,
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
        raw_session = getattr(owner, "session_id", None)
        session_key = (
            raw_session.hex
            if hasattr(raw_session, "hex")
            else (str(raw_session) if raw_session else self.directory.name)
        )
        ledger, governor = attach_tool_governance(
            getattr(owner, "cfg", None),
            getattr(owner, "test_tools", ()),
            workspace=getattr(owner, "ledger_workspace", None) or getattr(owner, "workspace", None),
            session_id=session_key,
            owner=getattr(owner, "message_sender", None) or "Agent",
            stage_manager=getattr(owner, "stage_manager", None),
            tool_ledger=tool_ledger if tool_ledger is not None else getattr(owner, "tool_ledger", None),
            tool_governor=tool_governor if tool_governor is not None else getattr(owner, "tool_governor", None),
        )
        self.tool_ledger = ledger
        owner.tool_ledger = ledger
        self.tool_governor = governor
        owner.tool_governor = governor
        owner.execution_session = self
        self.command = command
        self.configure = configure
        self._lock = Lock()
        self._closed = Event()
        self._cleanup = ExitStack()
        self.state = "configured" if getattr(owner, "agent_model_enabled", True) else "disabled"

    def acquire(self):
        """Create a backend once, after admission and before formatting model messages."""
        owner = self.owner
        if not getattr(owner, "agent_model_enabled", True):
            raise ValueError("Model execution is disabled by runtime_options.agent_model_enabled")
        with self._lock:
            if self._closed.is_set():
                raise RuntimeError("Agent session is closed")
            if owner.backend is not None:
                return owner.backend
            self.state = "initializing"
            try:
                with ExitStack() as resources:
                    self._check_active()
                    if self.command:
                        from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
                        backend = UCAgentCmdLineBackend(owner, owner.cfg, argv=self.command)
                    else:
                        root = getattr(owner, "parent", owner)
                        startup = getattr(root, "backend_startup", None)
                        if startup is not None:
                            startup.run(root.workspace, owner.cfg)
                        self._check_active()
                        backend = get_backend(owner, owner.cfg)
                    try:
                        if self.configure:
                            self.configure(backend, resources)
                    finally:
                        # ExitStack drains the backend before its tracing resources.
                        resources.callback(backend.close)
                    self._check_active()
                    backend.init()
                    self._check_active()
                    self._cleanup = resources.pop_all()
                    owner.backend = backend
                self.state = "ready"
                return backend
            except BaseException:
                self.state = "failed"
                raise

    def _check_active(self):
        if self._closed.is_set() or self.owner.is_break():
            raise InterruptedError("Model initialization cancelled")

    @property
    def backend(self):
        """Keep the public Agent backend reference authoritative, including explicit replacement."""
        return self.owner.backend

    def run_turn(self, instructions, config=None, *, stream=False):
        """Count a backend turn and scope ledger/budget turn tracking to this call.

        One ``run_turn()`` defines one ``ToolLedger`` and ``ToolBudgetGovernor`` turn
        boundary. For managed CLI backends (such as Codex or OpenCode), a single
        ``run_turn()`` wraps the entire subprocess invocation and may span multiple
        internal LLM requests and MCP tool calls; turn-scoped counts accumulate across
        them and reset on the next ``run_turn()`` or forward stage/batch progress.
        """
        self.acquire()
        if self.before_turn is not None:
            self.before_turn()
        governor = self.tool_governor
        if governor is not None:
            governor.reset_turn()
        ledger = self.tool_ledger
        turn_id = None
        reason = "error"
        if ledger is not None:
            turn_id = ledger.open_turn(
                backend=_resolve_backend_name(getattr(self.owner, "cfg", None), None),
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
        self._closed.set()
        with self._lock:
            if self.state == "closed":
                return
            self.state = "closed"
            self._cleanup.close()
