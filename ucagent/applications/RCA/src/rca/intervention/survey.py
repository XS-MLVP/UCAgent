"""Supplement the pre-registered failure window with whole-run waveform checks."""

from .archive import require
from .native import capture, trace
from ..claim_review.wave_context import decode_wave_context


def full_waves(job, result, claim):
    """Read every native trace. Keep static tests visible without claiming pin coverage."""
    from toffee_ut.simulation.pytest_runner import archived_run

    (task,) = (job / "work").glob("task-*@*")
    full = result["full"]
    run = archived_run(task, "ut_project", full["run"])
    waves = dict(full["waves"])
    for node, row in full["cases"].items():
        if row["role"] in ("native", "mixed_helper") and node not in waves:
            waves[node] = trace(task, claim["dut"], run, node, claim, allow_static=True)
    require(len({v["path"] for v in waves.values()}) == len(waves), "Ambiguous per-node trace")
    target = claim["target"]
    extra = claim["witness"] if claim.get("protocol", {}).get("extra_witness") else None
    relative, ctx = capture(task, claim["dut"], run, target, extra_signal=extra)
    require(
        relative == waves[target]["path"] and ctx["wave_sha256"] == waves[target]["sha256"],
        "Target waveform drift",
    )
    return waves, decode_wave_context(ctx)["rows"]


def _handshakes(claim, left, right):
    """Check accepted requests at the capture edge, also when ready subsequently falls."""
    signal, witness = claim["signal"], claim["witness"]
    if not signal.endswith("_resp_valid"):
        return None
    port = signal.removesuffix("_resp_valid")
    valid, ready = port + "_req_valid", port + "_req_ready"
    pins = ("reset", valid, ready, signal, witness)
    if any(not set(pins) <= row[0]["before"].keys() for row in (left, right)):
        return None
    accepted, lost, blocked, changed = [], [], [], []
    window = []
    for old, new in zip(left, right):
        cycle = old["cycle"]
        a, b = old["before"], new["before"]
        x, y = old["settled"], new["settled"]
        if abs(cycle - claim["cycle"]) <= 2:

            def sample(before, settled):
                return dict(
                    valid=before[valid],
                    ready=before[ready],
                    ready_after=settled[ready],
                    output=settled[signal],
                    witness=settled[witness],
                )

            window.append(dict(cycle=cycle, time=old["time"], original=sample(a, x), candidate=sample(b, y)))
        if a["reset"] != 0 or a[valid] != 1:
            continue
        if a[ready] != b[ready]:
            changed.append(cycle)
        if a[ready] == 1 and x[signal] == 1:
            accepted.append(cycle)
            if y[signal] != 1:
                lost.append(cycle)
        if a[ready] == 0:
            blocked.append(dict(cycle=cycle, before=x[signal], after=y[signal], witness=y[witness]))
    return dict(
        window=window,
        accepted_responses=len(accepted),
        lost_responses=lost,
        blocked=blocked,
        ready_changes=changed,
    )


def _target_differences(left, right):
    """Bounded diagnostics for the whole trigger, independent of pass/fail counts."""
    counts, examples = {}, []
    for a, b in zip(left, right):
        for phase in ("before", "settled"):
            x, y = a[phase], b[phase]
            for pin in sorted(x.keys() | y.keys()):
                if x.get(pin) == y.get(pin):
                    continue
                counts[pin] = counts.get(pin, 0) + 1
                if len(examples) < 24:
                    examples.append(
                        dict(
                            cycle=a["cycle"], phase=phase, pin=pin, original=x.get(pin), candidate=y.get(pin)
                        )
                    )
    return dict(counts=counts, differences=sum(counts.values()), examples=examples)


