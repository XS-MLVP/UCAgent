"""Reconstruct v9 full-selection and targeted replay evidence from signed runs."""

from rca.run_records import reference as run_reference
import json
from hashlib import sha256

from toffee_ut.workspace.paths import direct_path, local_path
from rca.case_review import first_failure
from rca.run_records import archived_run

from .full_review import load_native
from .wave_context import decode_wave_context, signed_wave_context


def reconstruct(work, original):
    repeat = direct_path(local_path(work, "ut_project/results/rerun"))
    meta = json.loads((repeat / "record.json").read_bytes())
    replay = archived_run(repeat, "ut_project", meta["run"])
    a, b = original["record"], replay["record"]
    if run_reference(a) == run_reference(b) or any(
        a[k] != b[k] for k in ("runtime", "source_after", "extra_inputs", "seed", "dut")
    ):
        raise ValueError("Mismatched replay environment")
    failures = {k for k, v in original["cases"]["cases"].items() if v["status"] == "FAIL"}
    if (
        not a["full_selection"]
        or b["full_selection"]
        or set(b["selection"]["targets"]) != failures
        or not failures
        or failures != set(replay["cases"]["cases"])
    ):
        raise ValueError("Incomplete replay selection")

    def observe(folder, run, node):
        case = run["cases"]["cases"][node]
        error = case["phases"].get("call", {}).get("failure")
        first = first_failure(error) if error else None
        if not first or case["status"] != "FAIL" or not case.get("waveforms"):
            raise ValueError(f"Missing reproduced failure or trace for {node}")
        ctx = signed_wave_context(folder, "ut_project", a["dut"], run, node)
        raw = json.dumps(decode_wave_context(ctx)["rows"], sort_keys=True).encode()
        return dict(status="FAIL", first=first, trace=sha256(raw).hexdigest())

    rows = {}
    for node in sorted(failures):
        left, right = observe(work, original, node), observe(repeat, replay, node)
        if left != right:
            raise ValueError(f"Changed first failure or waveform for {node}")
        rows[node] = dict(full=left, replay=right, same=True)
    return json.loads(json.dumps(dict(original=run_reference(a), replay=run_reference(b), rows=rows)))


def verify_reproduction(work, original=None):
    if original is None:
        original, _ = load_native(work)
    expected = reconstruct(work, original)
    if json.loads((work / "rerun.json").read_bytes()) != expected:
        raise ValueError("Changed reproduction summary")
    return expected
