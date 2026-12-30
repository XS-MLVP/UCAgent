"""Counterfactual input vectors executed by the original signed ToffeeUT/Picker fixture."""

from rca.run_records import reference as run_reference
import json
import re
import shutil

from rca.run_records import archived_run, run_tests

from .delegated import seal
from .full_review import load_native
from .wave_context import decode_wave_context, signed_wave_context


class InvalidIntervention(ValueError):
    """The requested change is not a valid, effective drive."""


def vectors(context, edits):
    if context["start"] != 0 or not 1 <= context["edges"] <= 1024 or not 1 <= len(edits) <= 16:
        raise ValueError("Expected a complete bounded clock trace and 1..16 edits")
    pins = sorted(k for k, v in context["directions"].items() if v == "Input")
    rows = decode_wave_context(context)["rows"]
    # Picker records the Step drive at the edge itself. Check both sides on replay.
    base = [{k: row["settled"][k] for k in pins} for row in rows]
    if any(r["before"][k] != base[i - 1][k] for i, r in enumerate(rows) if i for k in pins):
        raise ValueError("Input changed between recorded drives")
    if not pins or any(
        type(v) is not int or not 0 <= v < 2 ** context["widths"][k] for row in base for k, v in row.items()
    ):
        raise ValueError("Incomplete input vector")
    changed = [dict(v) for v in base]
    seen = set()
    for edit in edits:
        cycle, pin, value = edit["cycle"], edit["pin"], edit["value"]
        if (
            type(cycle) is not int
            or not 0 <= cycle < len(base)
            or pin not in pins
            or pin in {"clock", "reset"}
            or base[cycle].get("reset") != 0
            or type(value) is not int
            or not 0 <= value < 2 ** context["widths"][pin]
            or (cycle, pin) in seen
            or base[cycle][pin] == value
        ):
            raise InvalidIntervention("Invalid, repeated or ineffective pin intervention")
        seen.add((cycle, pin))
        changed[cycle][pin] = value
    return base, changed


def _source(top, vectors):
    if not re.fullmatch("[A-Za-z_][A-Za-z0-9_]*", top):
        raise ValueError("Invalid fixture name")
    code = f"from {top}_api import *\n"
    for label, inputs in zip(("reference", "changed"), vectors, strict=True):
        code += f"""
def test_{label}(dut):
    for values in {inputs!r}:
        for name, value in values.items():
            getattr(dut, name).value = value
        dut.Step(1)
"""
    if len(code) > 4000000:
        raise ValueError("Stimulus exceeds size budget")
    return code.encode()


def probe(work, dest, node, edits, *, execute=True):
    work, dest = work.resolve(strict=True), dest.resolve()
    if work == dest or work in dest.parents or dest in work.parents:
        raise ValueError("Probe and source must be separate")
    if not execute and any(not (dest / f).is_file() for f in ("plan.json", "record.json", "verified.json")):
        raise ValueError("Missing archived Picker control")
    original, _ = load_native(work)
    record = original["record"]
    top = record["dut"]
    ctx = signed_wave_context(work, "ut_project", top, original, node)
    pair = vectors(ctx, edits)
    source = _source(top, pair)
    lib = work / "ut_project/dut" / top / "__init__.py"
    ports = {
        k: max(int(width), 1)
        for k, width in re.findall(r"self\.(\w+)\s*=\s*xsp\.XData\((\d+), xsp\.XData\.In\)", lib.read_text())
        if k != "clock"
    }
    if ports != {k: ctx["widths"][k] for k in pair[0][0]}:
        raise ValueError("Picker port directions or widths differ")
    relative = "tests/test_rca_counterfactual.py"
    if (work / "ut_project" / relative).exists():
        raise ValueError("Fixture name collision")
    seal(
        dest / "plan.json",
        dict(signature=run_reference(record), wave=ctx["wave_sha256"], node=node, edits=edits),
    )
    if not (dest / "record.json").exists():
        if not execute:
            raise ValueError("Missing archived Picker record")
        for name in (top + "_RTL", "ut_project"):
            shutil.copytree(
                work / name,
                dest / name,
                ignore=shutil.ignore_patterns(
                    "results", "__pycache__", ".pytest_cache", "*.fst", "open", "closed"
                ),
            )
        shutil.copyfile(work / "specification.md", dest / "specification.md")
        inv = "ut_project/results/input_inventory.json"
        (dest / inv).parent.mkdir()
        shutil.copyfile(work / inv, dest / inv)
        seal(dest / "ut_project" / relative, source)
        result = run_tests(
            dest, top, targets=[relative], seed=record["seed"], workers=1, timeout=300, waveforms=True
        )
        if not result["ok"]:
            raise RuntimeError(str(result.get("error", "Probe execution failed"))[:400])
        seal(dest / "record.json", dict(run=result["run"]))
    if (dest / "ut_project" / relative).read_bytes() != source:
        raise ValueError("Changed probe fixture")
    run = archived_run(dest, "ut_project", json.loads((dest / "record.json").read_bytes())["run"])
    outcome, _ = inspect_probe(dest, record, ctx, pair, run)
    seal(dest / "verified.json", outcome)
    return outcome


