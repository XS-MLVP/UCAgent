"""Application lifetime, human waiting and ordered resource shutdown without a UI."""

from contextlib import ExitStack, contextmanager
import logging
import signal
import threading
import time

from ucagent.runtime.control.commands import create_registry, SessionCommands
from ucagent.runtime.control.controller import Controller, ControlError, public_data
from ucagent.runtime.operations import OperationExecutor, TERMINAL_STATES
from ucagent.runtime.output import OutputBuffer, MessageHandler, OUTPUT_OWNER
from ucagent.runtime.events import EventBuffer
from ucagent.runtime.views.local import LocalViews
from ucagent.util.output import OUTPUT_METADATA, OUTPUT_RECORDED, OUTPUT_SINK
from ucagent.runtime.startup import StartupCommands
from ucagent.util.log import message
from ucagent.runtime.services import ServiceManager, lifecycle_timeout
from ucagent.util.functions import chmode_rw


class RuntimeHost:
    """Own one agent and coordinate controls, execution, services and final cleanup."""

    def __init__(self, agent, *, controller=None, operations=None, services=None,
                 mode="console", exit_on_completion=False, shutdown_timeout=5, force_exit=None):
        """Assemble injected owners without starting workers or touching terminal state."""
        if mode not in {"console", "service", "master", "once"}:
            raise ValueError("Unknown runtime mode")
        if getattr(agent, "runtime_host", None) is not None:
            raise ControlError("already_attached", "Agent already belongs to a runtime host.")
        self.agent = agent
        existing = getattr(agent, "_operation_owner", None)
        self.controller = controller or (existing.controller if existing else Controller(agent))
        self.operations = operations or existing or OperationExecutor(self.controller)
        if self.operations.controller is not self.controller:
            raise ValueError("Runtime owners must share one controller")
        self.services = services or getattr(agent, "services", None) or ServiceManager(agent, controller=self.controller)
        self.services.controller = self.controller
        self.force_exit = force_exit
        self.mode = mode
        self.exit_on_completion = exit_on_completion
        self.shutdown_timeout = lifecycle_timeout(shutdown_timeout)
        self.instance_state = "starting"
        self.execution_state = "idle"
        self.stop_reason = None
        self.task_outcome = None
        self.close_reason = None
        self.exit_code = 0
        self._interrupt_handlers = {}
        self._message_views = set()
        self.errors = []
        self.warnings = []
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._closed = threading.Event()
        self._thread = None
        self._steps = set()
        self._controls = set()
        self._activity_sinks = []
        for hook in getattr(agent, 'plugin_runtime_hooks', ()):
            factory = getattr(hook, 'runtime_activity_sink', None)
            if factory and (sink := factory(agent.cfg, agent.workspace)) is not None:
                self._activity_sinks.append(sink)
        self._last_activity = None
        self._completion_cursor = 0
        self._model_finished = False
        from ucagent.util.log import multi_log_settings
        from uuid import uuid4
        from ucagent.util.config import Config
        multi = agent.cfg.get_value("runtime_options", Config({})).get_value("agent_mode", "single") == "multi"
        self.log_settings = multi_log_settings() if multi else {}
        if self.log_settings:
            self.log_settings["run_id"] = uuid4().hex
        self.events = EventBuffer(log_output=multi)
        self.output = OutputBuffer(events=self.events)
        self.messages = OutputBuffer()
        self.startup = StartupCommands(self)
        self._previous_message_handler = None
        self._previous_mcps_logger = None
        self._message_handler_installed = False
        self._cleanup = [self.output.close, self.restore_messages]
        self._close_requested = False
        self._shutdown_deadline = None
        self._shutdown_phase = None
        self._shutdown_timer = None
        self.registry = create_registry(self.controller, executors={
            "operations": self.operations, "stages": self.operations.stages,
            "services": self.services, "host": self, "session": SessionCommands()})
        from ucagent.runtime.control.commands import register_plugin_commands
        register_plugin_commands(self.registry, getattr(agent, "plugins", []))
        agent.runtime_host = self
        agent.runtime_status_provider = self.snapshot
        self.controller.host = self
        self.views = LocalViews(self.controller, self.operations, self.events, host=self)
        self.operations.on_change = self._wake.set
        if getattr(agent, "multi_agent", None) is not None:
            agent.multi_agent.on_change = self._wake.set
            agent.multi_agent.event_sink = self.events.append
            agent.multi_agent.sub_output_context = self.capture_output
        agent.stage_manager.completion_callback = self.complete_mission
        agent.stage_manager.reopen_callback = self.reopen_mission
        startup_cleanup = getattr(agent, "_startup_cleanup", None)
        self._owns_prepared_resources = isinstance(startup_cleanup, ExitStack)
        if self._owns_prepared_resources:
            self.add_cleanup(startup_cleanup.pop_all().close)

    @contextmanager
    def capture_output(self):
        """Give a child execution thread an explicit sink without inheriting a command's metadata."""
        owner = OUTPUT_OWNER.set(self.output)
        sink = OUTPUT_SINK.set(self.events.append)
        metadata = OUTPUT_METADATA.set({})
        try:
            yield
        finally:
            OUTPUT_METADATA.reset(metadata)
            OUTPUT_SINK.reset(sink)
            OUTPUT_OWNER.reset(owner)

    def attach_control(self, name, *, interrupt=None, messages=False):
        """Register an attached endpoint capable of completing human review."""
        with self._lock:
            if self._close_requested:
                raise ControlError("closing", "Runtime is closing.")
            self._controls.add(name)
            if interrupt is not None:
                self._interrupt_handlers.pop(name, None)
                self._interrupt_handlers[name] = interrupt
            if messages:
                self._message_views.add(name)
        self._wake.set()

    def detach_control(self, name):
        """Remove a disconnected frontend without cancelling its owned operations."""
        with self._lock:
            self._controls.discard(name)
            self._interrupt_handlers.pop(name, None)
            self._message_views.discard(name)
        self._wake.set()

    @property
    def message_view_attached(self):
        """Report whether model messages currently have a dedicated local display."""
        with self._lock:
            return bool(self._message_views)

    def interrupt(self):
        """Route SIGINT to the active control, falling back to runtime pause without a view."""
        with self._lock:
            handler = next(reversed(self._interrupt_handlers.values()), None)
        return handler() if handler is not None else self.pause()

    def message_echo(self, text, end="\n", **kwargs):
        """Keep backend activity available to Web independently of terminal attachment."""
        metadata = dict(OUTPUT_METADATA.get())
        metadata.setdefault("source", "model")
        metadata.setdefault("kind", "message")
        self.events.append(str(text) + end, **metadata)
        self.messages.write(str(text) + end)
        if not self.message_view_attached:
            sink = self._previous_message_handler or message
            recorded = OUTPUT_RECORDED.set(True)
            owner = OUTPUT_OWNER.set(self.output)
            from ucagent.util.log import MESSAGE_LOG_DEFERRED
            deferred = MESSAGE_LOG_DEFERRED.set(True) if self.events.log_output else None
            try:
                sink(text, end=end)
            finally:
                if deferred is not None:
                    MESSAGE_LOG_DEFERRED.reset(deferred)
                OUTPUT_OWNER.reset(owner)
                OUTPUT_RECORDED.reset(recorded)

    def service_message(self, text):
        """Retain MCP diagnostics as system output instead of model messages."""
        from ucagent.util.output import output_context
        owner = OUTPUT_OWNER.set(self.output)
        try:
            with output_context(source="service", kind="log", level=OUTPUT_METADATA.get().get("level", "INFO")):
                self.output.emit(str(text) + "\n")
        finally:
            OUTPUT_OWNER.reset(owner)

    def restore_messages(self):
        """Release the agent message and MCP logger bindings during instance shutdown."""
        if self._message_handler_installed:
            if self._previous_message_handler is None:
                self.agent.unset_message_echo_handler()
            else:
                self.agent.set_message_echo_handler(self._previous_message_handler)
            self._message_handler_installed = False
        self.agent._mcps_logger = self._previous_mcps_logger

    def add_cleanup(self, callback):
        """Register instance-owned terminal or log restoration in reverse acquisition order."""
        self._cleanup.append(callback)

    def start(self):
        """Start the owned output bridge and supervisor; a closed instance cannot restart."""
        with self._lock:
            if self.instance_state != "starting":
                raise ControlError("invalid_state", "Runtime has already started or closed.")
            self.output.install()
            self._previous_message_handler = getattr(self.agent, "message_echo_handler", None)
            self._previous_mcps_logger = getattr(self.agent, "_mcps_logger", None)
            setter = getattr(self.agent, "set_message_echo_handler", None)
            if setter is not None:
                setter(self.message_echo)
                self._message_handler_installed = True
            logger = logging.Logger("ucagent.messages", level=logging.INFO)
            logger.addHandler(MessageHandler(self.service_message))
            logger.runtime_output = self.output
            logger.propagate = False
            self.agent._mcps_logger = logger
            self.instance_state = "ready"
            self._thread = threading.Thread(target=self._supervise, name="ucagent-runtime", daemon=True)
            self._thread.start()
        if self.agent.is_exit():
            self.complete_mission()
        self._wake.set()
        return self.snapshot()

    def snapshot(self):
        """Detach instance, execution and mission state without waiting for domain calls."""
        with self._lock:
            return public_data({"instance": self.instance_state, "execution": self.execution_state,
                                "stop_reason": self.stop_reason,
                                "task_outcome": self.task_outcome, "close_reason": self.close_reason,
                                "exit_code": self.exit_code, "errors": self.errors, "warnings": self.warnings,
                                "controls": sorted(self._controls),
                                "shutdown": {"phase": self._shutdown_phase,
                                    "grace_seconds": self.shutdown_timeout,
                                    "grace_expired": self._shutdown_deadline is not None
                                        and time.monotonic() >= self._shutdown_deadline
                                        and not self._closed.is_set()}})

    def activity(self):
        """Report service, model and check activity independently; elapsed silence is not failure."""
        activity = self.operations.model_activity()
        times = [activity['last_activity_at'] or 0]
        for tool in getattr(self.agent, 'test_tools', ()):
            times.append(getattr(tool, 'last_call_time', 0) or 0)
            if tool.name in {'Check', 'Complete'} and tool.is_busy():
                activity['check'] = tool.name
        state = self.snapshot()
        if state['task_outcome'] == 'completed':
            action = 'Mission completed.'
        elif activity['check']:
            action = 'Wait for the current check; do not submit another Check or loop.'
        elif activity['loop'] == 'failed':
            action = ('Confirm the rate limit has cleared, then submit loop once in this workspace.'
                      if activity['reason'] == 'rate_limited' else
                      'Inspect the failed operation, resolve its cause, then resume in this workspace.')
        elif activity['loop'] in {'queued', 'running'}:
            action = 'Wait for the active model operation.'
        elif state['execution'] == 'waiting_human':
            action = 'Review the pending human input request.'
        else:
            action = 'No active model loop. Inspect the last validation before resuming in this workspace.'
        return {**activity, 'service': state['instance'], 'last_activity_at': max(times) or None, 'next_action': action}

    def _publish_activity(self):
        """Notify opt-in observers only when their operational view changes."""
        if not self._activity_sinks:
            return
        try:
            current = self.activity()
            if current != self._last_activity:
                for sink in self._activity_sinks:
                    sink(current)
                self._last_activity = current
        except Exception as error:
            logging.getLogger(__name__).warning('Unable to publish runtime activity: %s', error)

    def pause(self):
        """Prevent future rounds; the current call keeps its model reservation."""
        with self._lock:
            if self.instance_state in {"closing", "closed", "failed"} or self.task_outcome == "completed":
                return self.snapshot()
        self.agent.set_break(True)
        service = getattr(self.agent, "multi_agent", None)
        active = bool(self.operations._model_id or (service is not None and service.has_active()))
        with self._lock:
            self.execution_state = "pausing" if active else "paused"
            self.stop_reason = None
        self._wake.set()
        return self.snapshot()

    def complete_mission(self):
        """Accept a domain-validated Exit notification without stopping its request thread."""
        with self._lock:
            self.task_outcome = "completed"
            self.execution_state = "completed"
            self.stop_reason = None
            self.agent._is_exit = True
        if self.exit_on_completion or self.mode == "once":
            self.request_shutdown("mission_completed")
        self._wake.set()

    def reopen_mission(self):
        """Resume tracking after completed stages have been invalidated."""
        with self._lock:
            self.task_outcome = None
            self.execution_state = "idle"
            self.stop_reason = None
        self._wake.set()

    def shutdown_status(self):
        """Report live wait owners without acquiring their execution locks."""
        state = self.snapshot()
        pending = []
        if state["instance"] == "closing":
            for row in self.operations.list(active=True, details=False):
                if row["state"] not in TERMINAL_STATES:
                    pending.append(f"operation:{row['id']}:{row['command']} ({row['state']})")
            service = getattr(self.agent, "multi_agent", None)
            if service is not None:
                for row in service.status()["tasks"]:
                    if row["state"] in {"running", "cancelling", "submitted"}:
                        pending.append(f"sub:{row['sub_id']} ({row.get('activity') or row['state']})")
            requests = getattr(getattr(self.agent, "backend", None), "requests", None)
            request = requests.status() if requests is not None else None
            if request:
                pending.append(f"super/main:{request}")
            if not pending:
                pending.append(getattr(self.agent, "_cleanup_activity", None) or state["shutdown"]["phase"] or "cleanup")
        return {**state["shutdown"], "pending": pending}

    def _shutdown_expired(self):
        """Keep the operator informed even when a synchronous cleanup callback blocks."""
        if self._closed.is_set():
            return
        status = self.shutdown_status()
        self.output.emit("Shutdown grace period expired; waiting for: " + "; ".join(status["pending"])
                         + ". Continue waiting or enter q force to terminate without further cleanup.\n")

    def request_shutdown(self, reason="quit", *, exit_code=0):
        """Stop admission once and start one grace deadline without blocking the caller."""
        with self._lock:
            first = not self._close_requested
            if first:
                self._close_requested = True
                self.close_reason = reason
                self.exit_code = exit_code
                self.instance_state = "closing"
                self._shutdown_deadline = time.monotonic() + self.shutdown_timeout
                self._shutdown_phase = "cancelling tasks"
                self._shutdown_timer = threading.Timer(self.shutdown_timeout, self._shutdown_expired)
                self._shutdown_timer.daemon = True
        if first:
            self.operations.stop_accepting()
            self.services.stop_accepting()
            self.output.emit(f"Shutting down: cancelling tasks; grace period {self.shutdown_timeout:g}s. "
                             "Console remains available for q / q force.\n")
            self._shutdown_timer.start()
        self._wake.set()
        # Failed startup still closes in the background so force-exit remains usable.
        if self._thread is None or not self._thread.is_alive():
            with self._lock:
                if not self._closed.is_set() and (self._thread is None or not self._thread.is_alive()):
                    self._thread = threading.Thread(target=self._supervise, name="ucagent-runtime", daemon=True)
                    self._thread.start()
        return self.snapshot()

    def execute(self, command, arguments, session):
        """Handle lifetime commands through the same registry as other entrypoints."""
        if command == "quit":
            if arguments.get("force"):
                if self.force_exit is None:
                    raise ControlError("unavailable", "This runtime does not own process termination.")
                self.request_shutdown("forced_exit", exit_code=130)
                self.force_exit(130)
            result = self.request_shutdown()
            return {**result, "shutdown": self.shutdown_status()}
        raise ControlError("unknown_command", f"Unknown host command '{command}'.")

    def _supervise(self):
        """Observe operation boundaries and process cleanup on a dedicated owner thread."""
        while not self._closed.is_set():
            if not self._wake.wait(2 if self._activity_sinks else None):
                self._publish_activity()
                continue
            self._wake.clear()
            if self._close_requested:
                try:
                    self._shutdown()
                except Exception as error:
                    self._record_shutdown_error(self._shutdown_phase or "shutdown", error)
                    self._wake.wait(0.1)
                    self._wake.set()
                continue
            with self.operations._lock:
                self._completion_cursor, completed = self.operations.completed_since(
                    self._completion_cursor, model=True)
                records = self.operations.list(active=True, details=False)
                active_models = any(row["model"] for row in records)
            if len(completed) == 32:
                self._wake.set()
            for record in completed:
                self._model_finished = True
                if getattr(self.agent, "multi_agent", None) is not None and record["command"] in {"chat", "short_prompt"}:
                    continue
                reason = (record["result"] or {}).get("reason") if isinstance(record["result"], dict) else None
                with self._lock:
                    if self.task_outcome != "completed":
                        # A completed loop can be delivered after its stages were reopened.
                        if reason == "completed" and not self.agent.is_exit():
                            continue
                        self.execution_state = ("failed" if record["state"] == "failed" else
                                                "paused" if record["state"] == "cancelled" else
                                                {"round_complete": "idle", "completed": "completed"}.get(reason, reason or "idle"))
                        self.stop_reason = (record["result"].get("stop_reason")
                                            if isinstance(record["result"], dict) else None)
                        if self.execution_state == "failed":
                            multi = getattr(self.agent, "multi_agent", None)
                            if multi is not None and multi.issue:
                                self.execution_state = "waiting_human"
                            else:
                                self.task_outcome = "failed"
            service = getattr(self.agent, "multi_agent", None)
            if service is not None:
                # Super publication reads the host snapshot; never take its lock
                # while holding the host lock in the opposite direction.
                execution = service.execution_state
                with self._lock:
                    # An idle scheduler has no newer result that could clear a failed model operation.
                    if self.task_outcome != "completed" and not (execution == "idle" and self.execution_state == "failed"):
                        self.execution_state = execution
                        self.task_outcome = "failed" if execution == "failed" else None
            if (not getattr(self, "agent_sessions", None) and self.mode == "once" and self._model_finished and not self.startup.active
                    and self.execution_state in {"idle", "failed"}
                    and not (getattr(self.agent, "multi_agent", None) and self.agent.multi_agent.has_active())
                    and not any(row["model"] and row["state"] not in TERMINAL_STATES for row in records)):
                self.request_shutdown("operation_finished", exit_code=int(self.execution_state == "failed"))
            if active_models and service is None:
                with self._lock:
                    if self.task_outcome != "completed":
                        self.execution_state = "pausing" if self.agent.is_break() else "running"
                        self.stop_reason = None
            with self._lock:
                waiting = self.execution_state == "waiting_human"
                has_control = bool(self._controls) or self.services.status("cmd")["state"] == "ready"
            if waiting and not has_control and self.mode == "once":
                self.task_outcome = "blocked"
                self.request_shutdown("human_review_unavailable", exit_code=2)
            elif (self.stop_reason in {"checker_stall", "human_input_required"} and self.mode == "once"
                  and not self.startup.active and not active_models):
                self.task_outcome = "blocked"
                self.request_shutdown(self.stop_reason, exit_code=2)
            self._publish_activity()

    def record_warning(self, step, error):
        """Retain nonessential presentation or telemetry failures without changing execution results."""
        entry = {"step": step, "message": str(error)[:2000]}
        with self._lock:
            if entry in self.warnings:
                return
            self.warnings.append(entry)
        self.output.emit(f"Runtime warning ({step}): {entry['message']}\n")

    def _record_shutdown_error(self, name, error):
        """Keep bounded retry diagnostics without duplicating the same persistent failure."""
        entry = {"step": name, "message": str(error)}
        with self._lock:
            if entry not in self.errors:
                self.errors.append(entry)

    def _drain_owner(self, name, action):
        """Retain a failing or live resource and mark it drained only after confirmation."""
        if name in self._steps:
            return True
        self._shutdown_phase = name
        try:
            result = action()
            if isinstance(result, dict) and not result["closed"]:
                return False
        except Exception as error:
            self._record_shutdown_error(name, error)
            return False
        self._steps.add(name)
        return True

    def _finalize_workflow_receipt(self):
        """Write a final receipt only after all workflow writers and operations have drained."""
        from ucagent.core.multi_agent.global_agent.result import write_workflow_run_result
        state = self.snapshot()
        complete = state.get("task_outcome") == "completed" or self.close_reason == "mission_completed"
        status = "succeeded" if complete and not self.errors else "failed"
        if not complete and not self.errors and state.get("task_outcome") != "failed" and self.close_reason in {"quit", "signal", "forced_exit", "console_eof"}:
            status = "cancelled"
        failure = "; ".join(f"{row['step']}: {row['message']}" for row in self.errors)
        self._workflow_receipt = write_workflow_run_result(
            self.agent, status, error=None if status == "succeeded" else failure or self.close_reason)

    def _report_workflow_receipt(self):
        """Require durable Master acceptance before sending the final exit heartbeat."""
        receipt = getattr(self, "_workflow_receipt", None)
        if receipt is None:
            return
        clients = self.services.connections()
        if not clients:
            raise RuntimeError("Managed workflow has no Master connection for its final receipt")
        for client in clients.values():
            ok, message = client.report_records({"record_type": "workflow_result", "data_key": receipt.client_id,
                                                 "payload": receipt.model_dump()})
            if not ok:
                raise RuntimeError(message)

    def _shutdown(self):
        """Drain operations before persistence, sync, services and restoration; retain pending owners."""
        # Initiate cancellation across all owners before waiting on any one of them.
        drained = True
        if self.close_reason != "mission_completed":
            drained &= self._drain_owner("cancel", lambda: self.agent.set_break(True))
        sessions = getattr(self, "agent_sessions", None)
        if sessions is not None:
            drained &= self._drain_owner("agent_sessions", sessions.close)
        service = getattr(self.agent, "multi_agent", None)
        if service is not None:
            drained &= self._drain_owner("multi_agent", lambda: service.close(0))
        remaining = max(0, self._shutdown_deadline - time.monotonic())
        drained &= self._drain_owner("operations", lambda: self.operations.close(
            remaining, cancel=self.close_reason != "mission_completed"))
        if not drained:
            self._wake.wait(0.1)
            self._wake.set()
            return
        steps = [("save", service.save_state if service else self.agent.stage_manager.save_stage_info),
                 ("display", lambda: self.services.capture_display(final=True)),
                 ("receipt", self._finalize_workflow_receipt),
                 ("sync", lambda: self.services.sync_workspace_back(reason="exit")),
                 ("report", self._report_workflow_receipt),
                 ("notify", lambda: self.services.notify_exit(self.close_reason))]
        for name, action in steps:
            if name in self._steps:
                continue
            self._steps.add(name)
            self._shutdown_phase = name
            self.output.emit(f"Shutting down: {name}.\n")
            try:
                result = action()
                if isinstance(result, list):
                    self.errors.extend({"step": name, "message": row.get("message", "Cleanup failed")}
                                       for row in result if isinstance(row, dict) and row.get("ok") is False)
            except Exception as error:
                if name == "display":
                    self.record_warning(name, error)
                else:
                    self._record_shutdown_error(name, error)
        if not self._drain_owner("services", lambda: self.services.close(
                max(0, self._shutdown_deadline - time.monotonic()))):
            # A listener can finish independently of operation notifications.
            self._wake.wait(0.1)
            self._wake.set()
            return
        if "restore" not in self._steps:
            self._steps.add("restore")
            permission_cleanup = [] if self._owns_prepared_resources else [
                lambda: chmode_rw(getattr(self.agent, "cwd_read_only_files", []))]
            for action in [*permission_cleanup, *reversed(self._cleanup)]:
                self._shutdown_phase = "cleanup:" + getattr(action, "__qualname__", type(action).__name__)
                try:
                    action()
                except Exception as error:
                    self.errors.append({"step": "restore", "message": str(error)})
        with self._lock:
            if self.errors:
                self.exit_code = self.exit_code or 1
            self.instance_state = "failed" if self.errors else "closed"
        self._shutdown_phase = "done"
        self._publish_activity()
        if self._shutdown_timer is not None:
            self._shutdown_timer.cancel()
        self.output.emit("Shutdown complete.\n")
        self._closed.set()

    def wait(self, timeout=None):
        """Wait for actual cleanup; timeout returns a snapshot that can still say closing."""
        self._closed.wait(timeout)
        return self.snapshot()

    @contextmanager
    def signals(self):
        """Install and restore process signals only on the main thread."""
        if threading.current_thread() is not threading.main_thread():
            raise RuntimeError("Runtime signals must be installed on the main thread")
        previous = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}

        def handler(signum, frame):
            """Route SIGTERM to shutdown and SIGINT to a safe pause boundary."""
            if signum == signal.SIGTERM:
                self.request_shutdown("signal")
            else:
                self.interrupt()

        try:
            for sig in previous:
                signal.signal(sig, handler)
            yield
        finally:
            for sig, callback in previous.items():
                signal.signal(sig, callback)
