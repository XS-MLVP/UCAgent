from copy import deepcopy
import json

import pytest

from rca.intervention.__main__ import cross_round_match
from rca.intervention.archive import review_inventory
from rca.intervention.contract import registered_assignment
from rca.intervention.signals import extend, selected, hdl
from rca.intervention.native import complete_tool_output
from rca.validation import fingerprint


def make_context(name="pin", bit=1, sha="a"):
    body = dict(
        schema=1,
        scope="T",
        wave_sha256=sha,
        start=0,
        clock="clock",
        times=[1, 3],
        edges=2,
        widths={name: 1},
        directions={name: "Implicit"},
        io_delta={name: [[0, bit]]},
    )
    return dict(body, context_sha256=fingerprint(body))


def test_distinct_archives_same_samples():
    left = dict(historical={"f": dict(historical="a", current="u")}, env=1)
    right = deepcopy(left)
    right["historical"]["f"]["historical"] = "b"

    def run(ctx):
        cross_round_match(left, right, {"f": make_context()}, {"f": ctx})

    run(make_context(sha="b"))
    with pytest.raises(ValueError):
        run(make_context(bit=0, sha="b"))
    right["env"] = 2
    with pytest.raises(ValueError):
        run(make_context(sha="b"))


def test_extra_internal_pin_requires_same_wave_and_clock():
    registered = make_context()
    add = make_context("internal")
    assert extend(registered, add)["io_delta"]["internal"] == [[0, 1]]
    with pytest.raises(ValueError):
        extend(registered, make_context("internal", sha="other"))
    with pytest.raises(ValueError):
        extend(registered, make_context())


def test_clip_needs_original_complete_native_reply(tmp_path):
    d = tmp_path / ".ucagent/sessions/s1/single"
    d.mkdir(parents=True)
    data = dict(
        type="item.completed",
        item=dict(
            status="completed",
            tool="RunToffee",
            arguments=dict(seed=5),
            result=dict(content=[dict(text="start123456end")]),
        ),
    )
    (d / "stdout.log").write_text(json.dumps(data) + "\n")

    def restore(short, args):
        return complete_tool_output(tmp_path, "RunToffee", args, short)

    assert restore("start…6 chars truncated…end", dict(seed=5)) == "start123456end"
    with pytest.raises(ValueError):
        restore("start…5 chars truncated…end", dict(seed=5))
    with pytest.raises(ValueError):
        restore("start…6 chars truncated…end", dict(seed=7))


def test_display_exclusion_is_narrow(tmp_path):
    def put(name):
        f = tmp_path / name
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_text("data")

    cache = "delegation/review/01/workspace/task/.ucagent/display/s.json"
    put(cache)
    for keep in [
        "panel/display/s.json",
        "delegation/review/01/workspace/task/.ucagent/display/s.py",
        "delegation/review/01/workspace/task/.ucagent/receipt.json",
        "group/sealed.json",
    ]:
        put(keep)
    assert review_inventory(tmp_path).keys() - review_inventory(tmp_path, exclude_display=True).keys() == {
        cache
    }


def test_wire_and_guard_are_local_edits():
    src = [
        "module T(input a,b,clock, output q);\n",
        "  reg state;\n",
        "  wire w =\n",
        "    a & b;\n",
        "  always @(posedge clock) begin\n",
        "    if (a) begin\n",
        "      state <= b;\n",
        "    end\n",
        "  end\n",
        "  assign q = state;\n",
        "endmodule\n",
    ]
    assert (
        registered_assignment(src, dict(line=4, driver="w", condition="a & b & state"))
        == "    a & b & state;\n"
    )
    ok = dict(line=6, driver="state", condition="a", operation="clear")
    assert registered_assignment(src, ok) == src[5] + "      state <= 1'h0;\n"
    for bad in [dict(driver="q"), dict(line=4), dict(condition="b")]:
        with pytest.raises(ValueError):
            registered_assignment(src, dict(ok, **bad))


def test_targeted_subset_keeps_full_suite_and_headers():
    scope = dict(target="t", failures={"t": 1, "u": 2}, controls=["p"], protocol={"focused": True})
    assert selected(scope) == ["t", "p"] and len(scope["failures"]) == 2
    assert selected(dict(scope, protocol={})) == ["t", "u", "p"]
    assert hdl({"a.sv": 1, "b.v": 2, "c.vh": 3, "d.svh": 4, "tests/t.py": 5}) == {
        "a.sv": 1,
        "b.v": 2,
        "c.vh": 3,
        "d.svh": 4,
    }


