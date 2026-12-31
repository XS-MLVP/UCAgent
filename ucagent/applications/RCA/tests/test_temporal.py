"""Negative controls for temporal probes. The fixtures describe synthetic traces only."""

import pytest
from pydantic import ValidationError

from rca.challenge import compare
from rca.proposal import Candidate, materialize, read_json, statement
from rca.temporal import Protocol, losses
from test_review import write
from test_trial import TARGET, OTHER, measured as measured, source as source, proposal as proposal


DESIGN = """module Block(input clk, reset, start, error, output response);
reg pending;
always @(posedge clk or posedge reset) begin
  if (reset) begin
    pending <= error;
  end
  else begin
    if (start) begin
      other <= error;
    end
  end
end
assign response =
  pending;
endmodule
"""


def clear():
    return Candidate(
        id="A",
        hypothesis="State can survive a transaction",
        falsifier="Valid response lost",
        driver="pending",
        line=8,
        operation="clear",
        guard="start",
        output=0,
        internal=0,
        recover=[],
    )


def brief():
    return dict(
        witness="pending",
        clock="clk",
        protocol=dict(clear_guard=True, protected=[dict(cycle=3, signal="response", value=1)]),
    )


def test_guarded_edit_inserts_exactly_one_statement_and_leaves_original_bytes(tmp_path):
    (tmp_path / "design.sv").write_text(DESIGN)
    write(tmp_path / "brief.json", brief())
    (tmp_path / "rca_output").mkdir(exist_ok=True)
    path = tmp_path / "rca_output/edit_a.sv"
    path.write_text("pending <= 1'b0;")
    data, patch = materialize(tmp_path, clear(), "Block.sv")
    assert data.decode() == DESIGN.replace("      other", "      pending <= 1'b0;\n      other")
    assert patch.count(b"+      pending") == 1
    assert (tmp_path / "design.sv").read_text() == DESIGN
    path.write_text("pending <= 1'b0;\nother <= 1'b0;")
    with pytest.raises(ValueError):
        materialize(tmp_path, clear(), "Block.sv")
    regular = clear().model_copy(
        update=dict(operation="replace", driver="response", line=14, rhs="pending & start", guard=None)
    )
    assert statement(DESIGN, regular) == "  pending & start;\n"


@pytest.mark.parametrize(
    "change",
    [
        "absent",
        "clock",
        "output",
        "guard",
        "reset",
        "other_scope",
        "under_reset",
        "comment",
        "operator",
        "not_scalar",
    ],
)
def test_invalid_clears_are_rejected(change):
    text, choice, info = DESIGN, clear(), brief()
    if change == "absent":
        info["protocol"]["clear_guard"] = False
    if change == "clock":
        info["clock"] = "unrelated"
    if change == "output":
        choice.driver = "response"
    if change == "guard":
        choice.guard = "error"
    if change == "reset":
        choice.guard = "reset"
        choice.line = 4
    if change == "other_scope":
        text = text.replace("  else begin", "end\nalways @(posedge clk) begin\n  if (enabled) begin")
        choice.line += 2
    if change == "under_reset":
        text = text.replace("  else begin", "  if (reset) begin")
    if change == "comment":
        text = text.replace("  else begin", "  else begin /*").replace("      other", "      */ other")
    if change == "operator":
        text = text.replace("if (start)", "if (start || reset)")
    if change == "not_scalar":
        text = text.replace("reg pending", "reg [7:0] pending")
    with pytest.raises(ValueError):
        statement(text, choice, info)


def test_temporal_policy_requires_distinct_protected_samples():
    with pytest.raises(ValidationError):
        Protocol(clear_guard=True)
    guard = dict(signal="response", cycle=1, value=1)
    with pytest.raises(ValidationError):
        Protocol(protected=[guard, guard])
    with pytest.raises(ValidationError):
        Protocol(protected=[dict(guard, cycle=True)])
    with pytest.raises(ValidationError):
        Protocol(witness_policy="ignore")
    with pytest.raises(ValueError, match="No measured"):
        losses(Protocol(protected=[guard]), {"pins": {}})