def compare_waves(claim, before, after):
    old, left = before
    new, right = after
    require(old.keys() == new.keys(), "Native waveform inventory drift")
    static, inputs, outputs = [], [], []
    extension = 0
    extra = {}
    for n in sorted(old):
        a, b = old[n], new[n]
        if a["cycles"] == b["cycles"] == 0:
            static.append(n)
            continue
        if a["cycles"] != b["cycles"] or a.get("inputs") != b.get("inputs"):
            if (
                n == claim["target"]
                and claim.get("protocol")
                and b["cycles"] > a["cycles"]
                and a.get("edge_inputs")
                and b.get("edge_inputs", [])[: a["cycles"]] == a["edge_inputs"]
            ):
                extension = b["cycles"] - a["cycles"]
            else:
                inputs.append(n)
        if a.get("outputs") != b.get("outputs"):
            outputs.append(n)
    if claim.get("protocol"):
        required = claim["protocol"].get("protected", [])
        context = {}
        for item in required:
            i, name = item["cycle"], item["signal"]
            key = f"{i}/{name}"
            require(
                i < len(left) and left[i]["settled"].get(name) == item["value"],
                "Original protected observation drift",
            )
            context[key] = dict(
                before=item["value"], after=right[i]["settled"].get(name) if i < len(right) else None
            )
        extra["protected"] = context
        extra["protected_losses"] = [k for k, v in context.items() if v["before"] != v["after"]]
        extra["scope"] = "common_prefix_through_failure" if extension else "full_trace"
        extra["extension_cycles"] = extension
    handshakes = None if claim["target"] in inputs else _handshakes(claim, left, right)
    return dict(
        **extra,
        sampled=len(old) - len(static),
        static=static,
        edges=sum(v["cycles"] for v in old.values()),
        candidate_edges=sum(v["cycles"] for v in new.values()),
        input_changes=inputs,
        output_changes=outputs,
        outside_target=[n for n in outputs if n != claim["target"]],
        handshake=handshakes,
        target_differences=None if claim["target"] in inputs else _target_differences(left, right),
    )


def classify_outputs(before, after, *, phases=False):
    """Describe changed outputs without relabeling the preregistered pass/fail result."""
    a, b = [decode_wave_context(ctx)["rows"] for ctx in (before, after)]
    fields = {}
    counts = {"inactive_payload": 0, "valid_payload": 0, "unqualified": 0}
    exemplars = []
    active={}
    for x, y in zip(a, b):
        for phase in ("before", "settled"):
            u, v = x[phase], y[phase]
            for pin in sorted(u.keys() & v.keys()):
                if u[pin] == v[pin] or before["directions"][pin] != "Output":
                    continue
                valid = pin.split("_bits_", 1)[0] + "_valid" if "_bits_" in pin else None
                category = "unqualified"
                if (
                    valid
                    and before["directions"].get(valid) == "Output"
                    and after["directions"].get(valid) == "Output"
                ):
                    if u.get(valid) == v.get(valid) == 0:
                        category = "inactive_payload"
                    elif u.get(valid) == 1 or v.get(valid) == 1:
                        category = "valid_payload"
                fields[pin] = fields.get(pin, 0) + 1
                counts[category] += 1
                if not (x["cycle"]==0 and phase=="before") and not (u.get("reset")==v.get("reset")==1):
                    active[pin]=active.get(pin,0)+1
                if len(exemplars) < 3:
                    exemplars.append(
                        dict(
                            cycle=x["cycle"],
                            phase=phase,
                            pin=pin,
                            before=u[pin],
                            after=v[pin],
                            qualifier=valid,
                            valid_before=u.get(valid),
                            valid_after=v.get(valid),
                        )
                    )
    same_grid = before["times"] == after["times"] and before["directions"] == after["directions"]
    return dict(
        **({"post_reset":active} if phases else {}),
        counts=counts,
        pins=fields,
        same_grid=same_grid,
        examples=exemplars,
        inactive_payload_only=bool(
            same_grid
            and counts["inactive_payload"]
            and not counts["valid_payload"]
            and not counts["unqualified"]
        ),
    )


def phase_summary(evidence):
    """Separate raw output changes (including reset) from observable effects."""
    from collections import Counter
    signals=Counter()
    totals=Counter()
    for record in evidence.values():
        phase=record.get("post_reset")
        if phase is None:
            totals["unclassified_nodes"]+=1
            continue
        if not phase and record["same_grid"]:
            totals["initialization_only"]+=1
        if phase:
            totals["post_reset_nodes"]+=1
        if not record["same_grid"]:
            totals["time_grid_changes"]+=1
        signals.update(phase)
    return dict(cases=dict(totals),signals=dict(signals.most_common(12)),
                all_signal_count=len(signals),scope="non_target_excluding_recovered")


def collateral_evidence(request, old_job, new_job, old, new, nodes,*,phases=False):
    from toffee_ut.simulation.pytest_runner import archived_run

    if not nodes:
        return {}
    pairs = []
    for job, result in ((old_job, old), (new_job, new)):
        (task,) = (job / "work").glob("task-*@*")
        run = archived_run(task, "ut_project", result["full"]["run"])
        pairs.append((task, run))
    summary = {}
    for node in nodes:
        views = []
        for task, run in pairs:
            _, ctx = capture(task, request["dut"], run, node, allow_static=True)
            views.append(ctx)
        if all(ctx["edges"] for ctx in views):
            summary[node] = classify_outputs(*views,phases=phases)
        else:
            summary[node] = dict(inactive_payload_only=False, gap="no_common_clock")
    return summary