def test_native_group_checker(tmp_path, monkeypatch):
    from rca.indexed import check
    from rca.intervention.contract import write

    people = {
        "D-1": dict(packet="evidence/d.json", item="D"),
        "S-1": dict(packet="evidence/s.json", item="S"),
    }
    write(
        tmp_path / "claim.json",
        dict(
            members=people,
            confirmation_eligible=False,
            axes=["driver", "obligation", "condition", "consumer"],
        ),
    )
    for n, i in [("d", 4), ("s", 7)]:
        write(tmp_path / f"evidence/{n}.json", dict(sources={"R1": dict(lines=[[i, 7]])}))
    data = dict(
        hypothesis="h",
        falsifier="f",
        parts={
            "D-1": dict(status="unknown", basis="no", refs=["R1L4"]),
            "S-1": dict(status="supported", basis="line", refs=["R1L7"]),
        },
    )
    d = tmp_path / "rca_output"
    d.mkdir()
    p = d / "panel.json"
    p.write_text(json.dumps(data))
    assert check(tmp_path, "panel")["members"] == 2
    data["parts"]["S-1"]["refs"] = ["R1L4"]
    p.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        check(tmp_path, "panel")
    del data["parts"]["S-1"]
    p.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        check(tmp_path, "panel")


def test_preserve_and_contrast_have_different_meaning():
    from rca.intervention.compare import observation
    from rca.validation import failure_outcome

    first = [["AssertionError: bad"], ["t.py", "3"], []]
    fail = dict(failure_outcome(first, "t.py:3: AssertionError"), role="native")
    passed = dict(status="passed", detail="", role="native")

    def run(t, output, witness):
        stage = dict(
            cases=dict(f=t, p=passed),
            waves=dict(
                f=dict(inputs="s", outputs=output, sample=dict(out=output, reg=witness)),
                p=dict(inputs="s", outputs=1),
            ),
        )
        return dict(environment="locked", targeted=stage, full=stage)

    def verdict(policy, bit, loss=False):
        scope = dict(
            target="f",
            controls=["p"],
            probe_only=True,
            before=0,
            witness_before=1,
            signal="out",
            witness="reg",
            failures={"f": first},
            protocol=dict(witness_policy=policy),
        )
        choice = dict(id="A", expected=1, witness_expected=bit, other_failures="unchanged")
        return observation(
            scope,
            choice,
            run(fail, 0, 1),
            run(passed, 1, bit),
            survey={"protected_losses": ["miss"] if loss else []},
        )["outcome"]

    assert verdict("preserve", 1) == "mechanism_supported"
    assert verdict("preserve", 0) == "symptom_masked"
    assert verdict("contrast", 1) == "inconclusive"
    assert verdict("restore", 0) == "mechanism_supported"
    assert verdict("restore", 0, True) == "symptom_masked"


def test_suffix_is_only_credited_after_an_exact_shared_prefix():
    from rca.intervention.survey import compare_waves

    claim = dict(signal="out", witness="reg", target="f", protocol={"focused": True})

    def series(bits):
        return {"f": dict(cycles=len(bits), inputs=str(bits), outputs="q", edge_inputs=bits)}, []

    extended = compare_waves(claim, series([0, 1]), series([0, 1, 1]))
    assert not extended["input_changes"] and extended["extension_cycles"] == 1
    assert compare_waves(claim, series([0, 1]), series([1, 1, 1]))["input_changes"] == ["f"]
    assert compare_waves(claim, series([0, 1]), series([0]))["input_changes"] == ["f"]


def test_group_refusal_keeps_its_gap():
    from rca.intervention.compare import group_impact

    archive = dict(
        runs=dict(rows={"a": {}}),
        panel=dict(items=[dict(item="D", parts=[{}])]),
        roots=[dict(members={"D-1": "open"}, status="unresolved")],
        investigation={},
        alignment={
            "group_0": dict(
                status="unresolved",
                gap="invalid_member_citations",
                reviews=[dict(value={"gap": "invalid_member_citations"})],
            )
        },
    )
    groups = group_impact(archive, dict(members={"D-1": dict(nodes=["a"])}), [])
    assert groups[0]["alignment"] == "unresolved" and groups[0]["prior_axes"] == []
    assert not groups[0]["confirmation_eligible"]


