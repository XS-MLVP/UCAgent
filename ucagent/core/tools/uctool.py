# -*- coding: utf-8 -*-
"""UCAgent base tool class implementation."""


from langchain_core.tools import BaseTool
from langchain_core.tools.base import ArgsSchema
from langchain_core.messages import ToolMessage
from pydantic import Field, BaseModel, ConfigDict, PrivateAttr, ValidationError, create_model
from typing import Callable, Optional, Any
from anyio import CancelScope, to_thread
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.utilities.func_metadata import ArgModelBase, FuncMetadata
from mcp.server.mcpserver.tools import Tool as MCPTool
from ucagent.util.output import output_source, publish_output
from contextvars import copy_context

import ucagent.util.functions as fc

import threading
import concurrent.futures
import asyncio
import os
import weakref
from ucagent.util.cqueque import CircularOverwriteQueue
import time


_keyed_async_locks = weakref.WeakValueDictionary()
_keyed_async_locks_guard = threading.Lock()
_keyed_sync_locks = weakref.WeakValueDictionary()
_keyed_sync_locks_guard = threading.Lock()


class EmptyArgs(BaseModel):
    """Empty arguments for tools that do not require any input."""
    pass


class ExtraArgModelBase(ArgModelBase):
    """MCP argument model base that preserves undeclared tool arguments."""

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="allow")

    def model_dump_one_level(self) -> dict[str, Any]:
        """Preserve declared fields and additional arguments during MCP dispatch."""
        kwargs = super().model_dump_one_level()
        kwargs.update(getattr(self, "__pydantic_extra__", None) or {})
        return kwargs


class ForbidExtraArgModelBase(ArgModelBase):
    """MCP argument model base that rejects undeclared tool arguments."""

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")


