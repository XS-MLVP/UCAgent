"""Extra registered signals can be outside the default io_* waveform projection."""

from .archive import read, require, run_at
from ..claim_review.wave_context import signed_wave_context, decode_wave_context
from ..validation import fingerprint


def extend(ctx, extra):
    if not extra:
        return ctx
    for k in ("scope", "wave_sha256", "times", "clock", "edges", "start"):
        require(ctx[k] == extra[k], "Unbound additional signal")
    decode_wave_context(extra)
    merged = {k: v for k, v in ctx.items() if k != "context_sha256"}
    for k in ("widths", "directions", "io_delta"):
        require(not ctx[k].keys() & extra[k].keys(), "Repeated context pin")
        merged[k] = {**ctx[k], **extra[k]}
    return dict(merged, context_sha256=fingerprint(merged))


def evidence(work, original, scope):
    archive = read(original / "archive.json")
    runs = archive["runs"]
    node = scope["target"]
    names = [scope["witness"]]
    values = {}
    for name, base in (("original", work), ("replay", work / "ut_project/results/rerun")):
        run = run_at(base, runs[name])
        ctx = signed_wave_context(base, "ut_project", runs["dut"], run, node, signals=names)
        values[name] = ctx
    require(
        decode_wave_context(values["original"])["rows"] == decode_wave_context(values["replay"])["rows"],
        "Different historical witness",
    )
    return dict(target=node, contexts=values)


def selected(claim):
    if claim.get("protocol", {}).get("focused"):
        return [claim["target"], *claim["controls"]]
    return list(claim["failures"]) + claim["controls"]


def hdl(inputs):
    return {name: value for name, value in inputs.items() if name.endswith((".sv", ".v", ".vh", ".svh"))}


def registered_selection(claim):
    selection = dict(dut=claim["dut"], seed=claim["seed"], targets=selected(claim), probe_only=True)
    if "native_window" in claim:
        selection["native_window"] = claim["native_window"]
    return selection


def observation_window(ctx, cycle, signal, witness, protocol):
    """Request a bounded, classified window; the agent chooses the tools and verifies the scope."""
    scope = ctx["scope"] + "."
    pins = list(dict.fromkeys(["reset", signal, witness, *protocol.get("additional_pins", [])]))
    by_direction = {
        dir: [scope + k for k in pins if ctx["directions"].get(k) == dir]
        for dir in ("Input", "Output", "Implicit")
    }
    times = ctx["times"]
    return dict(
        begin_time=max(0, times[max(cycle - 2, 0)] - 1),
        end_time=times[min(len(times) - 1, cycle + 1)] + 1,
        at_time=times[cycle],
        signal_groups=dict(
            clocks=[scope + ctx["clock"]],
            inputs=by_direction["Input"],
            outputs=by_direction["Output"],
            internal=by_direction["Implicit"],
        ),
    )
