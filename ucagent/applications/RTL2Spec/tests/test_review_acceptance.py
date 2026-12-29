"""Reject incomplete reviews, stale acceptance, forged receipts and concurrent edits."""

import json

import pytest

from rtl2spec.documents import artifact_paths, document_sections
from rtl2spec.review import ASPECTS, prepare_review, finalize, validate_behavior_facts
from rtl2spec.sv_frontend import assignment_facts
from rtl2spec.validation import validate


def test_planning_gaps_are_visible_and_recomputed(artifacts):
    path = artifacts / 'outputs/validation.json'
    record = json.loads(path.read_text())
    checks = record['checks']
    assert checks['ok'] and checks['warnings'] and record['coverage'] == 'Unrun'
    assert checks['source_review']['asserted'] == 1
    assert checks['source_review']['local_assignments'] == checks['source_review']['supports']['data'] == 1
    assert record['model_version'] == 10 and set(record['tool_sha256']) == {'dvspec', 'rtl2spec'}
    assert checks['extraction']['status'] == 'no_match'
    assert checks['planning']['unchecked_outputs'] == 1
    assert checks['planning']['unspecified_prerequisites']['examples'] == ['TP-DATA']
    assert validate(artifacts, 'Sbuffer', 'DefaultConfig', 'final')['ok']
    checks['planning']['unchecked_outputs'] = 0
    path.write_text(json.dumps(record))
    result = validate(artifacts, 'Sbuffer', 'DefaultConfig', 'final')
    assert not result['ok'] and 'differs from live evidence' in result['error']


@pytest.mark.parametrize('roles', [[], ['proof'], ['timing'], ['data', 'data']])
def test_review_rejects_wrong_fact_scope(artifacts, roles):
    target = artifacts / 'outputs/semantic_review.json'
    value = json.loads(target.read_text())
    value['behaviors'][0]['facts'][0]['supports'] = roles
    target.write_text(json.dumps(value))
    result = validate(artifacts, 'Sbuffer', 'DefaultConfig', 'review')
    assert not result['ok'] and ('supports' in result['error'] or 'timing' in result['error'])


def test_raw_assignment_citation_uses_synthesis_branch(workspace, command, monkeypatch):
    from conftest import RTL, complete_review, draft

    rtl = RTL.replace('endmodule', '`else\nassign io_result = ~io_data;\n`endif\nendmodule')
    rtl = rtl.replace(');\nassign', ');\n`ifdef SYNTHESIS\nassign')
    monkeypatch.setenv('RTL2SPEC_TEST_STATE_RTL', rtl)
    assert command._run('evidence', 'Sbuffer')['ok']
    draft(workspace)
    design = artifact_paths(workspace, 'Sbuffer')[0]
    design.write_text(design.read_text().replace('Sbuffer.sv:1-8', 'Sbuffer.sv:1-11'))
    assert command._run('metadata', 'Sbuffer')['ok']
    complete_review(workspace)
    result = validate(workspace, 'Sbuffer', 'DefaultConfig', 'review')
    assert result['ok'], result
    path = workspace / 'outputs/semantic_review.json'
    record = json.loads(path.read_text())
    fact = record['behaviors'][0]['facts'][0]
    fact['rhs'] = '~io_data'
    fact['evidence'][0].update(start_line=11, end_line=11)
    path.write_text(json.dumps(record))
    result = validate(workspace, 'Sbuffer', 'DefaultConfig', 'review')
    assert not result['ok'] and 'contradicts' in result['error']


def test_plan_is_required_and_independently_reviewed(artifacts):
    """Both files must exist; changing only a plan invalidates the review baseline."""
    design, plan, _ = artifact_paths(artifacts, "Sbuffer")
    original = plan.read_bytes()
    plan.unlink()
    missing = validate(artifacts, "Sbuffer", "DefaultConfig", "draft")
    assert not missing["ok"] and plan.name in missing["error"]
    assert missing['artifact'] == f'outputs/{plan.name}'
    plan.write_bytes(original + b"changed")
    stale = validate(artifacts, "Sbuffer", "DefaultConfig", "review")
    assert not stale["ok"] and "不一致" in stale["error"]
    with pytest.raises(ValueError, match="拒绝覆盖"):
        prepare_review(artifacts, "Sbuffer", "DefaultConfig")
    assert "### Testplan" not in design.read_text()


