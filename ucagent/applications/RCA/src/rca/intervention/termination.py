"""Use an explicit UCAgent completion receipt when a terminal detached.

The original launcher exit code stays unknown. A failed launcher, incomplete
worker or contradictory completion record can never be upgraded by this path.
"""

from ..runtime import receipt_context
from datetime import datetime
import json
from pathlib import Path

from .archive import digest, read, require
from .contract import write

MARKER = "worker-completion.json"


def worker_completion(job):
    from .reuse import check_transport

    require(
        not any((job / name).exists() or (job / name).is_symlink() for name in ("run.exit", "end")),
        "Launcher evidence exists",
    )
    (task,) = (job / "work").glob("task-*@*")
    info = task / ".ucagent"
    (result,) = (job / "work/.ucagent/master_db/task_history").glob("*/*/run_result.json")
    reported = result.with_name("reported_result.json")
    worker, state = read(result), read(info / "ucagent_info.json")
    validation = read(info / "last_validation.json")
    mode = worker["workflow"]
    stage = mode.partition(":")[2]
    (stream,) = (info / "sessions").glob("*/single/stdout.log")
    (log,) = (job / "codex/sessions").rglob("*.jsonl")
    session = read(stream.with_name("session.json"))["session_id"]
    check_transport(job, task)
    require(
        mode.startswith(("rca-inquiry:", "rca:"))
        and mode == state["workflow_ref"]
        and mode == receipt_context(task)["launch_context"]["workflow_ref"]
        and result.parent.name == worker["client_id"]
        and result.parent.parent.name == worker["task_id"]
        and task.name.split("@")[0] == worker["task_id"]
        and all(worker[k] and worker[k] == state[k] for k in ("client_id", "task_id", "workspace_id"))
        and worker == read(reported)
        and worker["status"] == "succeeded"
        and worker["error"] is None
        and worker["stages"] == [dict(index=0, name=stage, completed=True, skipped=False)]
        and state["all_completed"] is True
        and state["is_agent_exit"] is True
        and state["stage_index"] == 1
        and validation["operation"] == "Complete"
        and validation["passed"] is True
        and validation["stage_index"] == 0,
        "Unconfirmed UCAgent worker completion",
    )
    events = [json.loads(s) for s in log.read_text().splitlines()]
    turns = [json.loads(s)["type"] for s in stream.read_text().splitlines() if s.startswith("{")]
    (meta,) = [e["payload"] for e in events if e["type"] == "session_meta"]
    endings = [
        e["payload"]["type"]
        for e in events
        if e["type"] == "event_msg" and e["payload"].get("type") in ("task_complete", "turn_aborted", "error")
    ]
    start = read(job / "start")
    # Timestamp of the actual Master report, never the time the audit was invoked.
    boundary = reported.stat().st_mtime
    require(
        type(start) is int
        and start <= state["time_begin"] <= validation["time"] <= state["time_end"] <= boundary
        and session == meta["id"]
        and session in log.name
        and meta["cwd"] == str(task)
        and endings == ["task_complete"]
        and not events[-1]["payload"].get("error")
        and events[-1]["payload"].get("type") == "task_complete"
        and start <= datetime.fromisoformat(events[-1]["timestamp"]).timestamp() <= boundary
        and turns
        and turns[-1] == "turn.completed"
        and not {"turn.failed", "error"}.intersection(turns),
        "Incomplete or mismatched Codex completion",
    )
    files = [
        result,
        reported,
        info / "ucagent_info.json",
        info / "last_validation.json",
        stream,
        stream.with_name("session.json"),
        log,
        job / "run.log",
        job / "start",
    ]
    return dict(
        source="ucagent_worker",
        exit_code=None,
        session=session,
        workflow=mode,
        start=start,
        end=int(boundary),
        end_source="reported_result.mtime",
        files={str(f.relative_to(job)): digest(f) for f in files},
    )


def termination(job):
    marker = job / MARKER
    if marker.exists() or marker.is_symlink():
        receipt = worker_completion(job)
        require(read(marker) == receipt, "Changed worker completion receipt")
        return dict(
            start=receipt["start"], end=receipt["end"], exit_code=None, worker_completion=digest(marker)
        )
    return dict(start=read(job / "start"), end=read(job / "end"), exit_code=read(job / "run.exit"))


def accepted(job, proof):
    if (job / MARKER).exists():
        status = termination(job)
        return proof.get("worker_completion") == status["worker_completion"]
    return read(job / "run.exit") == 0 and "worker_completion" not in proof


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    job = parser.parse_args().job.absolute()
    require(job == job.resolve(strict=True), "Linked job")
    receipt = worker_completion(job)
    write(job / MARKER, receipt)
    print(receipt["workflow"], receipt["session"], "worker succeeded, launcher exit unknown")
