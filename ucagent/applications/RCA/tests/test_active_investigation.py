from copy import deepcopy
import pytest

from rca.claim_review import active
from rca.claim_review.picker import vectors
from rca.validation import fingerprint


def trace():
    body = dict(
        schema=1,
        scope="Demo",
        start=0,
        edges=2,
        clock="clock",
        times=[1, 3],
        widths={"valid": 1, "reset": 1, "out": 1},
        directions={"valid": "Input", "reset": "Input", "out": "Output"},
        io_delta={"valid": [[0, 0], [1, 0, 1]], "reset": [[0, 0, 1], [1, 1, 0]], "out": [[0, 0]]},
    )
    return dict(body, context_sha256=fingerprint(body))


def test_picker_uses_step_drive_not_previous_sample():
    base, changed = vectors(trace(), [dict(cycle=1, pin="valid", value=0)])
    assert base == [{"reset": 1, "valid": 0}, {"reset": 0, "valid": 1}]
    assert changed == [base[0], {"reset": 0, "valid": 0}]


@pytest.mark.parametrize(
    "edit",
    [
        dict(cycle=0, pin="valid", value=1),
        dict(cycle=1, pin="reset", value=1),
        dict(cycle=1, pin="out", value=1),
        dict(cycle=1, pin="valid", value=2),
        dict(cycle=1, pin="valid", value=1),
        dict(cycle=True, pin="valid", value=0),
        dict(cycle=2, pin="valid", value=0),
        dict(cycle=1, pin="valid", value=False),
    ],
)
def test_reject_non_input_reset_or_out_of_bounds(edit):
    with pytest.raises(ValueError):
        vectors(trace(), [edit])


def test_tool_budget_and_immutable_arguments():
    packet = dict(native=[dict(node="n", status="FAIL", clock_data=trace())])
    action = dict(
        tool="picker",
        hypothesis="valid gating",
        falsifier="no change",
        node="n",
        edits=[dict(cycle=1, pin="valid", value=0)],
    )
    assert active.choose(action, packet, {"picker"}) == action
    for bad in (
        dict(action, tool="shell"),
        dict(action, command="x"),
        dict(action, node="m"),
        dict(action, falsifier=""),
    ):
        with pytest.raises(ValueError):
            active.choose(bad, packet, {"picker"})
    with pytest.raises(ValueError):
        active.choose(action, packet, {"finish"})


def sample():
    packet = dict(
        focus=["claim"],
        sources={"R1": dict(text="R1L1 driver"), "S1": dict(text="S1L2 rule"), "T1": dict(text="T1L3 test")},
    )
    extra = dict(packet=packet, observations=[])
    item = dict(
        i=1,
        obligation="unspecified",
        test="invalid",
        driver="d",
        consumer="c",
        condition="fire",
        basis="proof",
        counterexample="hold",
        citations=[dict(ref="T1L3", quote="test")],
    )
    return packet, extra, dict(binding=fingerprint(extra), parts=[item])


def test_test_issue_does_not_settle_hardware():
    packet, extra, value = sample()
    a = active.decision(value, packet, extra)
    assert active.reconcile(a, a)[0]["status"] == "unresolved"
    other = deepcopy(value)
    other["parts"][0].update(obligation="violated")
    with pytest.raises(ValueError):
        active.decision(other, packet, extra)
    other["parts"][0]["citations"] += [dict(ref="S1L2", quote="rule"), dict(ref="R1L1", quote="driver")]
    b = active.decision(other, packet, extra)
    assert active.reconcile(a, b)[0]["status"] == "conflict"
    assert active.reconcile(b, b)[0]["status"] == "needs_signed_audit"


def test_locators_use_only_exact_frozen_lines(tmp_path):
    packet, extra, value = sample()
    packet["sources"]["T1"]["text"] = "T1L3       test  \nT1L5  "
    value["binding"] = fingerprint(extra)
    prompt, parse = active.review_request(tmp_path, "task", packet, extra)
    assert prompt.startswith(active.LOCATOR_GUARD)
    part = value["parts"][0]
    part["citations"] = ["T1L3"]
    parsed = parse(value)
    assert parsed["parts"][0]["citations"] == [{"ref": "T1L3", "quote": "      test  "}]
    assert part["citations"] == ["T1L3"]
    for refs in (["T1L3", "T1L3"], ["T1L4"], ["T1L5"], ["R1L1"], [{"ref": "T1L3", "quote": "fake"}]):
        part["citations"] = refs
        with pytest.raises(ValueError):
            parse(value)
    (tmp_path / "sealed.json").write_text('{"prompt":"changed"}')
    with pytest.raises(ValueError, match="Unknown reassessment"):
        active.review_request(tmp_path, "task", packet, extra)


@pytest.mark.parametrize("bad", ["binding", "quote", "duplicate", "test", "part"])
def test_refuse_unbound_reassessment(bad):
    packet, extra, value = sample()
    part = value["parts"][0]
    if bad == "binding":
        value.update(binding="other")
    if bad == "quote":
        part["citations"][0]["quote"] = "new"
    if bad == "duplicate":
        part["citations"] *= 2
    if bad == "test":
        part.update(citations=[])
    if bad == "part":
        part.update(i=2)
    with pytest.raises(ValueError):
        active.decision(value, packet, extra)


def test_no_union_without_four_axes_and_two_reviews():
    material = {k: dict(lines={"R1L1": "wire"}) for k in ("D01-1", "S01-1")}
    axes = {k: dict(match="same", basis="wire", refs=dict.fromkeys(material, "R1L1")) for k in active.AXES}
    a = active.check_alignment(dict(binding=fingerprint(material), axes=axes), material)
    b = deepcopy(a)
    assert active.resolution(a, b) == "same_scope_needs_engineering_review"
    b["axes"]["condition"]["match"] = "different"
    assert active.resolution(a, b) == "unresolved"
    assert active.resolution(b, b) == "separate_scopes"
    del b["axes"]["consumer"]["refs"]["S01-1"]
    with pytest.raises(ValueError):
        active.check_alignment(b, material)


def test_alignment_requires_every_locator_in_its_own_member():
    material = {"D01-1": dict(lines={"R1L1": "a", "R2L3": "b"}), "S01-1": dict(lines={"R1L1": "a"})}
    axes = {k: dict(match="same", basis="wire", refs={"D01-1": ["R1L1", "R2L3"], "S01-1": "R1L1"})
            for k in active.AXES}
    answer = dict(binding=fingerprint(material), axes=axes)
    assert active.check_alignment(answer, material) == answer
    for bad in ([], ["R1L1", "R2L3"], ["R1L1", "R1L1"], [None], "R1L2"):
        axes["driver"]["refs"]["S01-1"] = bad
        with pytest.raises(ValueError):
            active.check_alignment(answer, material)


def test_replay_rejects_summary_rewrite(tmp_path, monkeypatch):
    from rca.claim_review import reproduction

    monkeypatch.setattr(reproduction, "reconstruct", lambda *_: {"rows": {"n": {"same": True}}})
    (tmp_path / "rerun.json").write_text('{"rows":{}}')
    with pytest.raises(ValueError, match="Changed reproduction"):
        reproduction.verify_reproduction(tmp_path, {"record": {}})


def test_picker_investigation_uses_an_independent_workspace(tmp_path):
    work = tmp_path / "round" / "Example"
    path = active.experiment_path(work, "a" * 64)
    assert not path.is_relative_to(work)
    assert path.name == "a" * 64 and path.parent.name == work.name
    with pytest.raises(ValueError):
        active.experiment_path(work, "../source")
