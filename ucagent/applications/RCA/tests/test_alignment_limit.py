from functools import partial
from hashlib import sha256
import json

import pytest

from rca.claim_review import active, online
from rca.claim_review.delegated import seal
from rca.claim_review.supplements import quarantine_groups, validate_grouping
from rca.validation import fingerprint


def attempt(path, prompt):
    seal(path / "receipt.json", dict(sessions=[path.name], completed=True, output="h", prompt=prompt))


def answer(material, ref):
    return dict(binding=fingerprint(material), axes={
        k: dict(match="same", basis="evidence", refs={"member": ref}) for k in active.AXES
    })


def test_exhausted_citations_never_vote_or_resample(tmp_path, monkeypatch):
    folder = tmp_path / "alignment/group_2/challenger"
    material = {"member": {"lines": {"R1L1": "valid"}}}
    bad, good = (answer(material, ref) for ref in ("R1L2", "R1L1"))
    validate = partial(active.check_alignment, material=material)
    monkeypatch.setattr(online, "verify_run", lambda *args: bad)
    online.invoke(folder, "prompt", attempt, validate)
    doc = online.read(folder / "sealed.json")
    assert doc["attempt"] == 5 and not (folder / "6").exists()
    assert doc["value"] == dict(binding=fingerprint(material), gap="invalid_member_citations")
    assert active.resolution(good, doc["value"]) == "unresolved"
    online.invoke(folder, "prompt", None, validate, readonly=True)
    monkeypatch.setattr(online, "verify_run", lambda *args: good)
    with pytest.raises(ValueError):
        online.invoke(folder, "prompt", None, validate, readonly=True)


@pytest.mark.parametrize("other", ["wrong_binding", "other_stage"])
def test_no_fallback_for_different_request_or_stage(tmp_path, monkeypatch, other):
    material = {"member": {"lines": {}}}
    raw = answer(material, "R1L2")
    if other == "wrong_binding":
        raw["binding"] = "other"
    stage = "alignment" if other == "wrong_binding" else "investigation"
    folder = tmp_path / stage / "group_1/reviewer"
    monkeypatch.setattr(online, "verify_run", lambda *args: raw)
    with pytest.raises(RuntimeError, match="Missing qualified"):
        online.invoke(folder, "prompt", attempt, partial(active.check_alignment, material=material))
    assert not (folder / "sealed.json").exists()


@pytest.mark.parametrize("stage", ["investigation/p/0", "investigation/p/reviewer", "alignment/g/0"])
def test_invalid_picker_budget_is_not_a_probe(tmp_path, monkeypatch, stage):
    folder = tmp_path / stage
    raw = dict(tool="picker", node="case", edits=[], hypothesis="h", falsifier="f")
    monkeypatch.setattr(online, "verify_run", lambda *args: raw)

    def invalid(value):
        raise active.InvalidIntervention("no change")

    if stage != "investigation/p/0":
        with pytest.raises(RuntimeError, match="Missing qualified"):
            online.invoke(folder, "p", attempt, invalid)
        return
    online.invoke(folder, "p", attempt, invalid)
    doc = online.read(folder / "sealed.json")
    assert doc["attempt"] == 5 and not (folder / "6").exists()
    assert doc["value"] == dict(tool="rejected", gap="invalid_picker_intervention", node="case")
    online.invoke(folder, "p", None, invalid, readonly=True)
    with pytest.raises(ValueError, match="Altered selection"):
        online.invoke(folder, "p", None, lambda v: v, readonly=True)


def test_invalid_review_is_never_a_vote(tmp_path, monkeypatch):
    folder = tmp_path / "investigation/p/challenger"
    packet = dict(focus=["a"], sources={})
    extra = dict(packet=packet)
    raw = dict(binding=fingerprint(extra), parts=[dict(i=1, citations=["S1L1"], obligation="violated")])
    monkeypatch.setattr(online, "verify_run", lambda *args: raw)
    validate = partial(active.located_decision, packet=packet, extra=extra)
    online.invoke(folder, "p", attempt, validate)
    doc = online.read(folder / "sealed.json")
    assert doc["attempt"] == 5 and not (folder / "6").exists()
    assert doc["value"]["parts"] == [dict(i=1, gap="invalid_review_citations")]
    other = dict(binding=raw["binding"], parts=[dict(i=1, obligation="violated", test="valid")])
    for a, b in [(doc["value"], other), (other, doc["value"]), (doc["value"], doc["value"])]:
        assert active.reconcile(a, b) == [dict(i=1, contracts=[], tests=[], status="unresolved",
                                             gap="invalid_review_citations")]
    online.invoke(folder, "p", None, validate, readonly=True)
    raw["binding"] = "wrong"
    with pytest.raises(RuntimeError, match="Missing qualified"):
        online.invoke(folder, "p", None, validate, readonly=True)


def test_local_input_limit_is_not_a_transport_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(active, "MAX_INPUT_CHARS", 4)
    prompt = "一二三四五"
    folder = tmp_path / "group_1/reviewer"
    assert active.local_limit_receipt(folder, prompt) is None
    run = folder / "1"
    seal(run / "events.json", [dict(thread_id="sid", type="thread.started")])
    error = "Error: turn/start: turn/start failed: Input exceeds the maximum length. data: " + json.dumps(
        dict(input_error_code="input_too_large", max_chars=4, actual_chars=5))
    seal(run / "receipt.json", dict(sessions=["sid"], prompt=sha256(prompt.encode()).hexdigest(),
                                    backend="codex", process="bwrap --unshare-all", exit_code=1,
                                    calls=0, finals=0, usage=[], stderr=error))
    assert active.local_limit_receipt(folder, prompt)["session"] == "sid"
    with pytest.raises(ValueError, match="Unverified"):
        active.local_limit_receipt(folder, "一二三四六")
    seal(run / "request.json", {})
    with pytest.raises(ValueError, match="Unexpected"):
        active.local_limit_receipt(folder, prompt)


def test_only_isolate_groups_with_foreign_members_at_limit(tmp_path, monkeypatch):
    items = [dict(item="D01", parts=[dict(i=i, result="rtl", conflict=False) for i in (1, 2, 3)])]
    groups = [dict(driver="d", obligation="o", basis="b", members=members)
              for members in [["D01-1", "D01-4", "D01-2"], ["D01-3"]]]
    folder = tmp_path / "group"
    monkeypatch.setattr(online, "verify_run", lambda *args: groups)
    validate = partial(validate_grouping, items)
    online.invoke(folder, "p", attempt, validate)
    doc = online.read(folder / "sealed.json")
    assert doc["attempt"] == 5 and doc["value"] == groups and doc["gap"] == "foreign_group_member"
    online.invoke(folder, "p", None, validate, readonly=True)
    clean, a, b = quarantine_groups(items, groups)
    assert clean["members"] == {"D01-3": "rtl"}
    assert a["status"] == b["status"] == "unassigned"
    assert a["driver"] == b["obligation"] == "unknown"
    for broken in (groups[:1], groups + groups[1:]):
        with pytest.raises(ValueError):
            quarantine_groups(items, broken)
