"""Keep the full run and per-case delta for each DUT in one atomic update."""

from contextlib import contextmanager, nullcontext
import fcntl
import json
from pathlib import Path
import re
import shutil

from ..workspace.paths import digest, direct_path, local_path, write_json


_RUN_ID = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{8}")
_RUN_REFERENCE = re.compile(rb"results/(\d{8}T\d{6}Z-[0-9a-f]{8})(?![0-9A-Za-z_-])")


def _state_path(root, dut):
    """Address the run index for one DUT without following an alias."""
    if not isinstance(dut, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", dut):
        raise ValueError(f"请为运行历史选择合法的 DUT 名称（字母或下划线开头，仅含字母、数字、下划线）；"
                         f"收到 dut={dut!r}。")
    return direct_path(local_path(root, f"results/{dut}-runs.json"))


def _valid_entry(row, sequence):
    """Require an addressable run and an invocation order reserved by this index."""
    return (isinstance(row, dict) and isinstance(row.get('run'), str)
            and re.fullmatch(r'results/[a-zA-Z0-9][a-zA-Z0-9_.-]*', row['run']) is not None
            and isinstance(row.get('status'), str) and bool(row['status'])
            and type(row.get('order')) is int and 0 < row['order'] <= sequence)


def case_publication(case):
    """Retain population and verdict for obligations, never as proof of a passing test."""
    row = {"roles": case["roles"], "selftest": case["selftest"], "result": case["status"]}
    if not _valid_population(row):
        raise ValueError("Invalid case population or verdict in the published run")
    return row


def _valid_population(row):
    return (isinstance(row, dict) and type(row.get("selftest")) is bool
            and isinstance(row.get("roles"), list)
            and all(isinstance(role, str) and role for role in row["roles"])
            and row.get("result") in ("PASS", "FAIL", "ERROR", "XPASS", "XFAIL", "SKIP", "UNCERTAIN"))


def _valid_receipt(entry):
    value = entry.get("receipt_digest")
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _valid_publication(entry, *, full):
    """Require a complete inventory and receipt for every published selection."""
    if entry["status"] != "complete" or not _valid_receipt(entry):
        return False
    if not full:
        return _valid_population(entry)
    population = entry.get("population")
    return (type(entry.get("seed")) is int and isinstance(population, dict) and bool(population)
            and all(isinstance(node, str) and node and _valid_population(case)
                    for node, case in population.items()))


def read_run_state(workspace, project, dut):
    """Read only the selected DUT's index; archived runs do not imply publication."""
    root = local_path(workspace, project, allow_root=True).resolve()
    path = _state_path(root, dut)
    identity = {"dut": dut, "project": root.relative_to(Path(workspace).resolve()).as_posix()}
    if not path.exists():
        return {"schema_version": 3, **identity, "sequence": 0, "latest": None, "full": None,
                "delta": {}, "case_attempts": {}}
    try:
        state = json.loads(path.read_bytes())
    except ValueError:
        state = None
    if (not isinstance(state, dict) or state.get("schema_version") != 3
            or any(state.get(key) != value for key, value in identity.items())
            or type(state.get('sequence')) is not int or state['sequence'] < 0
            or not {'latest', 'full'} <= state.keys()
            or any(state.get(key) is not None and not _valid_entry(state[key], state['sequence'])
                   for key in ('latest', 'full', 'previous_full'))
            or any(not isinstance(state.get(slot), dict) or any(
                not _valid_entry(row, state['sequence']) or type(row.get('seed')) is not int
                or not isinstance(row.get('nodeid'), str) or not row['nodeid'] or 'result' not in row
                or key != f"{row['seed']}:{row['nodeid']}" or type(row.get('published')) is not int
                or not row['order'] < row['published'] <= state['sequence']
                for key, row in state[slot].items()) for slot in ('delta', 'case_attempts'))):
        raise ValueError(f"Invalid DUT run index {path}: preserve the results and ask the operator to restore "
                         "the matching index or start a fresh run in a new workspace.")
    latest = state["latest"]
    if ((latest and latest["status"] == "complete" and not _valid_receipt(latest))
            or (state["full"] is not None and not _valid_publication(state["full"], full=True))
            or any(not _valid_publication(row, full=False) for row in state["delta"].values())):
        raise ValueError(f"Invalid case publication in {path}. Restore the matching run index.")
    # Overlapping runs can supersede individual nodes, but all remaining
    # nodes of a selection must still identify the same publication.
    deltas = {}
    for row in state["delta"].values():
        run = row["run"]
        identity = tuple(row[key] for key in ("order", "published", "seed", "receipt_digest"))
        if ((state["full"] and run == state["full"]["run"])
                or deltas.setdefault(run, identity) != identity):
            raise ValueError(f"Conflicting case publications for {run} in {path}. Restore the matching run index.")
    if latest and latest["status"] == "complete":
        full = state["full"]
        if full and full["run"] == latest["run"]:
            published = full["order"], full["receipt_digest"]
        elif latest["run"] in deltas:
            order, _, _, receipt = deltas[latest["run"]]
            published = order, receipt
        else:
            raise ValueError(f"Missing latest publication in {path}. Restore the matching run index.")
        if published != (latest["order"], latest["receipt_digest"]):
            raise ValueError(f"Conflicting latest publication in {path}. Restore the matching run index.")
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
        write_json(path, state)


def finish_run(workspace, project, dut, run, order, seed, cases, *, full=False, error=None, receipt=None,
               coverage_baseline=None):
    """Publish one completed selection or mark the exact failed delta requests."""
    if error is None and (not cases or receipt is None):
        raise ValueError("A completed selection needs case evidence and its receipt")
    with edit_run_state(workspace, project, dut) as state:
        previous_full = state["full"]
        if coverage_baseline is not None and (previous_full is None or previous_full["run"] != coverage_baseline):
            current = previous_full["run"] if previous_full else None
            raise ValueError(f"覆盖复跑期间已发布的全量基线发生了变化（请求基线 {coverage_baseline}，"
                             f"当前全量 {current}）；请改用最新发布的全量基线重新检查。")
        state["sequence"] += 1
        entry = {"run": run, "order": order, "status": error or "complete"}
        attempts = state["case_attempts"]
        if receipt is not None:
            root = local_path(workspace, project, allow_root=True)
            path = local_path(root, run) / "receipt.json"
            write_json(path, receipt)
            entry["receipt_digest"] = digest(path)
        elif error is not None:
            root = local_path(workspace, project, allow_root=True)
            folder = direct_path(local_path(root, run))
            if folder.is_dir():
                attempt = {"schema_version": 3, **entry, "dut": dut}
                write_json(folder / "attempt.json", attempt)
        if state["latest"]["order"] == order:
            state["latest"] = entry
        if full and error is None:
            if state["full"] is None or order > state["full"]["order"]:
                state["previous_full"] = (None if previous_full is None else
                                          {k: previous_full[k] for k in ("run", "status", "order")})
                state["full"] = {**entry, "seed": seed, "population": {
                    node: case_publication(case) for node, case in cases.items()}}
                for key in ("delta", "case_attempts"):
                    state[key] = {identity: row for identity, row in state[key].items()
                                  if row["seed"] != seed or row["published"] >= order}
        elif not full:
            for node, case in cases.items():
                # A targeted PASS for another seed must not overwrite a current failure.
                key = f'{seed}:{node}'
                previous = state["delta"].get(key)
                attempt = attempts.get(key)
                population = case_publication(case) if error is None else {"result": None}
                row = {**entry, "nodeid": node, **population, "seed": seed, "published": state["sequence"]}
                if error is None:
                    if previous is None or order >= previous["order"]:
                        state["delta"][key] = row
                    if attempt is not None and attempt["order"] <= order:
                        del attempts[key]
                elif all(older is None or older["order"] <= order for older in (previous, attempt)):
                    attempts[key] = row
        return {"full_run": state["full"]["run"] if state["full"] else None, "delta_count": len(state["delta"])}


def prune_runs(workspace, project, dut):
    """Remove retired run directories after publishing their replacement."""
    root = local_path(workspace, project, allow_root=True)
    results = direct_path(root / "results")
    removed = 0
    # Coordinate with CASE publication so a referenced run remains available.
    from ..failure_review.report_documents import _lock_register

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
                # Only retire runs whose publication format and order we understand.
                if (not isinstance(record, dict) or record.get("schema_version") != 3
                        or record.get("dut") != dut or record.get("run") != run):
                    continue
            except (OSError, ValueError, TypeError):
                continue
            order = record.get("order")
            if type(order) is not int or not 0 < order < full["order"]:
                continue
            shutil.rmtree(folder)
            removed += 1
    return removed
