"""Negative controls for RTL probe evidence. No simulator or model is invoked here."""

from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from rca.intervention.__main__ import base_job, check_material
from rca.intervention.compare import adjudicate, failure_matrix, group_impact
from rca.intervention.contract import registered_assignment, write
from rca.intervention.reuse import assets
from rca.intervention.survey import compare_waves


def test_registered_driver_and_dependency():
    rtl = ["module M(input a, b, output q); // secret_name\n", "  assign q = a;\n", "endmodule\n"]
    good = dict(line=2, driver="q", condition="a & b")
    assert registered_assignment(rtl, good) == "  assign q = a & b;\n"
    for change in [
        dict(driver="b"),
        dict(line=0),
        dict(line=8),
        dict(condition="a | secret_name"),
        dict(condition="a & q"),
        dict(condition="a & (b ^ b)"),
        dict(condition="a ^ a ^ b"),
    ]:
        with pytest.raises(ValueError):
            registered_assignment(rtl, dict(good, **change))


def test_replay_assets_only_inside_package(tmp_path):
    package = tmp_path / "package"
    package.mkdir()
    data = package / "lib.so.2"
    data.write_bytes(b"fixture")
    (package / "lib.so").symlink_to(data.name)
    assert assets(package)["lib.so"] == assets(package)["lib.so.2"]
    (tmp_path / "external").write_bytes(b"other")
    (package / "bad.so").symlink_to("../external")
    with pytest.raises(ValueError, match="External"):
        assets(package)


def test_no_ambiguous_inheritance(tmp_path):
    (tmp_path / "before").mkdir()
    write(tmp_path / "inherit.json", dict(job=str(tmp_path / "before")))
    with pytest.raises(ValueError, match="Ambiguous"):
        base_job(tmp_path, "before")


def test_reject_changed_material_even_with_local_manifest(tmp_path):
    write(tmp_path / "original/inputs.json", {"test.py": "original"})
    write(tmp_path / "job/input.json", {"test.py": "other", "claim.json": "claim"})
    with pytest.raises(ValueError, match="Changed supporting"):
        check_material(tmp_path / "job", tmp_path / "original", ["claim.json"])


def test_edge_phases_distinguish_capture_and_output():
    claim = dict(target="f", signal="p_resp_valid", witness="reg", cycle=1)

    def make(values):
        rows = []
        for i, (ready, after, q, r) in enumerate(values):
            pins = dict(reset=0, p_req_valid=1, p_req_ready=ready, p_resp_valid=1, reg=1)
            rows.append(
                dict(
                    cycle=i,
                    time=2 * i + 1,
                    before=pins,
                    settled=dict(pins, p_req_ready=after, p_resp_valid=q, reg=r),
                )
            )
        return {"f": dict(inputs="i", outputs=str(values), cycles=len(rows)), "static": dict(cycles=0)}, rows

    before = make([(1, 0, 1, 1), (0, 1, 1, 1)])
    A = make([(1, 0, 1, 1), (0, 1, 0, 0)])
    B = make([(1, 0, 0, 1), (0, 1, 1, 1)])
    check = compare_waves(claim, before, A)
    assert check["handshake"]["accepted_responses"] == 1 and check["handshake"]["lost_responses"] == []
    assert check["handshake"]["blocked"][0]["after"] == 0
    assert check["static"] == ["static"] and check["sampled"] == 1
    check = compare_waves(claim, before, B)
    assert check["handshake"]["lost_responses"] == [0] and check["handshake"]["blocked"][0]["after"] == 1
    B[0]["f"]["inputs"] = "different"
    check = compare_waves(claim, before, B)
    assert check["input_changes"] == ["f"] and check["handshake"] is None
    del B[0]["static"]
    with pytest.raises(ValueError, match="inventory"):
        compare_waves(claim, before, B)


