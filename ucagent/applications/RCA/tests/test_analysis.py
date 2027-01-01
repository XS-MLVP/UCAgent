"""Exercise native phase gates on synthetic outputs. No model or RTL simulator is invoked here."""

import json
from shutil import copyfile

import pytest
from ucagent import Config

from rca.analysis import AnalysisChecker, assess_analysis, configure_analysis
from rca.panel import FOLLOW_UP, prepare_analysis
from rca.proposal import read_json
from rca.review import ROLES
from test_review import write
from test_trial import TOP, TARGET, CONTROL, context, sample_run, source as source


def start(source, root, probe=False, count=1):
    (source / "evidence").mkdir()
    copyfile(source / TOP, source / "evidence/Ready.sv")
    copyfile(source / "specification.md", source / "evidence/contract.md")
    (source / "evidence/client.sv").write_text("assign consumed = response;")
    (source / "reports").mkdir()
    reports = {"D1": "reports/first.md", "S1": "reports/second.md"}
    for key, name in reports.items():
        (source / name).write_text(f"# {key}\nA stalled request triggers a response.\n")
    write(
        source / "analysis.json",
        dict(
            dut="Ready",
            reports=reports,
            probe=probe,
            nodes={"D1": TARGET, "S1": TARGET},
            sources={
                "evidence/Ready.sv": "rtl",
                "evidence/contract.md": "requirement",
                "evidence/client.sv": "consumer",
            },
        ),
    )
    prepare_analysis(context(source, root))
    cfg = Config(
        dict(
            runtime_options=dict(agent_mode="multi", rca_rounds=count),
            multi=dict(super=dict(delegation={}), sub=dict(profiles={})),
        )
    )
    configure_analysis(cfg, dict(WORKSPACE=str(root), OUT="ut_project", DUT="Ready"))
    return cfg.as_dict()


def check(root, n, total, phase, *, ok=True, complete=True):
    gate = AnalysisChecker("Ready", phase=phase, number=n, count=total)
    gate.set_workspace(str(root))
    valid, result = gate.do_check(is_complete=complete)
    assert valid == ok, result
    return result


def deliver_split(root, n):
    role = f"r{n}_split"
    packet = read_json(root, "intake.json")["packet"]
    values = [dict(report=key, start=1, end=2, claim=f"Claim about stall in {key}") for key in ("D1", "S1")]
    write(root / f"rca_output/{role}.json", dict(packet=packet, role=role, claims=values))


def citation(base, kind, index):
    catalog = read_json(base, "catalog.json")
    name = next(k for k, v in catalog["reports"]["D1-1"]["sources"].items() if v == kind)
    return dict(path=name, line=index, quote=(base / name).read_text().splitlines()[index - 1].strip())


def findings(base, active):
    result = {}
    for axis, kind, number, state in (
        ("driver", "rtl", 4, "explains"),
        ("obligation", "requirement", 1, "forbids"),
        ("consumer", "consumer", 1, "reachable"),
    ):
        result[axis] = dict(basis="independent line", refs=[citation(base, kind, number)], state=state)
    refs = (
        []
        if not active
        else [dict(path="measurements.txt", line=1, quote=(base / "measurements.txt").read_text().strip())]
    )
    result["trigger"] = dict(basis="check request", refs=refs, state="shown" if active else "unknown")
    return result


def deliver_panel(root, n, active):
    base = root / f"rounds/{n}/base"
    packet = read_json(base, "packet.json")["packet"]
    opts = dict(supplement=read_json(base, "supplement.json")["digest"]) if active else {}
    entries = {
        k: dict(counterexample="A competing source", findings=findings(base, active))
        for k in ("D1-1", "S1-1")
    }
    for name in FOLLOW_UP if active else ROLES:
        role = f"r{n}_{name}"
        write(root / f"rca_output/{role}.json", dict(role=role, packet=packet, claims=entries, **opts))


def deliver_group(base):
    members = ["D1-1", "S1-1"]
    axes = {
        k: dict(basis="same input", state="same", refs={m: v["refs"] for m in members})
        for k, v in findings(base, True).items()
    }
    group = dict(members=members, findings=axes, counterexample="Different physical node")
    for name in ("skeptic", "analyst"):
        write(
            base / f"rca_output/{name}.json",
            dict(
                role=name,
                packet=read_json(base, "packet.json")["packet"],
                supplement=read_json(base, "supplement.json")["digest"],
                groups=[group],
            ),
        )


@pytest.fixture
def observations(monkeypatch):
    def observe(root, dut, **kwargs):
        result = sample_run() if root.name == "base" else sample_run("0", "0" if root.name == "A" else "1")
        wave = result["waves"][TARGET]
        wave["time"] = 3
        result["targeted"] = dict(run="results/t1", cases=result["full"]["cases"])
        result["observations"] = [dict(path="synthetic", sha256="c" * 64)]
        return result

    monkeypatch.setattr("rca.inquiry.attempted_regression", lambda *args: True)
    for module in ("analysis", "handoff", "inquiry", "probes"):
        monkeypatch.setattr(f"rca.{module}.assess_trial", observe)