@pytest.mark.parametrize("defect", ["pending", "missing_behavior", "duplicate_behavior", "missing_check",
                                    "empty_conclusion", "unknown_source", "line_range", "missing_open", "unknown_binding",
                                    "wrong_fact", "missing_fact", "checks_list", "checks_null", "checks_string",
                                    "unknown_field", "unknown_role", "unknown_citation", "forged_comparison"])
def test_review_gate_checks_actual_records(artifacts, defect):
    """A marker alone cannot satisfy current behavior coverage and real source references."""
    path = artifacts / "outputs/semantic_review.json"
    value = json.loads(path.read_text())
    behavior = value["behaviors"][0]
    check = behavior["checks"]["acceptance"]
    if defect == "pending":
        check["status"] = "pending"
    elif defect == "missing_behavior":
        value["behaviors"] = []
    elif defect == "duplicate_behavior":
        value["behaviors"].append(behavior)
    elif defect == "missing_check":
        del behavior["checks"]["bypass"]
    elif defect == "empty_conclusion":
        check["conclusion"] = " "
    elif defect == "unknown_source":
        check["evidence"][0]["path"] = "../../outside.sv"
    elif defect == "line_range":
        check["evidence"][0]["end_line"] = 999
    elif defect == "missing_open":
        check.update(status="open", open_id="OPEN-NOT-DEFINED")
    elif defect == "unknown_binding":
        behavior["checks"]["verification_plan"]["bindings"][0]["target"] = "TP-UNKNOWN"
    elif defect == 'unknown_field':
        check['verified'] = True
    elif defect == 'unknown_role':
        del behavior['facts'][0]['supports']
    elif defect == 'unknown_citation':
        behavior['facts'][0]['evidence'][0]['extra'] = 'unspecified'
    elif defect == 'forged_comparison':
        behavior['checks']['verification_plan']['bindings'][0]['checked_ports'] = ['io_result']
    elif defect == "wrong_fact":
        behavior["facts"][0]["rhs"] = "io_missing"
    elif defect.startswith("checks_"):
        behavior["checks"] = {"checks_list": [], "checks_null": None, "checks_string": "reviewed"}[defect]
    else:
        behavior["fact_status"] = "asserted"
        behavior["facts"] = []
    path.write_text(json.dumps(value))
    result = validate(artifacts, "Sbuffer", "DefaultConfig", "review")
    assert not result["ok"] and result["artifact"].endswith("semantic_review.json"), result
    assert "action='review'" in result["next_action"]


def test_formatting_change_preserves_reviewed_behavior(artifacts):
    """Changing blank-line formatting keeps the behavior's reviewed answers."""
    design, _, _ = artifact_paths(artifacts, "Sbuffer")
    design.write_text(design.read_text() + "\n\n")
    result = validate(artifacts, "Sbuffer", "DefaultConfig", "review")
    assert not result["ok"] and "stale review" in result["error"]
    prepared = prepare_review(artifacts, "Sbuffer", "DefaultConfig")
    value = json.loads((artifacts / "outputs/semantic_review.json").read_text())
    assert prepared["preserved_behaviors"] == 1
    assert all(check["status"] != "pending" for b in value["behaviors"] for check in b["checks"].values())


@pytest.mark.parametrize('replacement', ['### BEH-FORWARD', '#### BEH-FORWARD：重复\n\n#### BEH-FORWARD'])
def test_review_requires_unique_flows_under_components(artifacts, replacement):
    design, _, _ = artifact_paths(artifacts, 'Sbuffer')
    design.write_text(design.read_text().replace('#### BEH-FORWARD', replacement))
    with pytest.raises(ValueError, match='Sbuffer_design_document_zh.md.*接口和数据流.*四级标题'):
        prepare_review(artifacts, 'Sbuffer', 'DefaultConfig')


def test_changed_behavior_is_reset(artifacts):
    """Changing a behavior's section resets its completed review answers."""
    design, _, _ = artifact_paths(artifacts, "Sbuffer")
    original = design.read_text()
    heading = next(line for line in original.splitlines() if line.startswith("#### BEH-FORWARD"))
    design.write_text(original.replace(heading, heading + " (revised)"))
    prepared = prepare_review(artifacts, "Sbuffer", "DefaultConfig")
    value = json.loads((artifacts / "outputs/semantic_review.json").read_text())
    assert prepared["preserved_behaviors"] == 0
    assert value["behaviors"][0]["checks"]["acceptance"]["status"] == "pending"