def test_atomic_matrix_keeps_unrelated_siblings_separate():
    ballot = dict(valid=3, votes={"rtl": 3})
    archive = dict(
        panel=dict(items=[dict(item="D", parts=[ballot, ballot]), dict(item="S", parts=[ballot])]),
        alignment={"group_1": dict(status="unresolved")},
        investigation={},
        roots=[
            dict(members={"D-1": "rtl"}, status="review_scope"),
            dict(members={"D-2": "rtl", "S-1": "rtl"}, status="review_scope"),
        ],
        runs=dict(rows={"f": dict(full=dict(first="f1"))}),
    )
    links = dict(members={"D-1": dict(nodes=["pass"]), "D-2": dict(nodes=["f"]), "S-1": dict(nodes=["f"])})
    rows = [dict(id="A", matrix=dict(f="recovered"), reviewed_outcome="mechanism_supported")]
    original = deepcopy(archive)
    matrix = failure_matrix(archive, links, rows)
    assert list(matrix) == ["f"] and matrix["f"]["members"] == ["D-2", "S-1"]
    sibling, shared = group_impact(archive, links, rows, target="f")
    assert not sibling["mechanism_review"] and sibling["causal_evidence"] == "not_executed"
    assert shared["alignment"] == "unresolved" and shared["root_status"] == "review_scope"
    assert shared["repair_status"] == "not_validated" and not shared["confirmation_eligible"]
    assert shared["unanimous_rtl"] == ["D-2", "S-1"] and shared["grouping_review"] == "single_failure"
    assert shared["causal_evidence"] == "local_support_only" and archive == original
    with pytest.raises(ValueError):
        failure_matrix(archive, links, [dict(rows[0], matrix={})])
    del links["members"]["D-2"]
    with pytest.raises(ValueError):
        group_impact(archive, links, rows)


def test_challenge_cannot_authorize_or_promote():
    results = [dict(id=n, patch_sha256=n, outcome="inconclusive") for n in "AB"]
    review = dict(
        reviews=[
            dict(
                id=n,
                patch_sha256=n,
                verdict="consistent",
                evidence="trace",
                counterexample="other",
                limitations="unknown",
            )
            for n in "AB"
        ]
    )
    assert all(r["reviewed_outcome"] == "inconclusive" for r in adjudicate(results, review, ["p"], "q"))
    with pytest.raises(ValueError):
        adjudicate(results, review, ["p", "p"], "q")
    review["reviews"][0]["confirmation_eligible"] = True
    with pytest.raises(ValueError):
        adjudicate(results, review, ["p"], "q")


@pytest.mark.parametrize(
    "name,writes,allowed",
    [
        ("predict", ["{OUT}/plan.json"], {"EditTextFile"}),
        ("edit", ["{OUT}/{DUT}.sv"], {"ReplaceStringInFile"}),
        ("trial", ["{OUT}/results", "{OUT}/dut"], {"BuildToffeeDUT", "RunToffee"}),
        ("replay", ["{OUT}/results"], {"RunToffee"}),
        ("challenge", ["{OUT}/review.json"], {"EditTextFile"}),
    ],
)
def test_new_workflow_permissions(name, writes, allowed):
    folder = Path(__file__).parents[1] / "src/rca/workflows"
    cfg = yaml.safe_load((folder / (name + ".yaml")).read_text())
    tools = set(cfg["tools"]["selected_tools"])
    assert not tools & {"RunBashCommand", "WorkCommit", "UTBatchWrite", "DeleteTextLines"}
    assert tools & {"EditTextFile", "ReplaceStringInFile", "RunToffee", "BuildToffeeDUT"} == allowed
    assert cfg["write_dirs"] == writes and "{DUT}_RTL" in cfg["un_write_dirs"]
    if name in ("trial", "replay"):
        assert cfg["runtime_options"]["ut_workers"] == 1 and "{OUT}/tests" in cfg["un_write_dirs"]


def test_unchanged_control_outputs_required():
    from rca.intervention.compare import observation
    from rca.validation import failure_outcome

    first = [["AssertionError: bad"], ["t.py", "1"], []]
    failed = dict(failure_outcome(first, "t.py:1: AssertionError"), role="native")
    passed = dict(status="passed", detail="", role="native")
    claim = dict(
        target="f",
        controls=["c"],
        failures={"f": first},
        probe_only=True,
        signal="out",
        witness="reg",
        before=1,
        witness_before=1,
    )
    choice = dict(id="A", expected=0, witness_expected=0, other_failures="unchanged")

    def make(case, v):
        stage = dict(
            cases=dict(f=case, c=passed),
            waves=dict(
                f=dict(inputs="s", outputs=v, sample=dict(out=v, reg=v)), c=dict(inputs="c", outputs=1)
            ),
        )
        return dict(targeted=stage, full=stage, environment="same")

    old, new = make(failed, 1), make(passed, 0)
    checks = [
        (dict(input_changes=["extra"]), "invalid_experiment"),
        (dict(outside_target=["extra"]), "inconclusive"),
        (dict(handshake=dict(ready_changes=[10])), "inconclusive"),
        (dict(handshake=dict(lost_responses=[10])), "symptom_masked"),
        (dict(handshake=dict(accepted_responses=7, lost_responses=[])), "mechanism_supported"),
    ]
    for survey, outcome in checks:
        row = observation(claim, choice, old, new, survey=survey)
        assert row["outcome"] == outcome and not row["confirmation_eligible"]
    with pytest.raises(ValueError, match="window"):
        observation(dict(claim, before=0), choice, old, new)


