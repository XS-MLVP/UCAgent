"""Keep each specification-stage rule on its own artifact and rejection boundary."""

from pathlib import Path

import pytest

from toffee_ut.workspace.specifications import read_spec
from toffee_ut.workspace.paths import write_json
from toffee_ut.workspace.project_setup import inspect_inputs
from toffee_ut.workspace.source_review import source_review
from toffee_ut.checkers.project_audit import StageCheckContext


def check(project, phase):
    """Run one phase through the same context the workflow Checker uses."""
    return StageCheckContext(str(project), "ut_project", "Block", phase).check()


def design(project):
    """Read the fixture's typed design block."""
    return read_spec(Path(project) / "ut_project/docs/spec/design/Block.md", "design", "Block")


def write_design(project, contract_writer, value):
    """Replace the maintained design block for one boundary case."""
    contract_writer(Path(project) / "ut_project/docs/spec/design/Block.md", value)


def test_requirements_checks_inputs_and_nonempty_planning(project):
    """Empty files and the unfilled scaffold cannot pass, and stale inputs are reported first."""
    root = Path(project) / "ut_project"
    write_json(root / "results/input_inventory.json",
               inspect_inputs(project, "Block", documents=[], rtl_dirs=["inputs/Block.sv"], mode="derive"))
    assert check(project, "requirements")["ok"]

    path = root / "docs/spec/design/Block.md"
    path.write_text("")
    result = check(project, "requirements")
    assert not result["ok"] and result["error_code"] == "UT_REQUIREMENTS_PLAN_INCOMPLETE"

    path.write_text("# Block\n\n<!-- toffee-ut:unfilled -->\n")
    result = check(project, "requirements")
    assert not result["ok"] and "unfilled" in result["error"]

    path.write_text("# Block\n\nThis block forwards one identity and reports its residual risk explicitly.\n")
    assert check(project, "requirements")["ok"]

    (Path(project) / "inputs/Block.sv").write_text("// changed after inspection\n")
    result = check(project, "requirements")
    assert not result["ok"] and result["error_code"] == "UT_INPUT_CHANGED"


def test_dut_consumes_the_validated_contract_and_declared_bench(project, contract_writer):
    """DUT understanding depends on contracts-validated requirements, not a compiled DUT."""
    assert check(project, "dut")["ok"]
    value = design(project)
    value["requirements"] = []
    write_design(project, contract_writer, value)
    result = check(project, "dut")
    assert not result["ok"] and "至少一条 requirements" in result["error"]


def test_points_pass_before_checkpoint_design_exists(project, contract_writer):
    """Classification and the validated requirement fields suffice at the points stage."""
    value = design(project)
    del value['checkpoints']
    write_design(project, contract_writer, value)
    result = check(project, "points")
    assert result["ok"] and result["points"] == 1
    result = check(project, "checkpoints")
    assert not result["ok"] and result["error_code"] == "UT_CHECKPOINTS_INVALID"

    # Group membership can already be reviewed before the observation is defined.
    del value['requirements'][0]['observation']
    write_design(project, contract_writer, value)
    assert check(project, 'groups')['ok']
    incomplete = check(project, 'points')
    assert not incomplete['ok'] and 'observation' in incomplete['error']


def test_checkpoints_cover_every_requirement(project, contract_writer):
    """Checkpoint design is the stricter stage and must cover all requirements."""
    value = design(project)
    value["requirements"].append({**value["requirements"][0], "id": "R2"})
    value["behavior_groups"] = [{"id": "G1", "behavior": "Input identity", "source": "inputs/interface.md",
                                 "responsibility": "Block", "requirements": ["R1", "R2"]}]
    value["checkpoints"] = [{"id": "C1", "requirement": "R1", "stimulus": "Offer one input",
                             "observation": "Accepted response", "comparison": "Compare input identity"}]
    write_design(project, contract_writer, value)
    result = check(project, "checkpoints")
    assert not result["ok"] and "以下要求还没有检查点" in result["error"]

    value["checkpoints"].append({"id": "C2", "requirement": "R2", "stimulus": "Offer another input",
                                 "observation": "Accepted response", "comparison": "Compare input identity"})
    write_design(project, contract_writer, value)
    assert check(project, "checkpoints")["ok"]