def test_unmodeled_behavior_cannot_get_reviewed(artifacts):
    """An authored addition needs the matching model update."""
    design, _, _ = artifact_paths(artifacts, "Sbuffer")
    text = design.read_text()
    sections = document_sections(text)
    index = next(i for i, s in enumerate(sections) if s["title"].startswith("BEH-FORWARD"))
    heading = "# " + sections[index + 1]["title"]
    text = text.replace(heading, "#### BEH-SECOND：第二条流程\n\nNew behavior.\n\n" + heading)
    design.write_text(text)
    with pytest.raises(ValueError, match="模型"):
        prepare_review(artifacts, "Sbuffer", "DefaultConfig")


def test_same_baseline_preserves_review_answers(artifacts):
    """Retrying the preparation action cannot silently erase completed current answers."""
    path = artifacts / "outputs/semantic_review.json"
    before = path.read_bytes()
    result = prepare_review(artifacts, "Sbuffer", "DefaultConfig")
    assert result["preserved"] and path.read_bytes() == before


def test_complex_behavior_can_explicitly_defer_machine_fact(artifacts):
    """Complex semantics remain reviewable when no deterministic fact extractor applies."""
    path = artifacts / "outputs/semantic_review.json"
    value = json.loads(path.read_text())
    behavior = value["behaviors"][0]
    behavior["fact_status"] = "no_deterministic_fact"
    behavior["facts"] = []
    behavior["fact_reason"] = "The behavior depends on a multi-cycle arbitration invariant; see OPEN-FORMAL-01."
    path.write_text(json.dumps(value))
    assert validate(artifacts, "Sbuffer", "DefaultConfig", "review")["ok"]


@pytest.mark.parametrize("status", ["asserted", "no_deterministic_fact"])
@pytest.mark.parametrize("aspect", ASPECTS)
def test_each_review_aspect_requires_matching_behavior_evidence(tmp_path, status, aspect):
    """Deferring machine facts must preserve every aspect's source-citation boundary."""
    source = "block.sv"
    (tmp_path / source).write_text("module Block(input a, output b);\nassign b = a;\nendmodule\n")
    behavior = {"id": "BEH-FORWARD", "fact_status": status, "facts": [],
                "fact_reason": "Multi-cycle invariant remains open under OPEN-FORMAL-01."}
    if status == "asserted":
        behavior["facts"] = [{"kind": "assignment", "supports": ["data"], "lhs": "b", "rhs": "a", "operator": "=",
                              "process": "continuous", "event": None, "guards": [],
                              "evidence": [{"path": source, "start_line": 2, "end_line": 2}]}]
    arguments = (tmp_path, [behavior], {"module": "Block", "sources": {source: "captured"}}, tmp_path / "semantic_review.json",
                 {"OPEN-FORMAL-01": "Open"}, {"BEH-FORWARD": [(source, 2, 2)]})
    # A single shared line is enough; review context may extend beyond an E-*.
    validate_behavior_facts(*arguments, {"BEH-FORWARD": {aspect: [(source, 1, 2)]}})
    with pytest.raises(ValueError, match=rf"BEH-FORWARD/{aspect}: review evidence must overlap"):
        validate_behavior_facts(*arguments, {"BEH-FORWARD": {aspect: [(source, 3, 3)]}})


def test_deferred_fact_cannot_bypass_review_citation_gate(artifacts):
    """The full review gate rejects an unrelated range even for a justified OPEN item."""
    path = artifacts / "outputs/semantic_review.json"
    value = json.loads(path.read_text())
    behavior = value["behaviors"][0]
    behavior.update(fact_status="no_deterministic_fact", facts=[],
                    fact_reason="Multi-cycle invariant requires OPEN-FORMAL-01.")
    behavior["checks"]["acceptance"]["evidence"] = [
        {"path": "outputs/evidence/Sbuffer.sv", "start_line": 9, "end_line": 9}
    ]
    path.write_text(json.dumps(value))
    result = validate(artifacts, "Sbuffer", "DefaultConfig", "review")
    assert not result["ok"] and "review evidence must overlap" in result["error"], result


def test_structured_fact_matching_handles_expression_spacing_and_reset():
    """Deterministic facts match normalized RTL expressions and reset assignments by line."""
    source = """module Block(input clock, reset_n, input[7:0] data, mask, output logic[7:0] state, result);
always_ff @(posedge clock) begin
  if (!reset_n) begin
    state <= 8'h00;
  end
end
assign result = data & mask;
endmodule
"""
    facts = assignment_facts(source, "Block")
    assert facts[0]["guards"] == [{"condition": "!reset_n", "branch": "then"}]
    assert facts[0]["event"] == "@(posedge clock)"
    assert facts[0]["rhs"] == "8'h00" and facts[0]["start_line"] == 4
    assert facts[1]["rhs"] == "data & mask" and facts[1]["process"] == "continuous"