def test_ledger_uses_last_count_instead_of_summing_context(tmp_path):
    import json
    from rca.intervention.reporting import accounting

    job = tmp_path / "trial"
    log = job / "codex/sessions/log.jsonl"
    log.parent.mkdir(parents=True)
    events = [dict(type="session_meta", payload=dict(id="native"))]
    for n in [10, 20, 25]:
        events.append(
            dict(
                type="event_msg",
                payload=dict(
                    type="token_count",
                    info=dict(total_token_usage=dict(total_tokens=n, cached_input_tokens=n - 3)),
                ),
            )
        )
    log.write_text("".join(json.dumps(e) + "\n" for e in events))
    for name, value in [("start", 2), ("end", 10), ("run.exit", 0)]:
        write(job / name, value)
    ledger = accounting(dict(A=job))
    assert ledger["usage"] == dict(total_tokens=25, cached_input_tokens=22)
    with pytest.raises(ValueError, match="Duplicate"):
        accounting(dict(A=job, B=job))


def test_trial_cannot_open_after_denial(tmp_path):
    from rca.intervention.reuse import check_transport

    (tmp_path / "run.log").write_text("local worker started")
    log = tmp_path / ".ucagent/sessions/abc/single/stdout.log"
    log.parent.mkdir(parents=True)
    log.write_text("unexpected status 403 Forbidden")
    with pytest.raises(ValueError, match="403"):
        check_transport(tmp_path, tmp_path)


def test_early_termination_does_not_make_replay_eligible(tmp_path):
    from rca.intervention.reuse import producer

    with pytest.raises(ValueError, match="finished native job"):
        producer(tmp_path, tmp_path, dict(top="D"))


def test_inventory_rebinds_only_the_authorized_top():
    from rca.intervention.native import check_inventory

    top = "D_RTL/D.sv"
    dep = "D_RTL/latch.sv"
    original = dict(
        dut="D",
        project="ut_project",
        documents={"specification.md": "spec"},
        rtl={top: "parent", dep: "unchanged"},
        tests=["tests"],
        environment="env/__init__.py",
    )
    current = dict(original, rtl={top: "candidate", dep: "unchanged"})
    inputs = {**current["rtl"], **current["documents"]}
    check_inventory(original, current, inputs, "D")
    check_inventory(original, original, dict(inputs, **{top: "parent"}), "D")
    for bad in (
        original,
        dict(current, tests=["new_tests"]),
        dict(current, environment="other.py"),
        dict(current, documents={}),
        dict(current, rtl={top: "candidate"}),
        dict(current, rtl={top: "candidate", dep: "another"}),
    ):
        with pytest.raises(ValueError):
            check_inventory(original, bad, inputs, "D")
    with pytest.raises(ValueError, match="dependency"):
        check_inventory(original, current, {**inputs, dep: "another"}, "D")
    with pytest.raises(ValueError, match="specification"):
        check_inventory(original, current, {**inputs, "specification.md": "drift"}, "D")


def test_refuted_claim_distinct_from_masking_or_new_defects():
    from rca.intervention.compare import adjudicate

    rows = [
        dict(id="A", patch_sha256="one", outcome="mechanism_refuted"),
        dict(id="B", patch_sha256="two", outcome="symptom_masked"),
    ]

    def review(key, checksum, verdict):
        return dict(
            id=key,
            patch_sha256=checksum,
            verdict=verdict,
            evidence="sample",
            counterexample="untested adjacent request",
            limitations="unit scope",
        )

    assessments = dict(reviews=[review("A", "one", "unknown"), review("B", "two", "consistent")])
    results = adjudicate(rows, assessments, ["plan", "editA", "editB", "fullA", "fullB"], "new")
    assert [r["reviewed_outcome"] for r in results] == ["inconclusive", "symptom_masked"]
    assessments["reviews"][0]["verdict"] = "consistent"
    assert adjudicate(rows, assessments, ["other"], "new")[0]["reviewed_outcome"] == "mechanism_refuted"