def test_native_axis_gate_requires_members_and_known_locators(tmp_path, monkeypatch):
    from rca.intervention.contract import write

    from rca.indexed import check, AXES

    people = {
        "D-1": dict(packet="evidence/d.json", item="D"),
        "S-1": dict(packet="evidence/s.json", item="S"),
    }
    write(tmp_path / "claim.json", dict(members=people, confirmation_eligible=False, axes=list(AXES)))
    for n, i in [("d", 4), ("s", 7)]:
        write(tmp_path / f"evidence/{n}.json", dict(sources={"R1": dict(lines=[[i, 7]])}))
    data = dict(
        counterexample="boundary",
        limits="no system evidence",
        axes={k: dict(basis="line", match="same", refs={"D-1": ["R1L4"], "S-1": ["R1L7"]}) for k in AXES},
    )
    output = tmp_path / "rca_output/merge.json"
    output.parent.mkdir()
    output.write_text(json.dumps(data))
    assert check(tmp_path, "merge")["references"] == 8
    del data["axes"]["driver"]["refs"]["D-1"]
    output.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="decisive"):
        check(tmp_path, "merge")
    data["axes"]["driver"]["match"] = "unknown"
    output.write_text(json.dumps(data))
    assert check(tmp_path, "merge")["references"] == 7
    output.write_text('{"axes":{},"axes":{}}')
    with pytest.raises(ValueError, match="Duplicate"):
        check(tmp_path, "merge")


def test_reuse_requires_unchanged_full_input_registry(tmp_path):
    from rca.intervention.native import check_inventory

    record = dict(
        dut="D",
        project="ut_project",
        rtl={"D_RTL/D.sv": "top", "D_RTL/ext.v": "cell", "D_RTL/macros.svh": "header"},
        documents={"specification.md": "chosen"},
    )
    inputs = {**record["rtl"], **record["documents"]}
    check_inventory(record, record, inputs, "D")
    for key in ("D_RTL/ext.v", "D_RTL/macros.svh", "specification.md"):
        with pytest.raises(ValueError):
            check_inventory(record, record, {**inputs, key: "different"}, "D")


def test_paired_score_does_not_count_new_failures_as_a_witness_gain():
    from rca.intervention.value import existing_passes, summarize

    stage = {"new_failures": [], "control_regressions": [], "adjudication_required": []}
    probe = dict(original_failure_removed=True, stages=dict(targeted=stage, full=deepcopy(stage)))
    assert existing_passes(probe)
    probe["stages"]["full"]["new_failures"].append("extra")
    assert not existing_passes(probe)
    with pytest.raises(ValueError):
        summarize([dict(dut="D"), dict(dut="D")])


def test_empty_or_wrong_source_does_not_yield_group_status(tmp_path):
    from rca.intervention.native_group import cited_rows

    members = {"S-1": dict(packet="hash", lines={"R1L3": "line"})}
    data = dict(parts={"S-1": dict(refs=["R1L3"])})
    assert cited_rows("panel", data, members)[0]["packet"] == "hash"
    data["parts"]["S-1"]["refs"] = ["R1L9"]
    with pytest.raises(ValueError):
        cited_rows("panel", data, members)


def test_distinct_protocol_ignores_bogus_groups():
    from rca.intervention.signals import observation_window

    ctx = make_context("reg")
    ctx["directions"].update(x="Input", out="Output", reset="Input", spare="Output")
    plan = observation_window(ctx, 1, "out", "reg", dict(additional_pins=["x", "out"]))
    assert plan["begin_time"] == 0 and plan["end_time"] == 4
    assert plan["signal_groups"] == {
        "clocks": ["T.clock"],
        "inputs": ["T.reset", "T.x"],
        "outputs": ["T.out"],
        "internal": ["T.reg"],
    }


def test_historical_drift_does_not_become_equivalence():
    from rca.intervention.native import historical_difference

    def sample(payload=0, valid=1, request=0):
        seq = {
            "reset": [[0, 1], [1, 0]],
            "io_in_valid": [[0, request]],
            "io_out_valid": [[0, valid]],
            "io_out_bits_data": [[0, payload]],
        }
        f = dict(
            schema=1,
            wave_sha256="wave",
            scope="D",
            times=[1, 3],
            edges=2,
            start=0,
            clock="clock",
            widths={k: 1 for k in seq},
            directions={k: ("Output" if "out" in k else "Input") for k in seq},
            io_delta=seq,
        )
        return dict(f, context_sha256=fingerprint(f))

    a, b = sample(), sample(payload=1)
    with pytest.raises(ValueError):
        historical_difference(a, b, focused=True)
    marked = historical_difference(a, b, focused=True, outside_target=True)
    assert "outside_target_drift" in marked["differences"] and not marked["exact"]
    with pytest.raises(ValueError):
        historical_difference(a, sample(request=1), focused=True, outside_target=True)
    assert (
        "invalid_payload"
        in historical_difference(sample(valid=0), sample(payload=1, valid=0), focused=True)["differences"]
    )