@pytest.mark.parametrize("artifact", ["design", "plan", "report", "review", "receipt", "checks", "scope", "missing"])
def test_final_gate_rejects_inconsistent_acceptance(artifacts, artifact):
    """Final completion checks the acceptance result, scope and published artifacts."""
    path = artifacts / "outputs/validation.json"
    if artifact in {'design', 'plan'}:
        path = artifact_paths(artifacts, 'Sbuffer')[int(artifact == 'plan')]
        path.write_bytes(path.read_bytes() + b'\n')
        result = finalize(artifacts, 'Sbuffer', 'DefaultConfig')
        assert not result['ok'] and ('stale review' if artifact == 'design' else '不一致') in result['error']
        return
    if artifact == "report":
        path = artifact_paths(artifacts, "Sbuffer")[2]
        path.write_text(path.read_text() + "\nChanged after acceptance.\n")
    elif artifact == "review":
        path = artifacts / "outputs/semantic_review.json"
        value = json.loads(path.read_text())
        value["behaviors"][0]["checks"]["acceptance"]["conclusion"] += " Additional review."
        path.write_text(json.dumps(value))
    elif artifact in {"receipt", "checks", "scope"}:
        value = json.loads(path.read_text())
        if artifact == "receipt":
            value["artifact_sha256"] = {}
        elif artifact == "checks":
            value["checks"]["ok"] = False
        else:
            value["simulation"] = "Pass"
        path.write_text(json.dumps(value))
    else:
        path.unlink()
    result = validate(artifacts, "Sbuffer", "DefaultConfig", "final")
    assert not result["ok"] and result["artifact"].endswith("validation.json"), result
    assert "action='finalize'" in result["next_action"]


def test_quality_signoff_edits_do_not_invalidate_semantic_review(artifacts):
    """A revised report needs final acceptance, while reviewed document records stay current."""
    _, _, report = artifact_paths(artifacts, 'Sbuffer')
    report.write_text(report.read_text().replace('仅覆盖文档', '本记录仅覆盖文档'))
    assert validate(artifacts, 'Sbuffer', 'DefaultConfig', 'review')['ok']
    result = validate(artifacts, 'Sbuffer', 'DefaultConfig', 'final')
    assert not result['ok'] and 'stale acceptance' in result['error']
    assert finalize(artifacts, 'Sbuffer', 'DefaultConfig')['ok']


def test_finalization_publishes_report_and_receipt_once(artifacts, command):
    """A repeated finalization replaces its owned block and preserves semantic answers."""
    review = (artifacts / "outputs/semantic_review.json").read_bytes()
    result = command._run("finalize", "Sbuffer")
    assert result["ok"], result
    design, _, report = artifact_paths(artifacts, "Sbuffer")
    assert report.read_text().count("<!-- rtl2spec-acceptance:start -->") == 1
    assert (artifacts / "outputs/semantic_review.json").read_bytes() == review
    assert validate(artifacts, "Sbuffer", "DefaultConfig", "final")["ok"]
    log = [json.loads(line) for line in (artifacts / "outputs/logs/actions.jsonl").read_text().splitlines()]
    assert log[-1]["action"] == "finalize" and log[-1]["ok"]
    assert log[-1]["elapsed_seconds"] >= 0
    assert not any(key in log[-1] for key in ("stdout", "stderr", "api_key"))


def test_concurrent_change_blocks_acceptance(artifacts, monkeypatch):
    """A document edit arriving during checks prevents publication of new acceptance."""
    import rtl2spec.validation as validation
    original = validation.validate
    receipt = artifacts / "outputs/validation.json"
    before = receipt.read_bytes()

    def edit_during_validation(*args, **kwargs):
        """Simulate an external writer after the content has been checked."""
        result = original(*args, **kwargs)
        design, _, _ = artifact_paths(artifacts, "Sbuffer")
        design.write_text(design.read_text() + "\nConcurrent edit.\n")
        return result

    monkeypatch.setattr(validation, "validate", edit_during_validation)
    with pytest.raises(ValueError, match="changed during"):
        finalize(artifacts, "Sbuffer", "DefaultConfig")
    assert receipt.read_bytes() == before


