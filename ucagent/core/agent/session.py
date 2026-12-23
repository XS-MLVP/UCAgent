"""Backend-independent logical Agent sessions shared by supervised and delegated work."""

from contextlib import ExitStack
from pathlib import Path
from threading import Lock, Event

from ucagent.core.backends import get_backend, run_backend_startup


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
                 before_model=None, yielded=None, yield_timeout_seconds=5, command=(), configure=None):
        """Reuse the owner's backend when present; otherwise use the shared backend factory."""
        self.owner = owner
        self.directory = Path(directory)
        self.before_turn = before_turn
        self.before_model = before_model or (lambda: None)
        self.yielded = yielded or (lambda: False)
        self.endpoint_factory = endpoint_factory or (lambda: self.mcp_factory)
        self.mcp_factory = None
        self.yield_timeout_seconds = yield_timeout_seconds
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
        """Count a backend turn and observe managed CLI errors without setting a run deadline."""
        self.acquire()
        if self.before_turn is not None:
            self.before_turn()
        try:
            result = self.backend.run_turn(instructions, config, stream=stream)
        except Exception as error:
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

    def close(self):
        """Drain the backend before revoking its owned process, model or endpoint resources."""
        self._closed.set()
        with self._lock:
            if self.state == "closed":
                return
            self.state = "closed"
            self._cleanup.close()