def test_specification_review_reuses_mapping_only_with_documents(project, contract_writer, monkeypatch):
    """The review covers design structure alone, or design plus the current source mapping."""
    value = design(project)
    value["behavior_groups"] = [{"id": "G1", "behavior": "Input identity", "source": "inputs/interface.md",
                                 "responsibility": "Block", "requirements": ["R1"]}]
    value["checkpoints"] = [{"id": "C1", "requirement": "R1", "stimulus": "Offer one input",
                             "observation": "Accepted response", "comparison": "Compare input identity"}]
    write_design(project, contract_writer, value)
    inventory = Path(project) / "ut_project/results/input_inventory.json"

    write_json(inventory, inspect_inputs(project, "Block", documents=[], rtl_dirs=["inputs/Block.sv"], mode="derive"))
    result = check(project, "specification_review")
    assert result["ok"] and result["documents"] is False and result["mapping_reviewed"] is False

    (project / "inputs/diagram.pdf").write_bytes(b"%PDF-1.4\n")
    write_json(inventory, inspect_inputs(project, "Block", documents=["inputs/interface.md"],
                                         rtl_dirs=["inputs/Block.sv"], mode="provided"))
    result = check(project, "specification_review")
    assert not result["ok"] and result["error_code"] == "UT_LINE_MAP_INCOMPLETE"
    assert all(name in result["next_action"] for name in ("GoToStage", "functional_line_mapping_gap_analysis", "reviewed_sources"))

    source = Path(project) / "inputs/interface.md"
    contract_writer(Path(project) / "ut_project/docs/spec/verification/Block-line-map.md", {
        "kind": "line_map", "dut": "Block",
        "sources": [{"path": "inputs/interface.md",
                     "lines": [{"start": 1, "end": len(source.read_text().splitlines()), "checkpoint": "C1"}]}]})
    layout = StageCheckContext(str(project), "ut_project", "Block", "line_map").layout
    assert source_review(project, layout, "Block", "line_map", checkpoints={"C1"}, record=True)["completed"] == [
        "inputs/interface.md"]
    result = check(project, "specification_review")
    assert result["ok"] and result["documents"] is True and result["mapping_reviewed"] is True
    assert result["mapped_sources"] == 1

    write_json(inventory, inspect_inputs(project, "Block", documents=["inputs/diagram.pdf"],
                                         rtl_dirs=["inputs/Block.sv"], mode="provided"))
    assert not check(project, "line_map")["ok"]
    assert not check(project, "specification_review")["ok"]

    from subprocess import CompletedProcess
    from toffee_ut.tools import UTProject
    from ucagent.util.config import Config

    monkeypatch.setattr("toffee_ut.workspace.pdf_documents.subprocess.run",
                        lambda *a, **kw: CompletedProcess(a, 0, b"Identity\n\fOutput\n\f", b""))
    tool = UTProject(workspace=str(project), dut="Block", project="ut_project",
                     cfg=Config({"write_dirs": ["ut_project"], "runtime_options": {
                         "ut_documents": ["inputs/diagram.pdf"], "ut_rtl_dirs": ["inputs/Block.sv"]}}))
    result = tool.invoke({"action": "inspect"})
    text = result["pdf_text"]["inputs/diagram.pdf"]["text"]
    value["requirements"][0]["source"] = "inputs/diagram.pdf"
    write_design(project, contract_writer, value)
    assert not check(project, "specification_review")["ok"]
    contract_writer(project / "ut_project/docs/spec/verification/Block-line-map.md", {
        "kind": "line_map", "dut": "Block",
        "sources": [{"path": text, "lines": [{"start": 1, "end": 2, "checkpoint": "C1"}]}]})
    assert source_review(project, layout, "Block", "line_map", checkpoints={"C1"}, record=True)["completed"] == [text]
    result = check(project, "specification_review")
    assert result["ok"] and result["mapping_reviewed"] and not result["unmapped_confirmed_sources"]
    (project / text).write_text("Replaced\n")
    assert not check(project, "specification_review")["ok"]
    assert tool.invoke({"action": "inspect"})["ok"]
    assert check(project, "specification_review")["ok"]
    (project / 'inputs/diagram.pdf').write_bytes(b'%PDF-1.5\n')
    assert not check(project, 'specification_review')['ok']


def test_line_map_prioritizes_no_documents_over_design_gaps(project):
    """A discovered inventory with no applicable documents wins over missing groups or checkpoints."""
    write_json(Path(project) / "ut_project/results/input_inventory.json",
               inspect_inputs(project, "Block", documents=[], rtl_dirs=["inputs/Block.sv"], mode="derive"))
    result = check(project, "line_map")
    assert not result["ok"] and result["error_code"] == "UT_LINE_MAP_NO_DOCUMENTS"


