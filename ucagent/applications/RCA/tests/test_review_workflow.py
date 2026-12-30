"""Exercise the raw-source entry, handoff and evidence gates without a simulator or network."""

import json

import pytest

from rca import campaign
from rca.review import STAGES, VOTERS, AXES, anchors, validate, reconcile
from rca.review_audit import stability, check_reads
from rca.rounds import RoundPlan


def put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value) if not isinstance(value, str) else value)


def source(root):
    s = root / "source"
    put(s / "Core_RTL/Core.sv", "module Core;\nassign valid = req;\nendmodule")
    put(s / "ut_project/tests/test_core.py", "def test_core():\n    assert True")
    put(s / "ut_project/results/old/receipt.json", "old")
    put(s / "specification.md", "Implementation-derived note")
    put(s / ".ucagent/settings.json", "private")
    report = s / "reports.md"
    put(
        report,
        "### First\ntransaction at input\n```systemverilog\n### data\n```\n### Second\nanother transaction",
    )
    return s, report


def work(tmp_path, *, extra=False):
    s, report = source(tmp_path)
    root = tmp_path / "output"
    opts = {}
    if extra:
        spec = tmp_path / "contract.md"
        consumer = tmp_path / "Consumer.sv"
        put(spec, "Unaccepted requests must not be consumed.")
        put(consumer, "if (valid) consume();")
        opts.update(spec=spec, consumer=consumer)
    campaign.stage(s, root, "Core", [report], seed=37, **opts)
    prepared = root / "1/Core/prepared"
    claim = json.loads((prepared / "claim.json").read_text())
    return prepared, claim["members"]


def test_campaign_default_is_one_and_three_is_explicit(tmp_path):
    s, report = source(tmp_path)
    one = campaign.stage(s, tmp_path / "normal", "Core", [report], seed=37)
    assert one.keys == ("1/Core",)
    three = campaign.stage(s, tmp_path / "repeat", "Core", [report], rounds=3, seed=37)
    assert three.keys == ("1/Core", "2/Core", "3/Core")
    assert three == campaign.registered(tmp_path / "repeat")
    original = (tmp_path / "normal/1/Core/input.json").read_bytes()
    for key in three.keys:
        job = tmp_path / "repeat" / key
        assert (job / "input.json").read_bytes() == original
        assert not (job / "prepared/.ucagent").exists()
        assert not (job / "prepared/ut_project/results/old").exists()
    assert (s / "ut_project/results/old/receipt.json").read_text() == "old"
    put(tmp_path / "repeat/2/Core/prepared/Core_RTL/Core.sv", "changed")
    with pytest.raises(ValueError, match="Different"):
        campaign.registered(tmp_path / "repeat")


def test_boundaries_do_not_count_code_or_use_model_order():
    text = "### A\nclaim a\n```\n### example\n```\n### B\nclaim b"
    entries = dict(anchors("notes.md", text))
    assert [(v["first"], v["last"]) for v in entries.values()] == [(1, 5), (6, 7)]
    assert list(anchors("notes.md", text)) == list(entries.items())
    changed = dict(anchors("notes.md", text.replace("claim a", "new")))
    assert len(entries.keys() & changed.keys()) == 1


def test_refuse_relabelling_implementation_as_spec(tmp_path):
    s, report = source(tmp_path)
    with pytest.raises(ValueError, match="independent"):
        campaign.stage(s, tmp_path / "bad", "Core", [report], seed=37, spec=s / "Core_RTL/Core.sv")


def test_split_requires_real_nodes_and_correct_segment(tmp_path):
    root, ids = work(tmp_path)
    file = root / "rca_output/split.json"
    parts = {
        k: dict(claim="A", condition="B", nodes=[], refs=["D1L" + str(v["first"])]) for k, v in ids.items()
    }
    put(file, {"parts": parts})
    assert validate(root, "split")["members"] == 2
    item = next(iter(parts.values()))
    item["nodes"] = ["nonexistent"]
    put(file, {"parts": parts})
    with pytest.raises(ValueError, match="nodes"):
        validate(root, "split")
    item.update(nodes=[], refs=["D1L7"])
    put(file, {"parts": parts})
    with pytest.raises(ValueError, match="different allegation"):
        validate(root, "split")
    parts.pop(next(iter(ids)))
    put(file, {"parts": parts})
    with pytest.raises(ValueError):
        validate(root, "split")


def group(ids, qualified=False):
    refs = {
        "driver": "R1L2",
        "obligation": "S2L1" if qualified else "S1L1",
        "condition": "T1L1",
        "consumer": "U1L1" if qualified else "R1L2",
    }
    return dict(
        members=list(ids),
        counterexample="test",
        limits="unknown",
        axes={k: dict(match="same", basis="observed", refs={i: [refs[k]] for i in ids}) for k in AXES},
    )