def review_round(root, n, total):
    base = root / f"rounds/{n}/base"

    def accept(phase):
        check(root, n, total, phase, complete=False)
        check(root, n, total, phase)

    deliver_split(root, n)
    accept("split")
    deliver_panel(root, n, False)
    accept("review")
    accept("collect")
    deliver_panel(root, n, True)
    accept("reassess")
    deliver_group(base)
    accept("group")


@pytest.mark.parametrize("count", [1, 3])
def test_entire_panels_and_rechecks_repeat_without_cross_round_evidence(
    source, tmp_path, count, observations
):
    root = tmp_path / "analysis"
    cfg = start(source, root, count=count)
    assert len(cfg["stage"]) == count * 5
    delegation = cfg["multi"]["super"]["delegation"]
    assert len(delegation["scoped_stages"]) == count
    for n in range(1, count + 1):
        views = delegation["isolated_stages"]
        assert all(x.startswith(f"rounds/{n}/base/") for x in views[f"r{n}_review"]["inputs"])
        assert not any("rca_output" in x for x in views[f"r{n}_reassess"]["inputs"])
        review_round(root, n, count)
    verified = assess_analysis(root, "Ready")
    assert verified == read_json(root, "rca_output/summary.json")
    assert len(verified["comparisons"]) == (3 if count == 3 else 0)
    for row in verified["rounds"]:
        assert row["panel"]["claims"]["D1-1"]["disposition"] == "unresolved"
        assert row["reassessment"]["claims"]["D1-1"]["disposition"] == "candidate_for_engineering_review"
        assert row["group"]["candidate_groups"] == [["D1-1", "S1-1"]]
    if count == 3:
        assert len(set(r["panel"]["packet"] for r in verified["rounds"])) == 3
        copyfile(
            root / "rounds/1/base/rca_output/analyst.json", root / "rounds/2/base/rca_output/analyst.json"
        )
        with pytest.raises(ValueError):
            assess_analysis(root, "Ready")
    else:
        (root / "rounds/1/base/measurements.txt").write_text("wrong node")
        with pytest.raises(ValueError):
            assess_analysis(root, "Ready")


def test_input_replacement_or_incomplete_split_stops_at_first_gate(source, tmp_path):
    root = tmp_path / "analysis"
    start(source, root)
    deliver_split(root, 1)
    path = root / "rca_output/r1_split.json"
    split = json.loads(path.read_bytes())
    split["claims"][0]["start"] = 2
    write(path, split)
    check(root, 1, 1, "split", ok=False)
    assert not (root / "rounds").exists()
    deliver_split(root, 1)
    check(root, 1, 1, "split")
    check(root, 1, 1, "split")
    (root / "reports/first.md").write_text("modified")
    check(root, 1, 1, "split", ok=False)


def test_native_proposal_both_trials_and_blind_challenge_close_under_one_task(source, tmp_path, observations):
    root = tmp_path / "analysis"
    cfg = start(source, root, probe=True)
    assert [s["name"] for s in cfg["stage"]] == [
        f"r1_{name}"
        for name in (
            "split",
            "review",
            "collect",
            "reassess",
            "group",
            "predict",
            "edit",
            "trial_a",
            "trial_b",
            "challenge",
        )
    ]
    review_round(root, 1, 1)

    def accept(phase):
        check(root, 1, 1, phase, complete=False)
        check(root, 1, 1, phase)

    plan = root / "rounds/1/proposal"
    a = dict(
        id="A",
        driver="pending",
        line=4,
        rhs="valid & ready",
        hypothesis="handshake",
        output=0,
        internal=0,
        falsifier="Extra response remains",
        recover=[],
    )
    b = dict(
        a, id="B", driver="response", rhs="pending & ready", hypothesis="visible gate", line=5, internal=1
    )
    write(
        plan / "rca_output/plan.json",
        dict(role="plan", packet=read_json(plan, "packet.json")["packet"], candidates=[a, b]),
    )
    accept("predict")
    (plan / "rca_output/edit_a.sv").write_text("pending <= valid & ready;")
    (plan / "rca_output/edit_b.sv").write_text("assign response = pending & ready;")
    accept("edit")
    accept("trial_a")
    accept("trial_b")
    challenge = root / "rounds/1/challenge"
    packet = read_json(challenge, "packet.json")["packet"]
    result = dict(
        alternative="Unknown downstream",
        next_check="Look for another failure",
        reason="Compare",
        requirement=[],
        decision="unknown",
        output="0",
        internal="0",
    )
    for role in ("counter", "mechanism"):
        write(
            challenge / f"rca_output/{role}.json",
            dict(role=role, packet=packet, findings={"A": result, "B": dict(result, internal="1")}),
        )
    accept("challenge")
    saved = read_json(root, "rca_output/summary.json")
    assert saved == assess_analysis(root, "Ready")
    final = saved["rounds"][0]["intervention"]
    assert final["feedback"]["by_node"][TARGET] == ["D1-1", "S1-1"]
    assert final["variants"]["B"]["disposition"] == "symptom_masked"
    assert not final["engineering_approval"]
    (root / "rounds/1/variants/A" / TOP).write_text("different")
    with pytest.raises(ValueError):
        assess_analysis(root, "Ready")