def inspect_probe(dest, record, ctx, pair, run):
    """Compare a verified Picker run without launching a simulation or writing evidence."""
    top = record["dut"]
    relative = "tests/test_rca_counterfactual.py"
    meta = run["record"]
    a, b = record["source_after"], meta["source_after"]
    if (
        run_reference(record) == meta["signature"]
        or any(record[k] != meta[k] for k in ("seed", "dut", "runtime", "extra_inputs"))
        or {k for k in set(a) | set(b) if a.get(k) != b.get(k)} != {relative}
        or not any(k.endswith(".so") for k in a)
    ):
        raise ValueError("Probe runtime, dynamic library or sources differ")
    old = decode_wave_context(ctx)["rows"]
    outputs = sorted(k for k, d in ctx["directions"].items() if d == "Output")
    if not outputs or len(run["cases"]["cases"]) != 2:
        raise ValueError("Expected both controls and output pins")
    hashes, changes = [], []
    for label, inputs in zip(("reference", "changed"), pair, strict=True):
        case = relative + "::test_" + label
        sample = run["cases"]["cases"][case]
        if (
            sample["status"] != "PASS"
            or sample["selftest"]
            or len(sample["native_duts"]) != 1
            or sample["declared_native_seed"] != record["seed"]
        ):
            raise ValueError("Missing native Picker run")
        trace = signed_wave_context(dest, "ut_project", top, run, case)
        hashes.append(trace["wave_sha256"])
        if any(trace[k] != ctx[k] for k in ("directions", "widths", "edges", "clock")):
            raise ValueError("Probe sampling changed")
        for i, (row, base, expected) in enumerate(
            zip(decode_wave_context(trace)["rows"], old, inputs, strict=True)
        ):
            previous = inputs[i - 1] if i else base["before"]
            if any(row["before"][k] != previous[k] or row["settled"][k] != v for k, v in expected.items()):
                raise ValueError(f"Unexpected pin at {i}")
            for edge in ("before", "settled"):
                for pin in outputs:
                    left, right = base[edge][pin], row[edge][pin]
                    if left != right:
                        if label == "reference":
                            raise ValueError(f"Original output not reproduced at {i} {edge} {pin}")
                        changes.append(dict(cycle=i, edge=edge, pin=pin, original=left, changed=right))
    outcome = dict(
        scope="local_counterfactual_only",
        original=run_reference(record),
        signature=meta["signature"],
        waves=hashes,
        inputs=len(pair[0][0]),
        outputs=len(outputs),
        cycles=len(old),
        first=changes[:1],
        differences=len(changes),
    )
    return outcome, changes