@pytest.mark.parametrize(
    "bad", ["missing", "duplicate", "foreign", "empty", "badline", "other_source", "fake"]
)
def test_strict_group_scope(tmp_path, bad):
    root, ids = work(tmp_path)
    first, second = ids
    item = group(ids)
    if bad == "missing":
        item = group([first])
    if bad == "foreign":
        item = group([first, "foreign"])
    if bad == "duplicate":
        item["members"].append(first)
    if bad == "empty":
        item["axes"]["driver"]["refs"][second] = []
    if bad == "badline":
        item["axes"]["driver"]["refs"][second] = ["R1L404"]
    if bad == "other_source":
        item["axes"]["driver"]["refs"][second] = ["D1L1"]
    if bad == "fake":
        put(root / "Core_RTL/Core.sv", "fake\nmodule Other;")
    put(root / "rca_output/merge.json", dict(groups=[item]))
    with pytest.raises(ValueError):
        validate(root, "merge")


def test_mapping_and_dissent_do_not_confirm_a_fix(tmp_path):
    root, ids = work(tmp_path, extra=True)
    first, second = ids
    output = root / "rca_output"
    for role in STAGES:
        if role in ("counter", "merge"):
            value = dict(groups=[group(ids, True)])
        elif role == "split":
            value = dict(
                parts={
                    k: dict(claim="issue", condition="input", nodes=[], refs=[f"D1L{v['first']}"])
                    for k, v in ids.items()
                }
            )
        elif role == "investigate":
            value = dict(
                parts={
                    k: dict(observation="seen", alternative="other", limits="unit", refs=["T1L2"])
                    for k in ids
                }
            )
        else:
            value = dict(
                parts={k: dict(verdict="rtl", basis="rule", falsifier="case", refs=["R1L2"]) for k in ids}
            )
        put(output / (role + ".json"), value)
        assert validate(root, role)["members"] == 2
    raw = dict(runs={}, numeric_windows=[])
    result = reconcile(root, raw)
    assert result["votes"][first] == {"rtl": 3}
    assert result["groups"][0]["status"] == "unresolved"
    assert not result["confirmation_eligible"]
    put(output / "merge.json", dict(groups=[group(ids)]))
    missing = reconcile(root, raw)["groups"][0]["gaps"]
    assert {"missing_independent_spec", "missing_consumer"} <= set(missing)
    put(output / "counter.json", dict(groups=[group([first]), group([second])]))
    assert "different_members" in reconcile(root, raw)["groups"][0]["gaps"]


def test_vote_independence_and_no_refresh():
    def opened(path):
        return ("ReadTextFile", dict(path=path), "line")

    calls = [opened(p) for p in ("claim.json", "evidence/map.tsv", "rca_output/split.json")]
    check_reads("initial_a", calls)
    with pytest.raises(ValueError, match="opinion"):
        check_reads("initial_b", calls + [opened("rca_output/initial_a.json")])
    with pytest.raises(ValueError, match="Search"):
        check_reads("initial_c", calls + [("SearchText", {}, "rca_output/initial_b.json:1 xyz")])
    investigation = calls + [opened("rca_output/" + r + ".json") for r in VOTERS]
    check_reads("investigate", investigation)
    with pytest.raises(ValueError, match="refresh"):
        check_reads("investigate", investigation + [("RunToffee", dict(targets=["x"], refresh=True), "")])
    with pytest.raises(ValueError, match="CASE"):
        check_reads("investigate", investigation + [("ReviewUTCase", dict(action="publish"), "")])


def test_no_stability_claim_from_one_round():
    reports = {f"{i}/D": dict(votes={"a": {"test": 3}}) for i in (1, 2, 3)}
    assert stability(reports, RoundPlan(("D",))) == []
    values = stability(reports, RoundPlan(("D",), 3))
    assert len(values) == 3 and all(x["jaccard"] is None for x in values)
    reports["3/D"]["votes"]["new"] = {}
    with pytest.raises(ValueError, match="boundaries"):
        stability(reports, RoundPlan(("D",), 3))


def test_unprefixed_and_archived_layouts_are_unambiguous(tmp_path):
    from rca.claim_review.locations import rtl_top

    (tmp_path / "Core_RTL").mkdir()
    assert rtl_top(tmp_path, "Core") == "Core"
    (tmp_path / "bosc_Core_RTL").mkdir()
    with pytest.raises(ValueError, match="Ambiguous"):
        rtl_top(tmp_path, "Core")
    assert rtl_top(tmp_path, "bosc_Core") == "bosc_Core"


@pytest.mark.parametrize("drift", ["test", "baseline", "replay", "cycle", "witness", "controls", "none"])
def test_attach_requires_the_same_measured_experiment(drift):
    from rca.intervention.attach import same_experiment

    inputs = {"core.sv": "rtl", "test.py": "tests"}
    runs = dict(original="full", replay="targeted")
    baseline = dict(full=dict(receipt="full"), targeted=dict(receipt="targeted"))
    selection = dict(
        target="x", cycle=3, witness="w", controls=["y"], inputs="new", original="full", replay="targeted"
    )
    prior = dict(selection, inputs="legacy", original="old-version", replay="old-repeat")
    altered = dict(inputs)
    if drift == "test":
        altered["test.py"] = "changed"
    if drift == "baseline":
        runs["original"] = "other"
    if drift == "replay":
        runs["replay"] = None
    if drift in ("cycle", "witness", "controls"):
        prior[drift] = "other"
    if drift == "none":
        same_experiment(inputs, altered, runs, baseline, selection, prior)
    else:
        with pytest.raises(ValueError):
            same_experiment(inputs, altered, runs, baseline, selection, prior)