def test_line_map_and_specification_review_require_a_discovered_inventory(project):
    """A missing inventory is a prerequisite failure, never an empty document set."""
    for phase in ("line_map", "specification_review"):
        result = check(project, phase)
        assert not result["ok"] and result["error_code"] == "UT_INPUT_INVENTORY_MISSING", phase


@pytest.mark.parametrize('citation', ['inputs/interface.md', './inputs//interface.md#identity', 'inputs/alias.md'])
def test_specification_review_links_confirmed_requirements_to_mapped_checkpoints(project, contract_writer, citation):
    """A complete line map still fails the review when no line links the confirmed requirement's checkpoint."""
    value = design(project)
    (project / 'inputs/alias.md').symlink_to('interface.md')
    value['requirements'][0]['source'] = citation
    value["behavior_groups"] = [{"id": "G1", "behavior": "Input identity", "source": "inputs/interface.md",
                                 "responsibility": "Block", "requirements": ["R1"]}]
    value["checkpoints"] = [{"id": "C1", "requirement": "R1", "stimulus": "Offer one input",
                             "observation": "Accepted response", "comparison": "Compare input identity"}]
    write_design(project, contract_writer, value)
    inventory = Path(project) / "ut_project/results/input_inventory.json"
    write_json(inventory, inspect_inputs(project, "Block", documents=["inputs/interface.md"],
                                         rtl_dirs=["inputs/Block.sv"], mode="provided"))
    source = Path(project) / "inputs/interface.md"
    line_map = Path(project) / "ut_project/docs/spec/verification/Block-line-map.md"
    contract_writer(line_map, {
        "kind": "line_map", "dut": "Block",
        "sources": [{"path": "inputs/interface.md",
                     "lines": [{"start": 1, "end": len(source.read_text().splitlines()),
                                "checkpoint": "IGNORE", "reason": "The contract text is cited by R1"}]}]})
    layout = StageCheckContext(str(project), "ut_project", "Block", "line_map").layout
    assert source_review(project, layout, "Block", "line_map", checkpoints={"C1"}, record=True)["completed"] == [
        "inputs/interface.md"]
    result = check(project, "specification_review")
    assert not result["ok"] and result["error_code"] == "UT_SPECIFICATION_REVIEW_CHECKPOINT_UNLINKED"

    contract_writer(line_map, {
        "kind": "line_map", "dut": "Block",
        "sources": [{"path": "inputs/interface.md",
                     "lines": [{"start": 1, "end": len(source.read_text().splitlines()), "checkpoint": "C1"}]}]})
    result = check(project, "specification_review")
    assert result["ok"] and result["mapping_reviewed"] is True
    assert not result['unmapped_confirmed_sources']


def test_specification_review_reports_pending_residual_scope(project, contract_writer):
    """Unconfirmed requirements, pending group sources and unmapped confirmed sources are explicit residuals."""
    value = design(project)
    value["requirements"].append({**value["requirements"][0], "id": "R2", "basis": "inferred",
                                  "next_action": "Confirm the cancellation edge with the interface owner"})
    value["behavior_groups"] = [{"id": "G1", "behavior": "Input identity",
                                 "source": "pending-owner-confirmation", "responsibility": "Block",
                                 "requirements": ["R1", "R2"]}]
    value["checkpoints"] = [
        {"id": "C1", "requirement": "R1", "stimulus": "Offer one input",
         "observation": "Accepted response", "comparison": "Compare input identity"},
        {"id": "C2", "requirement": "R2", "stimulus": "Offer an input at the pending edge",
         "observation": "Pending response", "comparison": "Pending comparison"}]
    write_design(project, contract_writer, value)
    write_json(Path(project) / "ut_project/results/input_inventory.json",
               inspect_inputs(project, "Block", documents=[], rtl_dirs=["inputs/Block.sv"], mode="derive"))
    result = check(project, "specification_review")
    assert result["ok"] and result["documents"] is False
    assert result["pending_requirement_count"] == 1
    assert result["pending_requirements"][0]["requirement"] == "R2"
    assert result["pending_group_source_count"] == 1
    assert result["pending_group_sources"][0]["group"] == "G1"
    assert result["unmapped_confirmed_source_count"] == 1
    assert result["unmapped_confirmed_sources"][0]["requirement"] == "R1"


