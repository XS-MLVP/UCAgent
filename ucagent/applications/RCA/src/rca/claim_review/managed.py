"""Read-only validation of a sealed task history exported from a managed review."""
import json
import sqlite3
from hashlib import sha256
from pathlib import Path


def verify_managed(root, jobs, rows):
    work = root / "workspace"
    database = work / ".ucagent/master_db/management.sqlite3"
    with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as db:
        (task,) = [
            json.loads(value) for (value,) in db.execute("SELECT data FROM records WHERE collection='tasks'")
        ]
    if (
        task["task_outcome"] != "succeeded"
        or task["evidence_status"] != "accepted"
        or set(rows) != set(jobs)
        or len({row["sub"] for row in rows.values()}) != len(jobs)
    ):
        raise ValueError("Native dispatch or evidence acceptance incomplete")
    child = Path(task["workspace_dir"])
    if (
        child.resolve().parent != work.resolve()
        or task["process_status"] != "stopped"
        or task["exit_code"] != 0
        or task["workflow"] != "rca-frozen:review"
        or json.loads((child / ".ucagent/last_validation.json").read_bytes()).get("passed") is not True
    ):
        raise ValueError("Unexpected Master result")
    # Read either layout by its actual archive, even when replaying on another runtime.
    (history,) = [
        file for name in ("multi_agent", "sessions")
        for file in (child / ".ucagent" / name / "history").glob("*.sqlite3")
    ]
    state = history.parent.parent
    if any(p.is_symlink() for p in (history, history.parent, state)):
        raise ValueError("Linked task history")
    with sqlite3.connect(f"file:{history}?mode=ro", uri=True) as db:
        records = [json.loads(r[0]) for r in db.execute("SELECT data FROM records WHERE collection='subs'")]
    if len(records) != len(jobs) or {r["task_ref"] for r in records} != set(jobs):
        raise ValueError("Incomplete native task history")
    for record in records:
        ref = record["task_ref"]
        row = rows[ref]
        role, prompt = jobs[ref]
        output = f"out/{ref}.json"
        file = child / output
        (sub,) = state.glob(f"*/{record['sub_id']}/1/workspace")
        if (
            record["state"] != "verified"
            or record["profile"] != role
            or row["profile"] != role
            or record["budget"]["backend_turns_used"] != 1
            or record["sub_attempt"] != 1
            or record["artifacts"] != {output: sha256(file.read_bytes()).hexdigest()}
            or record["summary"] != "Checked " + row["digest"]
            or list((sub / "inputs").iterdir()) != [sub / f"inputs/{ref}.txt"]
            or (sub / f"inputs/{ref}.txt").read_bytes() != prompt.encode()
            or (sub / output).read_bytes() != file.read_bytes()
            or json.loads(file.read_bytes()) != row
        ):
            raise ValueError("Changed native task or output")
