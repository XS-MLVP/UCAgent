"""Keep the full run and per-case delta for each DUT in one atomic update."""

from contextlib import contextmanager, nullcontext
import fcntl
import hmac
import json
from pathlib import Path
import re
import shutil

from .paths import direct_path, local_path, write_json
from .runner import _signature, archived_run, validate_run


_RUN_ID = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{8}")
_RUN_REFERENCE = re.compile(rb"results/(\d{8}T\d{6}Z-[0-9a-f]{8})(?![0-9A-Za-z_-])")


def _state_path(root, dut):
    """Address the run index for one DUT without following an alias."""
    if not isinstance(dut, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", dut):
        raise ValueError("Select a valid DUT for the run history")
    return direct_path(local_path(root, f"results/{dut}-runs.json"))


def read_run_state(workspace, project, dut):
    """Read the signed index or identify the existing signed run when upgrading a workspace."""
    root = local_path(workspace, project, allow_root=True).resolve()
    path = _state_path(root, dut)
    identity = {"dut": dut, "project": root.relative_to(Path(workspace).resolve()).as_posix()}
    if path.is_file():
        state = json.loads(path.read_bytes())
        if not isinstance(state, dict):
            raise ValueError(f"Invalid run history: {path.name}")
        signature = state.pop("signature", "")
        if (not isinstance(signature, str) or not hmac.compare_digest(signature, _signature(workspace, state))
                or any(state.get(key) != value for key, value in identity.items())):
            raise ValueError(f"Run history changed: {path.name}")
        return state
    state = {**identity, "sequence": 0, "latest": None, "full": None, "delta": {}, "case_attempts": {}}
    latest = local_path(root, "results/latest.json")
    if latest.is_file():
        legacy = json.loads(latest.read_bytes())
        if not isinstance(legacy, dict):
            raise ValueError("Invalid run receipt in results/latest.json")
        signature = legacy.pop("signature", "")
        if legacy.get("dut") == dut:
            if not isinstance(signature, str) or not hmac.compare_digest(signature, _signature(workspace, legacy)):
                raise ValueError("Run receipt is missing or changed; check results/latest.json")
            state["latest"] = {"run": legacy["run"], "order": 0, "status": "complete"}
            if legacy["full_selection"] is True:
                state["full"] = state["latest"]
            else:
                try:
                    signed = {**legacy, "signature": signature}
                    cases = validate_run(workspace, project, signed, current=False, historical=True)["cases"]["cases"]
                except (OSError, ValueError, KeyError, TypeError):
                    cases = {}
                state["delta"] = {
                    node: {**state["latest"], "seed": legacy["seed"], "result": case["status"], "published": 0}
                    for node, case in cases.items()
                }
                # A previously selected delta may have displaced the last full pointer.
                for receipt in sorted(latest.parent.glob("*/receipt.json"), reverse=True):
                    run = f"results/{receipt.parent.name}"
                    try:
                        candidate = json.loads(direct_path(receipt).read_bytes())
                        if (candidate.get("schema_version", 1) != 1 or candidate.get("dut") != dut
                                or candidate.get("full_selection") is not True):
                            continue
                        archived_run(workspace, project, run, current=False, historical=True)
                    except (OSError, ValueError, KeyError, TypeError, AttributeError):
                        continue
                    state["full"] = {"run": run, "order": 0, "status": "complete"}
                    break
    return state


@contextmanager
def edit_run_state(workspace, project, dut):
    """Serialize index updates while allowing test processes to run independently."""
    root = local_path(workspace, project, allow_root=True).resolve()
    path = _state_path(root, dut)
    lock = direct_path(path.with_suffix(".lock"))
    with lock.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        state = read_run_state(workspace, project, dut)
        yield state
        write_json(path, {**state, "signature": _signature(workspace, state, create=True)})


def finish_run(workspace, project, dut, run, order, seed, cases, *, full=False, error=None, receipt=None,
               coverage_baseline=None):
    """Publish one completed selection or mark the exact failed delta requests."""
    with edit_run_state(workspace, project, dut) as state:
        previous_full = state["full"]
        if coverage_baseline is not None and (previous_full is None or previous_full["run"] != coverage_baseline):
            raise ValueError("The published baseline changed during the coverage rerun")
        state["sequence"] += 1
        entry = {"run": run, "order": order, "status": error or "complete"}
        attempts = state.setdefault("case_attempts", {})
        if receipt is not None:
            root = local_path(workspace, project, allow_root=True)
            write_json(local_path(root, run) / "receipt.json", receipt)
        elif error is not None:
            root = local_path(workspace, project, allow_root=True)
            folder = direct_path(local_path(root, run))
            if folder.is_dir():
                attempt = {**entry, "dut": dut}
                write_json(folder / "attempt.json", {**attempt, "signature": _signature(workspace, attempt)})
        if state["latest"]["order"] == order:
            state["latest"] = entry
        if full and error is None:
            if state["full"] is None or order > state["full"]["order"]:
                state["previous_full"] = previous_full if coverage_baseline is not None else None
                state["full"] = entry
                for key in ("delta", "case_attempts"):
                    state[key] = {node: row for node, row in state[key].items()
                                  if row["seed"] != seed or row["published"] >= order}
        elif not full:
            for node, status in cases.items():
                previous = state["delta"].get(node)
                attempt = attempts.get(node)
                row = {**entry, "result": status, "seed": seed, "published": state["sequence"]}
                if error is None:
                    if previous is None or order >= previous["order"]:
                        state["delta"][node] = row
                    if attempt is not None and attempt["order"] <= order:
                        del attempts[node]
                elif all(older is None or older["order"] <= order for older in (previous, attempt)):
                    attempts[node] = row
        return {"full_run": state["full"]["run"] if state["full"] else None, "delta_count": len(state["delta"])}


def prune_runs(workspace, project, dut):
    """Remove retired run directories after publishing their replacement."""
    root = local_path(workspace, project, allow_root=True)
    results = direct_path(root / "results")
    removed = 0
    # Coordinate with CASE publication. Once its signed binding exists, it pins the run.
    from .case_pack import _lock_register

    open_cases = direct_path(root / "docs/bugs/open")
    with (_lock_register(open_cases) if open_cases.is_dir() else nullcontext()), edit_run_state(workspace, project, dut) as state:
        full = state["full"]
        if not full:
            return removed
        pinned = {row["run"] for row in (full, state.get("previous_full"), state["latest"],
                                         *state["delta"].values(), *state.get("case_attempts", {}).values()) if row}
        for directory in (root / "docs", results / "case-reviews"):
            for path in direct_path(directory).rglob("*"):
                if path.is_symlink():
                    direct_path(path)
                if path.suffix in {".md", ".json", ".yaml", ".yml"} and path.is_file():
                    pinned.update(f"results/{name.decode('ascii')}" for name in
                                  _RUN_REFERENCE.findall(direct_path(path).read_bytes()))
        for folder in sorted(results.iterdir()):
            if not _RUN_ID.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
                continue
            run = f"results/{folder.name}"
            if run in pinned:
                continue
            record_path = folder / "receipt.json"
            if not record_path.exists():
                record_path = folder / "attempt.json"
            try:
                record = json.loads(direct_path(record_path).read_bytes())
                if not isinstance(record, dict) or record.get("dut") != dut or record.get("run") != run:
                    continue
                signature = record.pop("signature", "")
                if not isinstance(signature, str) or not hmac.compare_digest(signature, _signature(workspace, record)):
                    continue
            except (OSError, ValueError, TypeError):
                continue
            order = record.get("order")
            if type(order) is int:
                if order >= full["order"]:
                    continue
            elif folder.name.split("-", 1)[0] >= Path(full["run"]).name.split("-", 1)[0]:
                # Older receipts have only a UTC second, so retain ambiguous ties.
                continue
            shutil.rmtree(folder)
            removed += 1
    return removed
