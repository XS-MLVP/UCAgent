"""Check the sampling and non-publication boundaries of keyed-event sweeps."""
import pytest

from rca.claim_review.probes import EventPlan, event_vectors, observe
from rca.claim_review.picker import probe
from rca.validation import fingerprint


def fixture():
    plan = EventPlan(signature="signed", node="n", event_valid="ev", event_key="key",
                     request_valid="req", request_ready="ready", request_key="addr",
                     requests=[2, 3], response_valid="resp", response_data="data",
                     delay=1, key_shift=1, offsets=[-2, -1], masks=[2])
    delta = {k: [[0, v]] for k, v in dict(reset=0, ev=0, key=0, req=1, ready=1, addr=8, resp=1, data=0).items()}
    delta.update(req=[[0, 0], [2, 1], [4, 0]], resp=[[0, 0], [3, 1]])
    ctx = dict(schema=1, scope="D", clock="clock", start=0, times=list(range(5)), edges=5, io_delta=delta,
               widths={k: 4 if k in {"key", "addr"} else 1 for k in delta},
               directions={k: "Output" if k in {"ready", "resp", "data"} else "Input" for k in delta},
               wave_sha256="wave")
    return ctx, plan


def bind(ctx):
    return dict(ctx, context_sha256=fingerprint(ctx))


def test_distinct_keys_on_both_sides():
    ctx, plan = fixture()
    variants, pairs = event_vectors(bind(ctx), plan)
    assert len(variants) == 4 and len(pairs) == 2
    for p in pairs:
        original = variants[p["reference"]]
        changed = variants[p["perturbation"]]
        assert all(e in changed for e in original)
        assert {e["value"] for e in changed if e["pin"] == "key"} == {8, 12}
    assert observe(bind(ctx), plan)["value"] == 0


@pytest.mark.parametrize("pin,t", [("req", 2), ("ready", 3), ("resp", 3), ("resp", 4)])
def test_invalid_window_never_compares_payload(pin, t):
    ctx, plan = fixture()
    ctx["io_delta"][pin] = [v for v in ctx["io_delta"][pin] if v[0] < t] + [[t, 0]]
    assert observe(bind(ctx), plan)["value"] is None


@pytest.mark.parametrize("pin", ["req", "resp", "ev"])
def test_unplanned_traffic(pin):
    ctx, plan = fixture()
    if pin == "ev":
        ctx["io_delta"][pin].append([3, 1])
        with pytest.raises(ValueError, match="Unplanned event"):
            event_vectors(bind(ctx), plan)
    else:
        ctx["io_delta"][pin][0][1] = 1
        assert observe(bind(ctx), plan)["value"] is None


@pytest.mark.parametrize("change", [
    dict(offsets=[-3, -1]), dict(requests=[2, 4]), dict(requests=[2, 2]),
    dict(response_data="req"), dict(event_key="reset"), dict(request_ready="ready2"),
    dict(event_key="addr"), dict(key_shift=4), dict(masks=[0]),
])
def test_no_ambiguous_or_unbounded_plan(change):
    ctx, plan = fixture()
    with pytest.raises(ValueError):
        event_vectors(bind(ctx), plan.model_copy(update=change))


def test_abort_on_reset_key_drift_and_bad_provenance(tmp_path):
    ctx, plan = fixture()
    with pytest.raises(ValueError):
        event_vectors(ctx, plan)
    for pin, value in (("reset", 1), ("addr", 4)):
        ctx, plan = fixture()
        ctx["io_delta"][pin].append([3, value])
        with pytest.raises(ValueError):
            event_vectors(bind(ctx), plan)
    work, target = tmp_path / "work", tmp_path / "out"
    work.mkdir()
    with pytest.raises(ValueError, match="Missing archived"):
        probe(work, target, "n", [], execute=False)
    assert not target.exists()
