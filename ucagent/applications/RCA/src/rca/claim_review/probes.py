"""Bounded keyed-event perturbations, relative to an accepted request."""

from rca.run_records import reference as run_reference
from pydantic import BaseModel, ConfigDict, Field

from ..validation import fingerprint
from .wave_context import decode_wave_context, signed_wave_context


class EventPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    signature: str = Field(min_length=1)
    node: str = Field(min_length=1)
    event_valid: str
    event_key: str
    request_valid: str
    request_ready: str
    request_key: str
    requests: list[int] = Field(min_length=1)
    response_valid: str
    response_data: str
    delay: int = Field(ge=0, le=1023)
    key_shift: int
    offsets: list[int]
    masks: list[int]


def generate_pairs(target, key_shift, offsets, masks, *, width=64):
    """Place one unrelated event at every other registered pre-request offset."""
    if (
        type(width) is not int
        or not 1 <= width <= 256
        or type(target) is not int
        or not 0 <= target < (1 << width)
        or type(key_shift) is not int
        or not 0 <= key_shift < width
        or len(offsets) < 2
        or not masks
        or len(offsets) * (len(offsets) - 1) * len(masks) > 24
        or any(type(x) is not int or not -1024 <= x < 0 for x in offsets)
        or any(type(m) is not int or not 0 < m < 1 << (width - key_shift) for m in masks)
        or len(set(offsets)) != len(offsets)
        or len(set(masks)) != len(masks)
    ):
        raise ValueError("Expected unique, bounded pre-request offsets and distinct nonzero key masks")
    return [
        dict(reference={t: target}, perturbation={t: target, u: target ^ (m << key_shift)})
        for t in offsets
        for u in offsets
        if t != u
        for m in masks
    ]


def event_vectors(ctx, plan):
    pins = [plan.event_valid, plan.event_key, plan.request_valid, plan.request_ready,
            plan.request_key, plan.response_valid, plan.response_data]
    widths = ctx["widths"]
    if (ctx["start"] or not 1 <= ctx["edges"] <= 1024 or len(set(pins)) != len(pins)
            or {"clock", "reset", ctx["clock"]} & set(pins)
            or [ctx["directions"].get(p) for p in pins] != ["Input", "Input", "Input", "Output",
                                                            "Input", "Output", "Output"]
            or any(widths[p] != 1 for p in (pins[0], pins[2], pins[3], pins[5]))
            or widths[plan.event_key] != widths[plan.request_key]):
        raise ValueError("Incomplete trace or invalid event interface")
    rows = [r["settled"] for r in decode_wave_context(ctx)["rows"]]
    first = plan.requests[0]
    last = plan.requests[-1] + plan.delay
    if (sorted(set(plan.requests)) != plan.requests or first < 0 or last >= len(rows)
            or not plan.offsets or first + min(plan.offsets) < 0
            or any(r.get("reset") != 0 for r in rows[first + min(plan.offsets):last + 1])):
        raise ValueError("Invalid or reset-crossing request window")
    target = rows[first][plan.request_key]
    pairs = generate_pairs(target, plan.key_shift, plan.offsets, plan.masks, width=widths[plan.event_key])
    slots = {first + t for t in plan.offsets}
    if any(rows[t][plan.event_valid] != 0 for t in range(min(slots), last + 1) if t not in slots):
        raise ValueError("Unplanned event in the observation window")
    if any(rows[t][plan.request_key] >> plan.key_shift != target >> plan.key_shift for t in plan.requests):
        raise ValueError("Different request keys")
    variants, comparisons = {}, []
    for pair in pairs:
        labels = {}
        for name, events in pair.items():
            label = ",".join(f"{t}:{v}" for t, v in sorted(events.items()))
            labels[name] = label
            variants[label] = [
                dict(cycle=first + t, pin=pin, value=value)
                for t in sorted(plan.offsets)
                for pin, value in ((plan.event_valid, int(t in events)), (plan.event_key, events.get(t, 0)))
                if rows[first + t][pin] != value
            ]
        comparisons.append(labels)
    return variants, comparisons


def observe(ctx, plan):
    rows = [r["settled"] for r in decode_wave_context(ctx)["rows"]]
    misses = [t for t in plan.requests if rows[t][plan.request_valid] != 1 or rows[t][plan.request_ready] != 1]
    invalid = [t + plan.delay for t in plan.requests if rows[t + plan.delay][plan.response_valid] != 1]
    window = range(plan.requests[0] + min(plan.offsets), plan.requests[-1] + plan.delay + 1)
    extra_requests = [t for t in window if t not in plan.requests and rows[t][plan.request_valid] != 0]
    extra_responses = [t for t in window if t - plan.delay not in plan.requests and rows[t][plan.response_valid] != 0]
    if extra_requests or extra_responses:
        return dict(wave=ctx["wave_sha256"], missed_requests=misses, invalid_responses=invalid,
                    extra_requests=extra_requests, extra_responses=extra_responses, value=None)
    data = rows[plan.requests[-1] + plan.delay][plan.response_data]
    return dict(wave=ctx["wave_sha256"], missed_requests=misses, invalid_responses=invalid,
                value=None if misses or invalid else data)


def sweep_events(work, dest, plan, *, execute=False):
    from rca.run_records import archived_run
    from .delegated import seal
    from .full_review import load_native
    from .online import read
    from .picker import probe

    work, dest = work.resolve(strict=True), dest.resolve()
    if work == dest or work in dest.parents or dest in work.parents:
        raise ValueError("Separate event sweep workspace required")
    run, _ = load_native(work)
    if run_reference(run['record']) != plan.signature:
        raise ValueError("Changed source run")
    dut = run["record"]["dut"]
    ctx = signed_wave_context(work, "ut_project", dut, run, plan.node)
    variants, comparisons = event_vectors(ctx, plan)
    original = observe(ctx, plan)
    if original["value"] is None:
        raise ValueError("Original transaction unavailable")
    result = dict(scope="local_interference_only", plan=plan.model_dump(), original=original,
                  variants={}, comparisons=comparisons)
    seen = {plan.signature}
    for label, edits in variants.items():
        if not edits:
            result["variants"][label] = dict(original, signature=plan.signature, edits=[])
            continue
        folder = dest / fingerprint(edits)
        if folder.is_symlink():
            raise ValueError("Linked event control")
        control = probe(work, folder, plan.node, edits, execute=execute)
        if control["original"] != plan.signature or control["signature"] in seen:
            raise ValueError("Repeated or unbound control")
        seen.add(control["signature"])
        trial = archived_run(folder, "ut_project", read(folder / "record.json")["run"])
        node = "tests/test_rca_counterfactual.py::test_changed"
        trace = signed_wave_context(folder, "ut_project", dut, trial, node)
        if (trace["wave_sha256"] != control["waves"][1]
                or run_reference(trial['record']) != control["signature"]):
            raise ValueError("Control changed during sampling")
        result["variants"][label] = dict(observe(trace, plan), signature=control["signature"], edits=edits)
    for pair in comparisons:
        a, b = (result["variants"][pair[k]]["value"] for k in ("reference", "perturbation"))
        pair["effect"] = "incomparable" if None in (a, b) else "changed" if a != b else "unchanged"
    if execute:
        seal(dest / "sweep.json", result)
    elif read(dest / "sweep.json") != result:
        raise ValueError("Changed sweep summary")
    return result