def test_report_change_after_validation_blocks_acceptance(artifacts, monkeypatch):
    """A concurrent report edit cannot become the new acceptance baseline."""
    import rtl2spec.review as review

    _, _, report = artifact_paths(artifacts, "Sbuffer")
    target = artifacts / "outputs/validation.json"
    before = target.read_bytes()
    external = b"\n# Invalid report written by another editor\n"
    original_hashes = review.acceptance_hashes
    calls = 0

    def edit_after_hash_check(*args, **kwargs):
        """Change the report just after the post-validation snapshot has been read."""
        nonlocal calls
        result = original_hashes(*args, **kwargs)
        calls += 1
        if calls == 2:
            report.write_bytes(external)
        return result

    monkeypatch.setattr(review, "acceptance_hashes", edit_after_hash_check)
    with pytest.raises(ValueError, match="changed"):
        finalize(artifacts, "Sbuffer", "DefaultConfig")
    assert report.read_bytes() == external
    assert target.read_bytes() == before


def test_report_edit_during_assembly_is_preserved(artifacts, monkeypatch):
    """An edit arriving while the acceptance block is assembled must survive publication."""
    import rtl2spec.review as review

    _, _, report = artifact_paths(artifacts, "Sbuffer")
    target = artifacts / "outputs/validation.json"
    before = target.read_bytes()
    external = report.read_bytes() + b"\nExternal report correction.\n"
    original_sub = review.re.sub
    edited = False

    def edit_during_assembly(pattern, *args, **kwargs):
        """Model an editor saving the report while its owned block is being rebuilt."""
        nonlocal edited
        result = original_sub(pattern, *args, **kwargs)
        if pattern == review.re.escape(review.ACCEPTANCE_START) + r".*?" + review.re.escape(review.ACCEPTANCE_END):
            report.write_bytes(external)
            edited = True
        return result

    monkeypatch.setattr(review.re, "sub", edit_during_assembly)
    with pytest.raises(ValueError, match="changed"):
        finalize(artifacts, "Sbuffer", "DefaultConfig")
    assert edited
    assert report.read_bytes() == external
    assert target.read_bytes() == before


@pytest.mark.parametrize("timing", ["staging", "serialization"])
@pytest.mark.parametrize("artifact", ["design", "plan", "report", "review", "evidence", "receipt", "new_receipt", "new_evidence"])
def test_finalize_rechecks_inputs_before_receipt_publication(artifacts, monkeypatch, timing, artifact):
    """Late input edits or competing receipts block publication and preserve external content."""
    import rtl2spec.review as review

    design, _, report = artifact_paths(artifacts, "Sbuffer")
    target = artifacts / "outputs/validation.json"
    if artifact == "new_receipt":
        target.unlink()
    before = target.read_bytes() if target.exists() else None
    paths = {
        "design": design,
        "plan": artifact_paths(artifacts, "Sbuffer")[1],
        "report": report,
        "review": artifacts / "outputs/semantic_review.json",
        "evidence": artifacts / "outputs/evidence/Sbuffer.sv",
        "receipt": target,
        "new_receipt": target,
        "new_evidence": artifacts / "outputs/evidence/new-file.txt",
    }
    path = paths[artifact]
    external = b"\nConcurrent external edit.\n"
    changed = False
    original_write = review.write_record
    original_dump = review.json.dump

    def edit_before_staging(destination, value, **kwargs):
        """Modify an input after all report checks but before the JSON is staged."""
        nonlocal changed
        if timing == "staging" and destination == target:
            path.write_bytes(external)
            changed = True
        return original_write(destination, value, **kwargs)

    def edit_when_serializing(value, *args, **kwargs):
        """Modify an input after the receipt has been serialized to its temporary file."""
        nonlocal changed
        result = original_dump(value, *args, **kwargs)
        if timing == "serialization" and "artifact_sha256" in value:
            path.write_bytes(external)
            changed = True
        return result

    monkeypatch.setattr(review, "write_record", edit_before_staging)
    monkeypatch.setattr(review.json, "dump", edit_when_serializing)
    with pytest.raises(ValueError, match="changed"):
        finalize(artifacts, "Sbuffer", "DefaultConfig")
    assert changed
    assert path.read_bytes() == external
    if path != target:
        assert target.read_bytes() == before


def test_new_actions_respect_resolved_write_policy(artifacts, command):
    """An internal symlink cannot redirect the action log into protected inputs."""
    log = artifacts / "outputs/logs/actions.jsonl"
    target = artifacts / "inputs/protected.txt"
    target.parent.mkdir()
    target.write_text("preserve")
    log.unlink()
    log.symlink_to(target)
    command.un_write_dirs.append("inputs")
    result = command._run("finalize", "Sbuffer")
    assert result["error_code"] == "WRITE_POLICY_DENIED"
    assert target.read_text() == "preserve"