def test_case_link_cannot_promote_an_unrelated_root(tmp_path):
    from rca.intervention.value import qualify
    from rca.intervention.archive import digest
    from rca.intervention.contract import write

    write(tmp_path / "original/archive.json", dict(groups=2))
    selection = dict(
        target="f",
        signal="q",
        witness="w",
        archive=digest(tmp_path / "original/archive.json"),
        groups=[dict(index=0, original=fingerprint({"driver": "x"}), basis="target x")],
    )
    write(tmp_path / "mechanism-scope.json", selection)
    summary = dict(target="f", signal="q", witness="w")
    groups = [
        dict(
            index=i,
            original={"driver": key},
            claims={"member": {"nodes": ["f"]}},
            root_status="unresolved",
            alignment=None,
            mechanism_review={"A": "mechanism_supported"},
        )
        for i, key in enumerate(["x", "y"])
    ]
    report = dict(summary=summary, groups=groups)
    a, b = qualify(tmp_path, report)["groups"]
    assert a["mechanism"] and not b["mechanism"] and b["attribution"] == "same_node_only"
    groups[0]["original"]["driver"] = "z"
    with pytest.raises(ValueError):
        qualify(tmp_path, report)


def test_only_a_verified_no_write_retry_can_precede_one_success(tmp_path):
    from rca.intervention.native import _check_write
    from rca.intervention.archive import digest
    from rca.intervention.contract import write

    target = "candidate/D.sv"
    task = tmp_path / "work"
    for root, text in [(tmp_path / "prepared", "x = a;"), (task, "x = a & b;")]:
        path = root / target
        path.parent.mkdir(parents=True)
        path.write_text(text)
    write(tmp_path / "prepared/claim.json", dict(dut="D"))
    old = digest(tmp_path / "prepared" / target)
    new = digest(task / target)
    req = dict(path=target, old_string="x = a;", new_string="x = a & b;")
    bad = "0" * 64
    calls = {
        "r": ("ReplaceStringInFile", dict(req, expected_sha256=bad)),
        "s": ("ReplaceStringInFile", dict(req, expected_sha256=old)),
    }
    success = f"[INFO] Successfully replaced 1 occurrence. SHA256: {old} -> {new}."
    outputs = {
        "r": f"[ERROR] File {target} changed after it was read. Expected SHA256 {bad}, current SHA256 {old}. Read it again and retry.",
        "s": success,
    }
    _check_write(task, tmp_path, "edit", calls, outputs)
    for wrong in (success, "[ERROR] did not match", outputs["r"].replace(old, new)):
        with pytest.raises(ValueError):
            _check_write(task, tmp_path, "edit", calls, dict(outputs, r=wrong))
    calls["r"][1]["new_string"] = "x = b;"
    with pytest.raises(ValueError):
        _check_write(task, tmp_path, "edit", calls, outputs)


def test_qualifiers_explain_but_do_not_hide_changes():
    from rca.intervention.survey import classify_outputs

    def context(bit, valid):
        data = {"io_out_bits_x": [[0, bit]], "io_out_valid": [[0, valid]]}
        v = dict(
            schema=1,
            scope="D",
            clock="clock",
            times=[1],
            start=0,
            edges=1,
            io_delta=data,
            directions={k: "Output" for k in data},
            widths={k: 1 for k in data},
        )
        return dict(v, context_sha256=fingerprint(v))

    inactive = classify_outputs(context(0, 0), context(1, 0))
    assert inactive["inactive_payload_only"] and inactive["counts"]["inactive_payload"] == 2
    active = classify_outputs(context(0, 1), context(1, 1))
    assert not active["inactive_payload_only"] and active["counts"]["valid_payload"] == 2
    drift = classify_outputs(context(0, 0), context(0, 1))
    assert not drift["inactive_payload_only"] and drift["counts"]["unqualified"] == 2


