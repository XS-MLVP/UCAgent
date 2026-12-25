"""Bind automatic completion to the task that actually entered this process."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import BinaryIO


COMPLETION_FD = "UCAGENT_COMPLETION_FD"
MAX_FRAME = 16384
_CHANNEL = ContextVar("automatic_completion", default=None)


def completion_identity(workspace, dut, config, arguments):
    """Bind the exact command, package and input selected by this invocation."""
    path = Path(config or "config.yaml").resolve()
    if config is None and not path.is_file():
        path = None
    return dict(workspace=str(Path(workspace).resolve()), dut=dut, config=str(path) if path else None,
                digest=hashlib.sha256(path.read_bytes()).hexdigest() if path else None,
                arguments=hashlib.sha256(json.dumps(list(arguments)).encode()).hexdigest(),
                package=str(Path(__file__).resolve()))


@dataclass
class _Channel:
    """Hold the candidate until the launcher's cleanup stack exits successfully."""

    stream: BinaryIO
    expected: dict
    started: dict | None = None
    completed: bool = False

    def send(self, event):
        """Publish one bounded message to the parent."""
        frame = json.dumps({"event": event, "run": self.started}).encode() + b"\n"
        if len(frame) > MAX_FRAME:
            raise ValueError("Automatic workflow result exceeds the channel limit")
        self.stream.write(frame)
        self.stream.flush()


@contextmanager
def completion_channel():
    """Claim a private, single-use result channel before loading any plugins."""
    number = os.environ.pop(COMPLETION_FD, None)
    if number is None:
        yield
        return
    with os.fdopen(int(number), "r+b") as stream:
        os.set_inheritable(stream.fileno(), False)
        line = stream.readline(MAX_FRAME)
        if not line.endswith(b"\n"):
            raise ValueError("Invalid automatic workflow request")
        channel = _Channel(stream, json.loads(line))
        token = _CHANNEL.set(channel)
        try:
            yield
            if channel.completed:
                channel.send("completed")
        finally:
            _CHANNEL.reset(token)


def _run_identity(host, prepared, request):
    """Derive the same identity at admission and shutdown without rerunning any factories."""
    from ucagent.core.task.business import resolved_business_digest
    from ucagent.runtime.executions import workspace_key

    agent = host.agent
    return dict(identity=completion_identity(prepared.workspace, prepared.dut_name,
                                            request.task_options["config_file"], sys.argv[1:]),
                workspace_key=workspace_key(agent.workspace), generation=host.events.generation,
                pid=os.getpid(), plan=agent.stage_plan_digest,
                business=resolved_business_digest(agent.cfg.as_dict()))


def begin_automatic_run(host, prepared, request):
    """Bind this request to one prepared generation before executing any startup commands."""
    channel = _CHANNEL.get()
    if channel is None:
        return
    actual = _run_identity(host, prepared, request)
    if channel.started is not None or actual["identity"] != channel.expected["identity"]:
        raise RuntimeError("Automatic workflow identity changed during startup")
    channel.started = dict(actual, nonce=channel.expected["nonce"])
    channel.send("started")


def wait_for_result(host, prepared, request):
    """Require the same generation, a closed mission and real completed work."""
    state = host.wait()
    channel = _CHANNEL.get()
    if channel is not None:
        actual = dict(_run_identity(host, prepared, request), nonce=channel.expected["nonce"])
        if (channel.completed or actual != channel.started or state["instance"] != "closed"
                or state["exit_code"] != 0 or state["errors"] or state["task_outcome"] != "completed"
                or not host.agent.is_exit() or not host.agent.stage_manager.has_completed_work()):
            raise RuntimeError("Automatic workflow did not complete all required stages and close cleanly")
        channel.completed = True
    return state