def test_no_failure_emits_a_real_non_reproduction_and_does_not_edit(source, tmp_path, monkeypatch):
    def passed(root, dut, **kwargs):
        row = sample_run("0", "0")
        row["waves"][TARGET]["time"] = 3
        row.update(targeted=dict(run="results/selected", cases=row["full"]["cases"]), observations=[])
        return row

    monkeypatch.setattr("rca.inquiry.attempted_regression", lambda *args: True)
    for module in ("analysis", "inquiry"):
        monkeypatch.setattr(f"rca.{module}.assess_trial", passed)
    root = tmp_path / "clean"
    start(source, root, probe=True)
    review_round(root, 1, 1)
    assert not (root / "rounds/1/proposal").exists()
    assert assess_analysis(root, "Ready")["rounds"][0]["intervention"]["status"] == "not_reproduced"
    check(root, 1, 1, "predict", ok=False)
    assert not read_json(root, "rca_output/summary.json")["engineering_approval"]


def test_staged_observations_cannot_cross_member_links():
    from rca.group import check_observed_refs, measurement_view
    from rca.review import Citation

    measured = dict(
        facts=dict(
            measurement=dict(
                run="results/window",
                target=TARGET,
                at_time=20,
                sample={"response": "1"},
                cases={TARGET: dict(status="FAIL"), CONTROL: dict(status="PASS")},
            )
        )
    )
    raw, linked = measurement_view({"x": TARGET, "duplicate": TARGET, "y": CONTROL}, measured)
    assert len(raw.splitlines()) == 2 and linked["x"] == linked["duplicate"] != linked["y"]
    shared = Citation(path="measurements.txt", line=linked["x"], quote="raw")
    check_observed_refs([shared], "duplicate", linked)
    with pytest.raises(ValueError):
        check_observed_refs([shared], "y", linked)


@pytest.mark.parametrize("mode, count", [("single", 1), ("multi", 2), ("multi", True)])
def test_analysis_needs_native_multi_and_an_explicit_round_selection(source, tmp_path, mode, count):
    root = tmp_path / "analysis"
    start(source, root)
    cfg = Config({"runtime_options": dict(agent_mode=mode, rca_rounds=count)})
    with pytest.raises(ValueError, match="--multi|rca_rounds"):
        configure_analysis(cfg, dict(WORKSPACE=str(root), OUT="ut_project", DUT="Ready"))


def test_one_master_plan_repeats_probe_roles_and_subdirectories_for_each_registered_round(source, tmp_path):
    cfg = start(source, tmp_path / "registered", probe=True, count=3)
    assert len(cfg["stage"]) == 30
    scopes = cfg["multi"]["super"]["delegation"]["scoped_stages"]
    assert len(scopes) == len({x["directory"] for x in scopes.values()}) == 9
    for number in (1, 2, 3):
        for phase, path in (("collect", "base"), ("trial_a", "variants/A"), ("trial_b", "variants/B")):
            key = f"r{number}_{phase}"
            assert scopes[key] == dict(directory=f"rounds/{number}/{path}", profile=key)
            tools = set(cfg["multi"]["sub"]["profiles"][key]["allowed_tools"])
            assert {"RunToffee", "WaveInfo", "BuildToffeeDUT"} <= tools
            assert not tools & {"EditTextFile", "RunBashCommand"}


def test_group_callback_skips_only_this_round_on_non_reproduction():
    from types import SimpleNamespace

    calls = []
    callbacks = []
    gate = AnalysisChecker("Ready", phase="group", number=2, count=3)
    target = SimpleNamespace(append_on_complete_callback=callbacks.append)
    stages = [
        SimpleNamespace(name=f"r{i}_{key}", set_skip=lambda flag, n=i, k=key: calls.append((n, k, flag)))
        for i in range(1, 4)
        for key in ["group", "predict", "edit", "trial_a", "trial_b", "challenge"]
    ]
    gate.set_stage(target)
    gate.set_stage_manager(SimpleNamespace(stages=stages))
    gate.on_init()
    gate.on_init()
    assert len(callbacks) == 1
    callbacks[0](target)
    assert not calls
    gate._stop_probes = True
    callbacks[0](target)
    assert calls == [(2, p, True) for p in ("predict", "edit", "trial_a", "trial_b", "challenge")]


def test_probe_stability_tracks_effects_without_treating_report_aliases_or_labels_as_trials():
    from rca.analysis import probe_effects

    support = dict(changes={TARGET: "recovered"}, disposition="mechanism_supported")
    mask = dict(support, disposition="symptom_masked")
    closure = dict(variants=dict(A=support, B=mask), feedback=dict(by_node={TARGET: ["D1", "S1"]}))
    observed = probe_effects(closure)
    assert len(observed) == 2
    assert (TARGET, "recovered", "symptom_masked") in observed
    assert observed == probe_effects(dict(closure, variants=dict(B=support, A=mask)))
    assert not observed & probe_effects(dict(status="not_reproduced"))