def test_rejected_timeout_cannot_remove_a_real_execution_or_change_its_selection():
    from rca.intervention.native import executed_requests

    message = (
        "Error executing tool RunToffee: 1 validation error for RunToffeeArguments\ntimeout\n"
        "  Input should be less than or equal to 3600 [type=less_than_equal, input_value=5400, input_type=int]"
    )
    a = ("RunToffee", dict(timeout=5400, seed=37, targets=[]), message)
    b = ("RunToffee", dict(timeout=3600, seed=37, targets=[]), '{"ok":true}')
    failures = []
    assert executed_requests([a, b], failures) == [b] and failures == ["RunToffee"]
    assert executed_requests([b, b], []) == [b, b]
    assert executed_requests([(*a[:2], '{"ok":false}'), b], [])[0][2] == '{"ok":false}'
    for alteration in [dict(seed=38), dict(targets=["x"]), dict(timeout=5400)]:
        with pytest.raises(ValueError):
            executed_requests([a, (b[0], dict(b[1], **alteration), b[2])], [])


def test_frozen_review_indexes_deduplicate_and_reject_a_replaced_leaf():
    from rca.intervention.review_index import pack_review, unpack_review

    action = {"node": "f", "edits": [dict(cycle=4)]}
    claim = {
        "history_sha256": "hash",
        "window": [{"cycle": 4}],
        "failures": {"f": {"first": "bad"}, "u": {"first": "other"}},
        "historical_input_experiments": {"D": {"action": action, "changes": []}},
        "observations": [
            dict(
                id=k,
                matrix={"f": "recovered", "u": "unchanged"},
                first_failure_changes={"u": {"kind": "unchanged", "diagnosis": ["other"]}},
                posthoc_output_details={},
                unexplained_output_changes=[],
                sample={"q": 0, "reg": int(k == "B")},
                runs=dict(full=dict(cases=2, failures=["u"])),
                wave_comparison={"outside_target": [], "target_differences": {"examples": []}},
            )
            for k in "AB"
        ],
    }
    saved = deepcopy(claim)
    compact, files = pack_review(claim)
    assert saved == claim == unpack_review(compact, files)
    assert "$evidence" in compact["observations"][0]
    nodes = files["review_inputs/nodes.json"]
    assert nodes["u"]["A"]["change"] == nodes["u"]["B"]["change"]
    removed = nodes["u"]["A"]["change"]["$evidence"]
    value = files.pop(removed)
    with pytest.raises(ValueError):
        unpack_review(compact, files)
    files[removed] = dict(value, kind="different")
    with pytest.raises(ValueError):
        unpack_review(compact, files)


def test_scoped_history_requires_exact_assertion_and_preserves_trigger(tmp_path):
    from rca.intervention.native import qualify_baseline

    original = tmp_path / "original"
    node = "other"
    old = [["AssertionError: guest address", "assert 2 == 0"], ["test.py", "12"], []]
    new = [["AssertionError: guest address", "assert 3 == 0"], ["test.py", "12"], []]
    expected = dict(original="frozen", rows={node: dict(full=dict(first=old))})
    claim = dict(
        signal="flag",
        witness="reg",
        target="trigger",
        protocol=dict(focused=True, additional_pins=["p_bits_x"]),
    )
    output = dict(
        full=dict(receipt="f", cases={node: dict(detail=fingerprint(new))}), targeted=dict(receipt="t")
    )
    file = tmp_path / "historical-scope.json"
    note = dict(
        historical="frozen",
        target="trigger",
        baseline_receipts=dict(full="f", targeted="t"),
        reason="observed pretrial",
        other_diagnostics={node: dict(original=old, current=new)},
        target_payloads=["p_bits_data"],
    )
    assert qualify_baseline(original, claim, output, expected) is None
    file.write_text(json.dumps(note))
    assert qualify_baseline(original, claim, output, expected) == note
    for bad in (
        dict(target_payloads=["p_bits_x"]),
        dict(target_payloads=["p_valid"]),
        dict(historical="other"),
        dict(target="x"),
        dict(other_diagnostics={"trigger": {}}),
        dict(baseline_receipts=dict(full="g", targeted="t")),
    ):
        candidate = dict(note, **bad)
        file.write_text(json.dumps(candidate))
        with pytest.raises(ValueError):
            qualify_baseline(original, claim, output, expected)
    new[1][1] = "13"
    file.write_text(json.dumps(note))
    with pytest.raises(ValueError):
        qualify_baseline(original, claim, output, expected)