def test_unchanged_internal_can_be_required_but_contrast_cannot_confirm(measured):
    data = read_json(measured[0], "comparison.json")
    data["brief"]["protocol"] = dict(witness_policy="preserve")
    assert compare(data, "B")["measured"] == "mechanism_supported"
    assert compare(data, "A")["measured"] == "symptom_masked"
    data["brief"]["protocol"] = dict(witness_policy="contrast")
    assert compare(data, "A")["measured"] == "inconclusive"
    assert compare(data, "B")["measured"] == "inconclusive"


def test_focus_preserves_full_failure_matrix_and_uncredited_diagnostics(measured):
    data = read_json(measured[0], "comparison.json")
    data["brief"]["protocol"] = dict(focused=True)
    for report in [data, data["variants"]["A"]]:
        del report["waves"][OTHER]
        report["cases"][OTHER]["diagnostic"] = "TimeoutError"
    assert compare(data, "A")["changes"][OTHER] == "unchanged"
    data["variants"]["A"]["cases"][OTHER].update(status="PASS", first=None, location=None)
    answer = compare(data, "A")
    assert answer["changes"][OTHER] == "diagnostic_changed" and answer["measured"] == "inconclusive"
    del data["variants"]["A"]["cases"][OTHER]
    with pytest.raises(ValueError):
        compare(data, "A")


def test_protected_state_loss_masks_an_apparent_recovery(measured):
    data = read_json(measured[0], "comparison.json")
    policy = dict(
        protected=[dict(signal="real_fault", cycle=1, phase="pre_edge", value=1)],
        additional_pins=["real_fault"],
    )
    data["brief"]["protocol"] = policy
    for report in [data, data["variants"]["A"]]:
        report["waves"][TARGET]["pins"] = {"real_fault": {"pre_edge": ["0", "1", "0"]}}
    assert compare(data, "A")["measured"] == "mechanism_supported"
    data["variants"]["A"]["waves"][TARGET]["pins"]["real_fault"]["pre_edge"][1] = "0"
    row = compare(data, "A")
    assert row["measured"] == "symptom_masked" and row["protected_losses"] == policy["protected"]
    data["waves"][TARGET]["pins"]["real_fault"]["pre_edge"][1] = "0"
    with pytest.raises(ValueError, match="baseline"):
        compare(data, "A")


def test_extension_checks_every_old_edge_including_the_first_one(measured):
    data = read_json(measured[0], "comparison.json")
    data["brief"]["protocol"] = dict(allow_extension=True)
    old, new = data["waves"][TARGET], data["variants"]["A"]["waves"][TARGET]
    old.update(edges=3, edge_inputs=["a", "b", "c"], edge_other_outputs=["x", "y", "z"])
    new.update(
        edges=4,
        edge_inputs=["a", "b", "c", "d"],
        edge_other_outputs=["x", "y", "z", "w"],
        inputs="longer input",
        other_outputs="longer output",
        response="0010",
    )
    assert compare(data, "A")["extension_cycles"] == 1
    assert compare(data, "A")["measured"] == "mechanism_supported"
    new["edge_inputs"][0] = "changed"
    assert compare(data, "A")["measured"] == "invalid_experiment"
    new["edge_inputs"] = ["a", "b", "c", "d"]
    new["edge_other_outputs"][1] = "changed"
    assert compare(data, "A")["measured"] == "inconclusive"
    new["edge_inputs"].pop()
    with pytest.raises(ValueError, match="Incomplete"):
        compare(data, "A")


def test_all_native_recordings_participate_in_optional_survey(measured):
    from copy import deepcopy
    from rca.temporal import compare_recordings

    data = read_json(measured[0], "comparison.json")
    data["brief"]["survey"] = {"qualifiers": {"data": "valid"}, "reset": "reset"}
    item = data["variants"]["A"]
    with pytest.raises(ValueError, match="survey"):
        compare(data, "A")
    signatures = {"edges": 3, "inputs": "i", "outputs": "o", "qualified": "q", "outside_reset": "r"}
    cases = {key: dict(selftest=False) for key in [TARGET, OTHER, "quiet"]}
    cases["helper"] = dict(selftest=True)
    records = {k: dict(signature=dict(signatures)) for k, r in cases.items() if not r["selftest"]}
    records["quiet"]["signature"]["edges"] = 0
    left = dict(full=dict(cases=cases, recordings=records))
    right = deepcopy(left)

    def survey():
        return compare_recordings(left, right, TARGET)

    assert survey() == dict(native_cases=3, static=["quiet"], input_changes=[], output_changes={})
    delta = right["full"]["recordings"][OTHER]["signature"]
    delta["outputs"] = "changed"
    assert survey()["output_changes"] == {OTHER: "reset_only"}
    delta["outside_reset"] = "new"
    assert survey()["output_changes"] == {OTHER: "inactive_payload_only"}
    delta["qualified"] = "changed"
    assert survey()["output_changes"] == {OTHER: "other"}
    item["survey"] = survey()
    assert compare(data, "A")["measured"] == "inconclusive"
    delta["inputs"] = "drift"
    item["survey"] = survey()
    assert compare(data, "A")["measured"] == "invalid_experiment"
    del right["full"]["recordings"][OTHER]
    with pytest.raises(ValueError, match="Incomplete"):
        survey()