def test_refine_requires_a_reasoned_disposition_for_every_scenario(project, contract_writer):
    """A planned matrix is not PASS, and a gap without a reason cannot complete the stage."""
    path = Path(project) / "ut_project/docs/spec/verification/Block.md"
    value = {"kind": "verification", "dut": "Block",
             "behavior_matrix": [{"id": "M1", "checkpoint": "C1", "scenario": "S1", "outcome": "normal response", "status": "gap"}],
             "scenarios": [{"id": "S1", "requirement": "R1", "stimulus": "Offer one input",
                            "expected": "Same value", "oracle": "Independent fixture contract",
                            "completion": "Compare the returned value", "status": "active"}]}
    contract_writer(path, value)
    result = check(project, "refine")
    assert not result["ok"] and "reason" in result["error"]

    value["behavior_matrix"][0]["reason"] = "The response domain is not exposed yet"
    contract_writer(path, value)
    assert check(project, "refine")["ok"]

    value["behavior_matrix"][0]["scenario"] = "unknown"
    contract_writer(path, value)
    assert not check(project, "refine")["ok"]


def test_matrix_ids_and_parentage_are_unambiguous(project, contract_writer):
    """A cell must identify exactly one scenario and CK of the same function."""
    value = design(project)
    value['behavior_groups'][0]['requirements'].append('R2')
    value['requirements'].append({**value['requirements'][0], 'id': 'R2'})
    value['checkpoints'].append({**value['checkpoints'][0], 'id': 'C2', 'requirement': 'R2'})
    write_design(project, contract_writer, value)
    path = project / 'ut_project/docs/spec/verification/Block.md'
    plan = read_spec(path, 'verification', 'Block')
    plan['scenarios'].append({**plan['scenarios'][0], 'id': 'S2', 'requirement': 'R2'})
    first, = plan['behavior_matrix']
    second = {**first, 'id': 'M2', 'scenario': 'S2', 'checkpoint': 'C2'}
    for wrong in (dict(id='M1'), dict(checkpoint='C1'), dict(checkpoint='unknown'), dict(id='')):
        contract_writer(path, {**plan, 'behavior_matrix': [first, {**second, **wrong}]})
        assert check(project, 'refine')['error_code'] == 'UT_REFINE_MATRIX_INVALID'
    contract_writer(path, {**plan, 'behavior_matrix': [first, second]})
    assert check(project, 'refine')['ok']
    value['behavior_groups'].append({**value['behavior_groups'][0], 'id': 'G2'})
    write_design(project, contract_writer, value)
    assert check(project, 'groups')['error_code'] == 'UT_BEHAVIOR_GROUPS_INVALID'


def test_static_review_does_not_need_a_scenario_plan(project, contract_writer):
    """RTL review is independent of scenario planning; only dynamic claims need WaveInfo evidence."""
    root = Path(project) / "ut_project"
    write_json(root / "results/input_inventory.json",
               inspect_inputs(project, "Block", documents=[], rtl_dirs=["inputs/Block.sv"], mode="derive"))
    review = {"kind": "static_review", "dut": "Block",
              "sources": [{"path": "inputs/Block.sv",
                           "review": "One-line fixture has no simulator logic"}], "candidates": []}
    contract_writer(root / "docs/reviews/Block-static-review.md", review)
    layout = StageCheckContext(str(project), "ut_project", "Block", "static").layout
    assert source_review(project, layout, "Block", "static", record=True)["completed"] == ["inputs/Block.sv"]

    (root / "docs/spec/verification/Block.md").write_text("# No scenario plan\n")
    assert check(project, "static")["ok"]
    assert check(project, "static_validation")["ok"]

    review["candidates"] = [{"id": "S1", "source": "inputs/Block.sv", "line": 1,
                             "hypothesis": "The output may be wrong under a legal input",
                             "status": "rtl", "evidence": "Suspicion only"}]
    contract_writer(root / "docs/reviews/Block-static-review.md", review)
    result = check(project, "static_validation")
    assert not result["ok"] and "WaveInfo" in result["error"]


def test_static_review_requires_inventoried_rtl(project):
    """A missing RTL inventory is reported instead of treated as an empty review."""
    write_json(Path(project) / "ut_project/results/input_inventory.json",
               inspect_inputs(project, "Block", documents=[], rtl_dirs=[], mode="derive"))
    result = check(project, "static")
    assert not result["ok"] and result["error_code"] == "UT_STATIC_SOURCES_MISSING"