def test_explicit_build_budget_does_not_change_tests(tmp_path):
    from rca.intervention.__main__ import prepare_trial
    from rca.intervention.archive import read

    inputs = tmp_path / "inputs"
    (inputs / "D_RTL").mkdir(parents=True)
    for k in ("D.sv", "cell.v", "macros.svh"):
        (inputs / "D_RTL" / k).write_text("fixture")
    (inputs / "ut_project/dut").mkdir(parents=True)
    claim = dict(dut="D", seed=37, failures={"t": "f"}, controls=["c"])
    prepare_trial(tmp_path / "one", inputs, claim)
    prepare_trial(tmp_path / "two", inputs, claim, build_timeout=10800)
    assert read(tmp_path / "one/input.json") == read(tmp_path / "two/input.json")
    recipe = read(tmp_path / "two/options.json")["ut_native_build_recipe"]
    assert recipe["build_timeout"] == 10800 and recipe["filelist"] == ["D_RTL/cell.v"]
    with pytest.raises(ValueError, match="budget"):
        prepare_trial(tmp_path / "three", inputs, claim, build_timeout=14401)

def test_output_change_is_not_by_itself_proof_of_masking():
    from rca.intervention.compare import observation
    from rca.validation import failure_outcome
    first=[["AssertionError: missing"],["test.py","12"],[]]
    ok=dict(status="passed",detail="",role="native")
    failed=dict(failure_outcome(first,"test.py:12: AssertionError"),role="native")
    claim=dict(target="f",controls=["c"],signal="replay",witness="request",failures=dict(f=first),
               before=0,witness_before=1,probe_only=True,protocol=dict(witness_policy="preserve"))
    forecast=dict(id="A",expected=1,witness_expected=1,other_failures="unchanged")
    def make(case, replay, watch, digest):
        stage=dict(cases=dict(f=case,c=ok),waves=dict(
            f=dict(inputs="unchanged",outputs=replay,sample=dict(replay=replay,request=watch)),
            c=dict(inputs="unchanged",outputs=digest)))
        return dict(full=stage,targeted=stage,environment="same")
    org=make(failed,0,1,"before")
    assert observation(claim,forecast,org,make(ok,1,1,"different"))["outcome"]=="inconclusive"
    assert observation(claim,forecast,org,make(ok,1,0,"different"))["outcome"]=="symptom_masked"
    assert observation(claim,forecast,org,make(ok,1,1,"before"))["outcome"]=="mechanism_supported"


def test_post_reset_group_counts_never_drop_different_grids():
    from rca.intervention.survey import phase_summary
    combined=phase_summary({"a":{"same_grid":True,"post_reset":{}},
                            "b":{"same_grid":False,"post_reset":{"replay":2}},
                            "c":{"gap":"no_common_clock"}})
    assert combined["cases"]==dict(initialization_only=1,time_grid_changes=1,unclassified_nodes=1,post_reset_nodes=1)
    assert combined["signals"]==dict(replay=2)



def test_parallel_barrier_binds_before_and_prediction(tmp_path):
    from rca.intervention.parallel import reserve,audit_overlap
    from rca.intervention.contract import write,inventory
    from rca.intervention.archive import read
    for name in ("scope.json","original/source.json","original/inputs.json","before/options.json"):
        write(tmp_path/name,{})
    for key in ("before","predict"):
        p=tmp_path/key
        write(p/"prepared/claim.json",dict(role=key))
        write(p/"input.json",inventory(p/"prepared"))
        write(p/"run.exit",0)
    b=dict(session="b",end=9999999999)
    p=dict(session="p",start=1)
    with pytest.raises(ValueError):
        audit_overlap(tmp_path,"before","predict",b,p)
    reserve(tmp_path,"before","predict")
    with pytest.raises(ValueError):
        audit_overlap(tmp_path,"before","predict",b,p)
    p["start"]=read(tmp_path/"parallel.json")["registered"]
    assert audit_overlap(tmp_path,"before","predict",b,p)["parallel"]["limit"]==2
    with pytest.raises(ValueError):
        audit_overlap(tmp_path,"before","predict",b,dict(p,session="b"))
    write(tmp_path/"predict/prepared/leak.json",{})
    with pytest.raises(ValueError):
        audit_overlap(tmp_path,"before","predict",b,p)
