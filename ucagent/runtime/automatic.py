"""Bind automatic completion to the task that actually entered this process."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
import os
import re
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


def _worker_identity(host):
    """Fingerprint the actual worker and the plan that reached its stage manager."""
    from ucagent.core.task.business import resolved_business_digest
    agent = host.agent
    return dict(task_id=agent.cfg.get_value("agent_run.task_id"),
                client_id=agent.cfg.get_value("agent_run.client_id"), generation=host.events.generation,
                workspace=str(Path(agent.workspace).resolve()), plan=agent.stage_plan_digest,
                business=resolved_business_digest(agent.cfg.as_dict()))


def begin_automatic_run(host, prepared, request):
    """Capture the worker state before startup commands, separate from the submitting CLI."""
    if request.completion_nonce:
        host.automatic_start = _worker_identity(host)


def automatic_nonce():
    """Bind one worker receipt to the private request even if a task is resumed."""
    channel = _CHANNEL.get()
    return channel.expected["nonce"] if channel else None


def record_admission(task, args):
    """Bind the first frame to the IDs returned by Master before following the execution."""
    channel = _CHANNEL.get()
    if channel is None:
        return
    if channel.started or completion_identity(args.workspace, args.dut, args.config, sys.argv[1:]) != channel.expected["identity"]:
        raise RuntimeError("Automatic submission differs from the requested launch")
    channel.started = dict(channel.expected, pid=os.getpid(), task_id=task["task_id"],
                           client_id=task["client_id"], task_dir=str(Path(task["workspace_dir"]).resolve()))
    channel.send("started")


def accepted_worker(run):
    """Check the durable receipt and worker against this invocation's numbered task."""
    from ucagent.core.task.contracts import WorkflowRunResult
    from ucagent.util.workspace_identity import read_workspace_identity
    root = Path(run["task_dir"])
    selected = Path(run["identity"]["workspace"])
    task_id, client_id = run["task_id"], run["client_id"]
    if (root.resolve() != root or selected not in (root, root.parent)
            or not re.fullmatch("[0-9a-f]{32}", client_id)):
        raise RuntimeError("Invalid automatic task directory or execution")
    identity = read_workspace_identity(root)
    if (not identity or identity.get("task_id") != task_id or identity.get("dut") != run["identity"]["dut"]
            or identity.get("prepared") is not True):
        raise RuntimeError("Invalid automatic task identity")
    history = root.parent / ".ucagent/master_db/task_history" / task_id / client_id
    result = WorkflowRunResult.model_validate_json((history / "accepted/receipt.json").read_bytes())
    worker = json.loads((history / "completed_worker.json").read_text())
    if (worker.get("nonce") != run["nonce"] or result.task_id != task_id or result.client_id != client_id or result.status != "succeeded"
            or result.workflow != identity["workflow"] or worker.get("task_id") != task_id
            or worker.get("client_id") != client_id or worker.get("workspace") != str(root)):
        raise RuntimeError("Automatic completion does not match the admitted task")
    proof = {}
    for key, size in (("generation", 32), ("plan", 64), ("business", 64)):
        value = worker.get(key)
        if not isinstance(value, str) or not re.fullmatch(f"[a-f0-9]{{{size}}}", value):
            raise RuntimeError(f"Invalid automatic workflow {key}")
        proof[key] = value
    return proof


def record_acceptance(task, args):
    """Only mark completion after the admitted execution has been accepted by Master."""
    channel = _CHANNEL.get()
    if channel is None:
        return
    if (not channel.started or completion_identity(args.workspace, args.dut, args.config, sys.argv[1:]) != channel.started["identity"]
            or any(task.get(key) != channel.started[key] for key in ("task_id", "client_id"))
            or task.get("task_outcome") != "succeeded" or task.get("evidence_status") != "accepted"):
        raise RuntimeError("Automatic workflow was not accepted for this invocation")
    channel.started.update(accepted_worker(channel.started))
    channel.completed = True


def wait_for_result(host, prepared, request):
    """Require the same generation, a closed mission and real completed work."""
    state = host.wait()
    if request.completion_nonce:
        from ucagent.util.persistence import atomic_json
        actual = _worker_identity(host)
        if (actual != host.automatic_start or state["instance"] != "closed" or state["exit_code"] != 0
                or state["errors"] or state["task_outcome"] != "completed" or not host.agent.is_exit()
                or not host.agent.stage_manager.has_completed_work()):
            raise RuntimeError("Automatic workflow did not complete all required stages and close cleanly")
        directory = Path(host.agent.cfg.get_value("agent_run.result_path")).parent
        atomic_json(directory / "completed_worker.json", dict(actual, nonce=request.completion_nonce), private=True)
    return state