def test_prior_scope_dispute_survives_local_mechanism_support():
    v = dict(valid=3, votes={"rtl": 3})

    def review(condition):
        axes = {k: dict(match="same") for k in ("driver", "consumer", "condition", "obligation")}
        axes["condition"]["match"] = condition
        return dict(value=dict(axes=axes))

    archive = dict(
        panel=dict(items=[dict(item=k, parts=[v]) for k in ("D", "S")]),
        alignment={"group_0": dict(status="unresolved", reviews=[review("same"), review("different")])},
        investigation={},
        roots=[dict(members={"D-1": "rtl", "S-1": "rtl"}, status="review_scope")],
        runs=dict(rows={"f": {}}),
    )
    links = dict(members={k: dict(nodes=["f"]) for k in ("D-1", "S-1")})
    rows = [dict(id="A", matrix={"f": "recovered"}, reviewed_outcome="mechanism_supported")]
    (group,) = group_impact(archive, links, rows, target="f")
    assert group["unresolved_axes"] == ["condition"]
    assert group["causal_evidence"] == "local_support_only"
    assert not group["confirmation_eligible"] and group["repair_status"] == "not_validated"


def test_quiet_nodes_and_unexpected_response_counts():
    from rca.intervention.survey import _target_differences

    a = [dict(cycle=i, before=dict(q=0), settled=dict(q=0)) for i in range(30)]
    b = [dict(cycle=i, before=dict(q=0), settled=dict(q=1)) for i in range(30)]
    assert _target_differences(a, a)["differences"] == 0
    changes = _target_differences(a, b)
    assert changes["counts"] == {"q": 30} and changes["differences"] == 30
    assert len(changes["examples"]) == 24 and all(x["phase"] == "settled" for x in changes["examples"])


def test_numeric_window_checks_pre_edge_and_settled():
    from rca.intervention.window import compare_timeline, window_plan
    from rca.validation import fingerprint

    pins = {
        "reset": [[0, 0]],
        "p_req_valid": [[0, 0, 1]],
        "p_req_ready": [[0, 0]],
        "p_resp_valid": [[0, 0], [1, 0, 1]],
        "reg": [[0, 0], [1, 0, 1]],
    }
    body = dict(
        schema=1,
        times=[1, 3],
        edges=2,
        start=0,
        scope="D",
        clock="clock",
        wave_sha256="x",
        widths={p: 1 for p in pins},
        io_delta=pins,
        directions={
            "reset": "Input",
            "p_req_valid": "Input",
            "p_req_ready": "Output",
            "p_resp_valid": "Output",
            "reg": "Implicit",
        },
    )
    ctx = dict(body, context_sha256=fingerprint(body))
    claim = dict(dut="D", target="t", cycle=1, signal="p_resp_valid", witness="reg", seed=3)
    plan = window_plan(claim, ctx)
    assert plan["begin_time"] == 0 and plan["end_time"] == 4 and plan["at_time"] == 3
    tl = []
    for i in range(4):
        values = {
            "D.clock": str(i % 2),
            "D.reset": "0",
            "D.p_req_valid": str(int(i >= 1)),
            "D.p_req_ready": "0",
            "D.p_resp_valid": str(int(i == 3)),
            "D.reg": str(int(i == 3)),
        }
        tl.append(dict(time=i, values=values))
    points = compare_timeline(plan, ctx, tl)
    assert len(points) == 4 and points[-1]["values"]["reg"] == "1"
    for changes in [[], tl[1:], tl[::-1]]:
        with pytest.raises(ValueError):
            compare_timeline(plan, ctx, changes)
    for index, pin, value in [(2, "D.p_req_valid", "0"), (3, "D.reg", "x"), (3, "D.clock", "0")]:
        altered = deepcopy(tl)
        altered[index]["values"][pin] = value
        with pytest.raises(ValueError):
            compare_timeline(plan, ctx, altered)
    del tl[3]["values"]["D.reg"]
    with pytest.raises(ValueError):
        compare_timeline(plan, ctx, tl)