def test_skip_inactive_and_multiline_reset_context():
    source = DESIGN.replace("  else begin", "  if (reset)\n  begin")
    with pytest.raises(ValueError, match="reset guard"):
        statement(source, clear().model_copy(update={"line": 9}), brief())
    source = DESIGN.replace("assign response =", "/*\nassign response =").replace(
        "endmodule", "*/\nendmodule"
    )
    replacement = clear().model_copy(
        update=dict(operation="replace", driver="response", line=15, rhs="pending & start", guard=None)
    )
    with pytest.raises(ValueError, match="commented"):
        statement(source, replacement)


@pytest.mark.parametrize(
    "valid,updated,expected",
    [
        ("010", "010", "mechanism_supported"),
        ("011", "011", "inconclusive"),
        ("011", "010", "symptom_masked"),
        ("010", "000", "symptom_masked"),
        ("010", "0x0", "inconclusive"),
        ("01x", "01x", "inconclusive"),
        ("010", "011", "inconclusive"),
    ],
)
def test_payload_change_compares_the_registered_valid_bit(measured, valid, updated, expected):
    data = read_json(measured[0], "comparison.json")
    data["brief"]["survey"] = dict(qualifiers={"response": "out_valid"})
    item = data["variants"]["A"]
    item["survey"] = dict(input_changes=[], output_changes={})
    left, right = (part["waves"][TARGET] for part in (data, item))
    left["pins"] = {"out_valid": {"post_edge": list(valid)}}
    right["pins"] = {"out_valid": {"post_edge": list(updated)}}
    right["response"] = "000"
    row = compare(data, "A")
    assert row["measured"] == expected
    if valid == updated == "010":
        assert row["payload"]["inactive"] == [2] and row["lost_responses"] == []
        item["cases"][OTHER]["first"] = "changed"
        row = compare(data, "A")
        assert row["first_failures"] == {OTHER: "same_location"} and row["measured"] == "inconclusive"
        item["cases"][OTHER]["location"] = ["b.py", "83"]
        assert compare(data, "A")["first_failures"] == {OTHER: "moved"}
    if updated == "000":
        assert row["lost_responses"] == [1]


def test_payload_qualification_rejects_invalid_baseline_and_missing_samples(measured):
    data = read_json(measured[0], "comparison.json")
    data["brief"]["survey"] = dict(qualifiers={"response": "out_valid"})
    item = data["variants"]["A"]
    item["survey"] = dict(input_changes=[], output_changes={})
    with pytest.raises(ValueError, match="Missing settled"):
        compare(data, "A")
    for part in [data, item]:
        part["waves"][TARGET]["pins"] = {"out_valid": {"post_edge": list("000")}}
    with pytest.raises(ValueError, match="originally valid"):
        compare(data, "A")


def test_registered_payload_qualifier_is_included_in_the_cursor(source):
    from rca.trial import inventory

    trial = read_json(source, "trial.json")
    trial.update(survey=dict(qualifiers={"response": "response_valid"}), stimulus=["valid"], cursor=3)
    write(source / "trial.json", trial)
    contract, _ = inventory(source, "Ready")
    assert contract.window()["query"]["signal_groups"]["outputs"] == [
        contract.scope + ".response",
        contract.scope + ".response_valid",
    ]
    trial["survey"]["qualifiers"]["response"] = "response"
    write(source / "trial.json", trial)
    with pytest.raises(ValueError, match="separate output"):
        inventory(source, "Ready")