class UCTool(BaseTool):
    """Base class for UCAgent tools with additional functionality."""

    call_count: int = Field(
        default=0,
        description="Number of times the tool has been called."
    )
    is_disabled: bool = Field(
        default=False,
        description="Indicates if the tool is disabled."
    )
    disable_reason: str = Field(
        default="",
        description="Reason for disabling the tool."
    )
    pre_call_back: Optional[Callable] = Field(
        default=None,
        description="A callback function to be executed before each call to the tool."
    )
    lock_time_out: int = Field(
        default=20,
        description="Maximum time in seconds to wait for acquiring the lock."
    )
    call_time_out: int = Field(
        default=20,
        description="Maximum time in seconds to allow the tool to run."
    )
    last_call_time: float = Field(
        default=0.0,
        description="Timestamp of the last time the tool was called."
    )
    stream_queue: CircularOverwriteQueue = Field(
        default=None,
        description="Queue for streaming data."
    )
    stream_queue_buffer: CircularOverwriteQueue = Field(
        default=None,
        description="Buffer for streaming data."
    )
    is_in_streaming: bool = Field(
        default=False,
        description="Indicates if the tool is currently streaming."
    )
    is_alive_loop: bool = Field(
        default=False,
        description="Indicates if the alive loop is running."
    )
    is_in_call: bool = Field(
        default=False,
        description="Indicates if the tool is currently being called."
    )
    executor: Optional[concurrent.futures.ThreadPoolExecutor] = Field(
        default=None,
        description="Executor for running tasks."
    )
    task_future: Optional[concurrent.futures.Future] = Field(
        default=None,
        description="Future object for the running task."
    )
    force_exit: bool = Field(
        default=False,
        description="Indicates if the tool should forcefully exit."
    )
    sync_block_log_to_client: bool = Field(
        default=False,
        description="send block message to client"
    )
    block_log_count: int = Field(
        default=100,
        description=(
            "Maximum blocking-wait log lines spread over one full call "
            "timeout before interval clamping."
        )
    )
    block_log_min_interval: int = Field(
        default=10,
        description="Minimum blocking-wait log interval in seconds."
    )
    block_log_max_interval: int = Field(
        default=0,
        description="Maximum blocking-wait log interval in seconds; 0 is unlimited."
    )
    budget_category: str = Field(default="general", exclude=True)
    capabilities: tuple[str, ...] = Field(default=(), exclude=True, description="Declared task capabilities; available only when this tool is authorized.")
    managed_artifacts: dict[str, str] = Field(default_factory=dict, exclude=True,
        description="Workspace-relative artifact roots mapped to their authorized publication/repair action. Generic file tools cannot mutate these roots.")
    call_lock_arguments: tuple[str, ...] = Field(
        default=(),
        description="Tool input paths used to serialize conflicting calls."
    )
    _async_lock: asyncio.Lock = PrivateAttr(default=None)
    _sync_lock: Any = PrivateAttr(default_factory=threading.RLock)
    _tool_ledger: Any = PrivateAttr(default=None)
    _tool_governor: Any = PrivateAttr(default=None)

    @property
    def async_lock(self) -> asyncio.Lock:
        if self._async_lock is None:
            self._async_lock = asyncio.Lock()
        return self._async_lock

    @property
    def sync_lock(self):
        return self._sync_lock

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.call_time_out = kwargs.get("call_time_out", 20)
        self.lock_time_out = kwargs.get("lock_time_out", 20)
        self.stream_queue = CircularOverwriteQueue(kwargs.get("stream_queue_size", 1024))
        self.stream_queue_buffer = CircularOverwriteQueue(kwargs.get("stream_queue_size", 1024))
        self.is_in_streaming = False
        self.is_alive_loop = False
        self.is_in_call = False
        self.executor = None
        self.task_future = None
        self.last_call_time = 0.0
        self.sync_block_log_to_client = kwargs.get("sync_block_log_to_client", False)
        self.block_log_count = kwargs.get("block_log_count", 100)
        self.block_log_min_interval = kwargs.get("block_log_min_interval", 10)
        self.block_log_max_interval = kwargs.get("block_log_max_interval", 0)

    def set_disabled(self, value: bool, reason: str = ""):
        self.is_disabled = value
        self.disable_reason = reason
        return self

    def set_force_exit(self, value):
        if value:
            self.cb_force_exit()
        self.force_exit = value

    def cb_force_exit(self):
        pass

    def render_desc(self, kwargs):
        self.description = fc.render_template(self.description, kwargs)
        return self

    def is_force_exit(self):
        return self.force_exit

    def reset_force_exit(self):
        self.stream_queue.clear()
        self.stream_queue_buffer.clear()
        self.set_force_exit(False)

    def is_busy(self):
        return self.is_in_streaming or self.is_alive_loop or self.is_in_call

    def is_hot(self):
        return (time.time() - self.last_call_time) < 1 or self.is_busy()

    def set_call_time_out(self, timeout: int):
        self.call_time_out = timeout
        return self

    def set_block_log_count(self, count: int):
        """Set the maximum blocking-wait log lines spread over one call timeout."""

        self.block_log_count = max(1, int(count))
        return self

    def set_block_log_intervals(self, min_interval: int, max_interval: int = 0):
        """Clamp the blocking-wait log interval in seconds.

        ``max_interval`` <= 0 means no upper limit; ``min_interval`` below 1
        is raised to the built-in one-second tick floor.
        """

        self.block_log_min_interval = int(min_interval)
        self.block_log_max_interval = int(max_interval)
        return self

    def get_call_time_out(self):
        return self.call_time_out

    def get_timeout_error(self):
        data = str(self.stream_queue_buffer)
        self.stream_queue_buffer.clear()
        self.stream_queue.clear()
        return {"error": f"Tool ({self.__class__.__name__}) call timed out after {self.call_time_out} seconds.",
                "logs":  data}

    @staticmethod
    def _tool_call_details(input) -> Optional[tuple[str, str]]:
        if not isinstance(input, dict) or input.get("type") != "tool_call":
            return None
        tool_call_id = input.get("id")
        if not isinstance(tool_call_id, str) or not tool_call_id:
            return None
        name = input.get("name")
        return tool_call_id, name if isinstance(name, str) and name else ""

    @classmethod
    def _tool_arguments(cls, input):
        if cls._tool_call_details(input) is None:
            return input
        arguments = input.get("args")
        return arguments if isinstance(arguments, dict) else input

    def _error_output(self, input, error_msg: str):
        details = self._tool_call_details(input)
        if details is None:
            return error_msg
        tool_call_id, name = details
        return ToolMessage(
            content=error_msg,
            tool_call_id=tool_call_id,
            name=name or self.name,
            status="error",
        )

    def _soft_budget_output(self, input, diagnostic: dict[str, Any]):
        """Format a soft budget convergence notice as a ToolMessage or dict."""
        details = self._tool_call_details(input)
        if details is None:
            return diagnostic
        import json
        tool_call_id, name = details
        return ToolMessage(
            content=json.dumps(diagnostic, ensure_ascii=False),
            tool_call_id=tool_call_id,
            name=name or self.name,
        )

    def classify_budget_outcome(
        self,
        raw_args,
        result=None,
        *,
        error: BaseException | None = None,
        force_exit: bool = False,
    ) -> str:
        """Classify a completed call as ``effective``, ``trial_error``, or ``exempt``."""
        from ucagent.core.tools.ledger import classify_tool_outcome
        if isinstance(error, ValidationError):
            return "trial_error"
        return (
            "trial_error"
            if classify_tool_outcome(result, error=error, force_exit=force_exit) != "ok"
            else "effective"
        )

    def _get_call_locks(self, input) -> list[asyncio.Lock]:
        tool_arguments = self._tool_arguments(input)
        if not self.call_lock_arguments or not isinstance(tool_arguments, dict):
            return [self.async_lock]
        workspace = os.path.realpath(str(getattr(self, "workspace", "")))
        lock_keys = set()
        for argument in self.call_lock_arguments:
            value = tool_arguments.get(argument)
            if isinstance(value, str) and value.strip():
                lock_keys.add(os.path.realpath(os.path.join(workspace, value)))
        if not lock_keys:
            return [self.async_lock]
        loop_id = id(asyncio.get_running_loop())
        locks = []
        with _keyed_async_locks_guard:
            for key in sorted(lock_keys):
                registry_key = (loop_id, key)
                lock = _keyed_async_locks.get(registry_key)
                if lock is None:
                    lock = asyncio.Lock()
                    _keyed_async_locks[registry_key] = lock
                locks.append(lock)
        return locks

    def _get_sync_call_locks(self, input) -> list:
        tool_arguments = self._tool_arguments(input)
        if not self.call_lock_arguments or not isinstance(tool_arguments, dict):
            return [self.sync_lock]
        workspace = os.path.realpath(str(getattr(self, "workspace", "")))
        lock_keys = set()
        for argument in self.call_lock_arguments:
            value = tool_arguments.get(argument)
            if isinstance(value, str) and value.strip():
                lock_keys.add(os.path.realpath(os.path.join(workspace, value)))
        if not lock_keys:
            return [self.sync_lock]
        locks = []
        with _keyed_sync_locks_guard:
            for key in sorted(lock_keys):
                lock = _keyed_sync_locks.get(key)
                if lock is None:
                    lock = threading.RLock()
                    _keyed_sync_locks[key] = lock
                locks.append(lock)
        return locks

    @output_source("tool")
    def invoke(self, input, config = None, **kwargs):
        """Run a synchronous tool under its locks with tool-scoped output metadata."""
        from ucagent.core.tools.budget import ToolBudgetExceeded
        from ucagent.core.tools.ledger import (
            classify_tool_outcome,
            enter_ledger_call,
            exit_ledger_call,
            is_nested_ledger_call,
            measure_tool_args,
            measure_tool_result,
        )

        ledger = self._tool_ledger
        governor = self._tool_governor
        nested = is_nested_ledger_call()
        should_record = ledger is not None and not nested
        should_govern = governor is not None and governor.enabled and not nested
        raw_args = self._tool_arguments(input)
        if should_record:
            started_wall = time.time()
            started_mono = time.monotonic()
            entry_stage_index = ledger.current_stage_index()
            args_chars, args_sha = measure_tool_args(
                raw_args,
                record_args_sha=ledger.record_args_sha,
            )

        def record(outcome, result=None):
            if should_record:
                ledger.record_call(
                    tool_name=self.name,
                    started=started_wall,
                    duration_ms=int(round((time.monotonic() - started_mono) * 1000)),
                    outcome=outcome,
                    result_chars=measure_tool_result(result) if result is not None else 0,
                    args_chars=args_chars,
                    args_sha=args_sha,
                    stage_index=entry_stage_index,
                )

        if self.is_disabled:
            error_msg = f"[ERROR] Tool ({self.__class__.__name__}) is disabled. Reason: {self.disable_reason}"
            output = self._error_output(input, error_msg)
            record("disabled", output)
            return output
        budget_lease = None
        if should_govern:
            try:
                action, diagnostic, budget_lease = governor.acquire_admission(
                    self, raw_args=self._tool_arguments(input)
                )
            except ToolBudgetExceeded:
                record("budget_hard_blocked")
                raise
            if action == "soft_block":
                output = self._soft_budget_output(input, diagnostic)
                record("budget_soft_blocked", output)
                return output
        call_locks = self._get_sync_call_locks(input)
        acquired_locks = []
        try:
            deadline = time.monotonic() + self.lock_time_out
            for call_lock in call_locks:
                remaining = max(0.0, deadline - time.monotonic())
                if not call_lock.acquire(timeout=remaining):
                    raise TimeoutError
                acquired_locks.append(call_lock)
        except TimeoutError:
            error_msg = f"[ERROR] Tool ({self.__class__.__name__}) is busy, get lock timeout ({self.lock_time_out} seconds). Please try again later."
            fc.warning(error_msg)
            for call_lock in reversed(acquired_locks):
                call_lock.release()
            if budget_lease is not None:
                governor.release_lease(budget_lease)
            output = self._error_output(input, error_msg)
            record("busy", output)
            return output
        except Exception as e:
            error_msg = f"[ERROR] Tool ({self.__class__.__name__}) acquire lock error: {str(e)}"
            fc.warning(error_msg)
            for call_lock in reversed(acquired_locks):
                call_lock.release()
            if budget_lease is not None:
                governor.release_lease(budget_lease)
            output = self._error_output(input, error_msg)
            record("error", output)
            return output
        try:
            self.call_count += 1
            self.is_in_call = True
            token = enter_ledger_call() if (should_record or should_govern) else None
            try:
                output = super().invoke(input, config, **kwargs)
            except ValidationError as e:
                error_msg = f"[ERROR] Tool ({self.__class__.__name__}) invoke error: {str(e)}"
                fc.warning(error_msg)
                output = self._error_output(input, error_msg)
                record("error", output)
                if should_govern:
                    governor.record_outcome(
                        self,
                        self.classify_budget_outcome(
                            raw_args, output, error=e, force_exit=self.is_force_exit()
                        ),
                        lease=budget_lease,
                    )
                return output
            except BaseException as exc:
                record(classify_tool_outcome(error=exc))
                if should_govern:
                    governor.record_outcome(
                        self,
                        self.classify_budget_outcome(
                            raw_args, None, error=exc, force_exit=self.is_force_exit()
                        ),
                        lease=budget_lease,
                    )
                raise
            else:
                record(
                    classify_tool_outcome(output, force_exit=self.is_force_exit()),
                    output,
                )
                if should_govern:
                    governor.record_outcome(
                        self,
                        self.classify_budget_outcome(
                            raw_args, output, force_exit=self.is_force_exit()
                        ),
                        lease=budget_lease,
                    )
                return output
            finally:
                if token is not None:
                    exit_ledger_call(token)
                self.is_in_call = False
                self.last_call_time = time.time()
        finally:
            if budget_lease is not None:
                governor.release_lease(budget_lease)
            for call_lock in reversed(acquired_locks):
                call_lock.release()

    def put_alive_data(self, data):
        self.stream_queue.put(data)

    @output_source("tool")
    def __alive_loop(self, timeout: int, ctx: Context, stopped: threading.Event):
        """Report tool progress on an isolated loop with inherited output ownership."""
        self.is_alive_loop = True
        try:
            asyncio.run(self.__async_alive_loop(timeout, ctx, stopped))
        except Exception as e:
            fc.info(f"Alive loop error: {e}")
        finally:
            self.is_alive_loop = False

    async def __async_alive_loop(self, timeout: int, ctx: Context, stopped: threading.Event):
        """Check for progress and timeouts until the owning call signals completion."""
        count_down = timeout
        # Spread the blocking notices over at most block_log_count lines
        # (interval = timeout/count), then clamp the interval into
        # [min, max] seconds; max <= 0 means no upper limit.
        log_interval = max(1, timeout // max(1, self.block_log_count))
        log_interval = max(1, log_interval, self.block_log_min_interval)
        if self.block_log_max_interval > 0:
            log_interval = min(log_interval, self.block_log_max_interval)
        log_interval = max(1, log_interval)
        next_log_at = count_down - log_interval
        while count_down > 0:
            # This wait runs on the heartbeat thread and wakes when the call ends.
            if stopped.wait(1):
                return
            msg = f"tool({self.__class__.__name__}) is blocking, wait {count_down}/{timeout} seconds"
            item = self.stream_queue.try_get()
            if item is None:
                count_down -= 1
                if count_down <= next_log_at:
                    next_log_at = count_down - log_interval
                    fc.info(msg)
                    if self.sync_block_log_to_client:
                        try:
                            await ctx.info({"msg": msg})
                        except Exception as e:
                            fc.info(f"Failed to send msg({msg}) ctx.info: {e}, may be connection failed")
                if self.sync_block_log_to_client:
                    continue
            self.stream_queue_buffer.put(item)
            # Send data back to client
            if self.sync_block_log_to_client:
                try:
                    await ctx.info({"msg": item})
                    count_down = timeout  # reset countdown when processing an item
                    next_log_at = count_down - log_interval
                except Exception as e:
                    fc.info(f"Failed to send ctx.info: {e}, may be connection failed ({msg})")
                    count_down -= 1
        if not stopped.is_set():
            fc.info(f"Tool ({self.__class__.__name__}) call timed out after {timeout} seconds.")
            fc.info(f"Mark tool ({self.__class__.__name__}) need force exit")
            self.set_force_exit(True)

    @output_source("tool")
    async def ainvoke(self, input, config = None, **kwargs):
        """Run an asynchronous tool while retaining ownership through streaming cleanup."""
        from ucagent.core.tools.budget import ToolBudgetExceeded
        from ucagent.core.tools.ledger import (
            classify_tool_outcome,
            enter_ledger_call,
            exit_ledger_call,
            is_nested_ledger_call,
            measure_tool_args,
            measure_tool_result,
        )

        ledger = self._tool_ledger
        governor = self._tool_governor
        nested = is_nested_ledger_call()
        should_record = ledger is not None and not nested
        should_govern = governor is not None and governor.enabled and not nested
        raw_args = self._tool_arguments(input)
        if should_record:
            started_wall = time.time()
            started_mono = time.monotonic()
            entry_stage_index = ledger.current_stage_index()
            args_chars, args_sha = measure_tool_args(
                raw_args,
                record_args_sha=ledger.record_args_sha,
            )

        def record(outcome, result=None):
            if should_record:
                ledger.record_call(
                    tool_name=self.name,
                    started=started_wall,
                    duration_ms=int(round((time.monotonic() - started_mono) * 1000)),
                    outcome=outcome,
                    result_chars=measure_tool_result(result) if result is not None else 0,
                    args_chars=args_chars,
                    args_sha=args_sha,
                    stage_index=entry_stage_index,
                )

        if self.is_disabled:
            error_msg = f"[ERROR] Tool ({self.__class__.__name__}) is disabled. Reason: {self.disable_reason}"
            output = self._error_output(input, error_msg)
            record("disabled", output)
            return output
        budget_lease = None
        if should_govern:
            try:
                action, diagnostic, budget_lease = governor.acquire_admission(
                    self, raw_args=self._tool_arguments(input)
                )
            except ToolBudgetExceeded:
                record("budget_hard_blocked")
                raise
            if action == "soft_block":
                output = self._soft_budget_output(input, diagnostic)
                record("budget_soft_blocked", output)
                return output
        call_locks = self._get_call_locks(input)
        acquired_locks = []
        try:
            try:
                deadline = asyncio.get_running_loop().time() + self.lock_time_out
                for call_lock in call_locks:
                    remaining = deadline - asyncio.get_running_loop().time()
                    await asyncio.wait_for(call_lock.acquire(), timeout=max(0, remaining))
                    acquired_locks.append(call_lock)
            except asyncio.TimeoutError:
                error_msg = f"[ERROR] Tool ({self.__class__.__name__}) is busy, get lock timeout ({self.lock_time_out} seconds). Please try again later."
                fc.warning(error_msg)
                output = self._error_output(input, error_msg)
                record("busy", output)
                return output
            except Exception as e:
                error_msg = f"[ERROR] Tool ({self.__class__.__name__}) acquire lock error: {str(e)}"
                fc.warning(error_msg)
                output = self._error_output(input, error_msg)
                record("error", output)
                return output
            token = enter_ledger_call() if (should_record or should_govern) else None
            try:
                data = await self._ainvoke(input, config, **kwargs)
                record(
                    classify_tool_outcome(data, force_exit=self.is_force_exit()),
                    data,
                )
                if should_govern:
                    governor.record_outcome(
                        self,
                        self.classify_budget_outcome(
                            raw_args, data, force_exit=self.is_force_exit()
                        ),
                        lease=budget_lease,
                    )
                return data
            finally:
                if token is not None:
                    exit_ledger_call(token)
        except Exception as e:
            error_msg = f"[ERROR] Tool ({self.__class__.__name__}) ainvoke error: {str(e)}"
            fc.warning(error_msg)
            output = self._error_output(input, error_msg)
            record("error", output)
            if should_govern:
                governor.record_outcome(
                    self,
                    self.classify_budget_outcome(
                        raw_args, output, error=e, force_exit=self.is_force_exit()
                    ),
                    lease=budget_lease,
                )
            return output
        except BaseException as exc:
            record(classify_tool_outcome(error=exc))
            raise
        finally:
            if budget_lease is not None:
                governor.release_lease(budget_lease)
            for call_lock in reversed(acquired_locks):
                call_lock.release()

    async def _ainvoke(self, input, config = None, **kwargs):
        """Invoke the tool and own its heartbeat through cleanup."""
        self.call_count += 1
        self.last_call_time = time.time()
        ctx = input.get("ctx", None)
        tool_input = input.copy()
        tool_input.pop("ctx", None)
        # Short file operations use path-scoped locks and do not need the shared
        # streaming heartbeat state, which would serialize unrelated paths.
        if not isinstance(ctx, Context) or self.call_lock_arguments:
            try:
                self.is_in_call = True
                return await super().ainvoke(tool_input, config, **kwargs)
            finally:
                self.is_in_call = False
                self.last_call_time = time.time()
        fc.info(f"call {self.__class__.__name__} in Stream-MPC mode")
        timeout = input.get("timeout", None)
        if timeout is None or timeout <= 0:
            fc.info(f"no timeout ({timeout}) set in input, use tool default call_time_out: {self.call_time_out} seconds")
            timeout = self.call_time_out
        fc.info(f"set tool ({self.__class__.__name__}) timeout to {timeout + self.lock_time_out} (timeout:{timeout} + lock_time_out:{self.lock_time_out}) seconds")
        timeout = timeout + self.lock_time_out
        if self.is_in_streaming:
            error_msg = f"[ERROR] Tool ({self.__class__.__name__}) is already running. Please wait until it finishes."
            fc.info(error_msg)
            return error_msg
        if self.is_alive_loop:
            error_msg = f"[ERROR] Tool ({self.__class__.__name__}) is in the process of terminating. Please wait until it finishes."
            fc.info(error_msg)
            return error_msg
        self.reset_force_exit()
        stopped = threading.Event()
        alive_thread = threading.Thread(target=copy_context().run,
                                        args=(self.__alive_loop, timeout, ctx, stopped), daemon=True)
        alive_thread.start()
        self.is_in_streaming = True
        self.last_call_time = time.time()
        call = asyncio.create_task(super().ainvoke(tool_input, config, **kwargs))
        try:
            # A cancelled await does not stop a synchronous LangChain worker.
            return await asyncio.shield(call)
        except Exception as e:
            import traceback
            fc.info(f"error: {e}")
            fc.info(traceback.format_exc())
            return f"[ERROR] {str(e)}"
        finally:
            stopped.set()
            try:
                with CancelScope(shield=True):
                    await to_thread.run_sync(alive_thread.join)
                    # Keep the call lock until a cancelled worker has stopped using the tool.
                    if not call.done() and not self.is_force_exit():
                        try:
                            await to_thread.run_sync(self.set_force_exit, True)
                        except Exception as e:
                            fc.info(f"Tool ({self.__class__.__name__}) cancellation error: {e}")
                    await asyncio.gather(call, return_exceptions=True)
            finally:
                self.is_in_streaming = False
                self.last_call_time = time.time()
                fc.info(f"call {self.__class__.__name__} exit Stream-MPC mode")

    def pre_call(self, *args, **kwargs):
        if self.pre_call_back is None:
            return
        self.pre_call_back(*args, **kwargs)

    def set_tool_ledger(self, ledger):
        """Attach a session-owned ToolLedger for top-level invocation telemetry."""
        self._tool_ledger = ledger
        return self

    def get_tool_ledger(self):
        """Return the attached ToolLedger, if any."""
        return self._tool_ledger

    def set_tool_governor(self, governor):
        """Attach a session-owned ToolBudgetGovernor for soft/hard budget enforcement."""
        self._tool_governor = governor
        return self

    def get_tool_governor(self):
        """Return the attached ToolBudgetGovernor, if any."""
        return self._tool_governor

    def set_pre_call_back(self, func):
        self.pre_call_back = func
        return self


class RoleInfo(UCTool):
    """A tool to provide role information."""
    args_schema: Optional[ArgsSchema] = EmptyArgs
    name: str = "RoleInfo"
    description: str = (
        "Returns the role information of you. "
    )

    # custom info
    role_info: str = Field(
        default="You are an expert AI software/hardware engineering agent.",
        description="The role information to be returned by the tool."
    )

    def _run(self, *args, **kwargs):
        return self.role_info

    def __init__(self, role_info: str = None, **kwargs):
        super().__init__(**kwargs)
        if role_info:
            self.role_info = role_info


def to_mcp_tool(tool: BaseTool) -> MCPTool:
    """Convert a Pydantic-schema LangChain tool to an MCP SDK tool."""
    if not isinstance(tool.args_schema, type) or not issubclass(tool.args_schema, BaseModel):
        raise ValueError(
            "Tool args_schema must be a subclass of pydantic.BaseModel. "
            "Tools with dict args schema are not supported."
        )
    call_schema = tool.tool_call_schema
    if tool.args_schema.model_fields.keys() - call_schema.model_fields.keys():
        raise NotImplementedError("LangChain tools with injected arguments are not supported")
    parameters = call_schema.model_json_schema()
    if "$defs" in parameters:
        # Some CLI clients discard local definitions while converting MCP schemas.
        # Inline finite schemas only; recursive schemas retain their original refs.
        import json
        from langchain_core.utils.json_schema import dereference_refs
        expanded = dereference_refs(parameters)
        expanded.pop("$defs", None)
        definitions = parameters["$defs"]
        if not any('"$ref"' in json.dumps(definition) for definition in definitions.values()):
            parameters = expanded
    field_definitions = {
        field: (field_info.annotation, field_info)
        for field, field_info in call_schema.model_fields.items()
    }
    raw_parameters = tool.args_schema.model_json_schema()
    if "additionalProperties" in raw_parameters:
        parameters["additionalProperties"] = raw_parameters.get(
            "additionalProperties",
            parameters.get("additionalProperties"),
        )
    extra_mode = getattr(
        getattr(tool, "args_schema", None), "model_config", {}
    ).get("extra")
    if raw_parameters.get("description") and (
        extra_mode == "allow" or not parameters.get("description")
    ):
        parameters["description"] = (
            f"{parameters.get('description', '')}\n\n{raw_parameters['description']}"
            if parameters.get("description")
            else raw_parameters["description"]
        )
    arg_model_base = ArgModelBase
    if extra_mode == "allow":
        arg_model_base = ExtraArgModelBase
    elif extra_mode == "forbid":
        arg_model_base = ForbidExtraArgModelBase
    arg_model = create_model(
        f"{tool.name}Arguments",
        **field_definitions,
        __base__=arg_model_base,
    )
    fn_metadata = FuncMetadata(arg_model=arg_model)

    async def fn(**arguments: dict[str, Any]) -> Any:
        """Dispatch validated MCP arguments through the LangChain tool interface."""
        from uuid import uuid4
        from pydantic_core import to_json
        from ucagent.core.tools.budget import ToolBudgetExceeded
        call_id = uuid4().hex
        started = time.monotonic()

        def render(kind, content=None):
            """Keep tool-owned presentation while the MCP boundary publishes only once."""
            formatter = getattr(tool, "format_mcp_message", None)
            if formatter is not None:
                return formatter(kind, content, elapsed=time.monotonic() - started)
            if kind == "result":
                formatter = getattr(tool, "display_result", None)
                if formatter is not None:
                    content = formatter(content)
                if isinstance(content, (dict, list)):
                    content = fc.format_message_value(content)
            return f"{tool.name}: {'started' if kind == 'call' else content}\n"

        visible_arguments = {key: value for key, value in arguments.items() if key != "ctx"}
        publish_output(render("call", visible_arguments), source="tool", kind="call",
                       message_id=call_id + ":call", message_role="tool_call", tool_call_id=call_id,
                       content=f"{tool.name}\n{to_json(visible_arguments).decode()}")
        try:
            result = await tool.ainvoke(arguments)
        except ToolBudgetExceeded as error:
            import json
            publish_output(render("error", error), source="tool", kind="result", level="ERROR",
                           message_id=call_id + ":result", message_role="tool", tool_call_id=call_id,
                           content=str(error))
            raise ToolError(json.dumps(error.diagnostic, ensure_ascii=False)) from error
        except Exception as error:
            publish_output(render("error", error), source="tool", kind="result", level="ERROR",
                           message_id=call_id + ":result", message_role="tool", tool_call_id=call_id,
                           content=str(error))
            raise
        publish_output(render("result", result), source="tool", kind="result",
                       message_id=call_id + ":result", message_role="tool", tool_call_id=call_id,
                       # Match the MCP SDK's non-string text conversion, including its fallback.
                       content=result if isinstance(result, str) else to_json(result, fallback=str, indent=2).decode())
        return result

    context_kwarg = "ctx" if issubclass(tool.__class__, UCTool) else None
    return MCPTool(
        fn=fn,
        name=tool.name,
        description=tool.description,
        parameters=parameters,
        fn_metadata=fn_metadata,
        is_async=True,
        context_kwarg=context_kwarg,
    )
