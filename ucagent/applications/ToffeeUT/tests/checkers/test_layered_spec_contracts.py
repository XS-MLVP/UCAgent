"""Verify full layered Design Spec / TestPlan contracts, downstream checks, ledger isolation and compatibility."""

from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from toffee import Bin, CoverGroupDef, CoverPointDef
from toffee_ut.checkers.project_audit import StageCheckContext
from toffee_ut.tools import UTBatchWrite
from toffee_ut.verification_report.rendering import render_summary
from toffee_ut.verification_report.summary import delivery_data
from toffee_ut.workspace.paths import digest, source_identity, write_json
from toffee_ut.workspace.project_setup import inspect_inputs
from toffee_ut.workspace.source_review import source_review
from toffee_ut.workspace.spec_sources import capture_source_documents, record_source_documents
from ucagent import Config


ROOT = Path(__file__).resolve().parents[2] / "src/toffee_ut"


def _check(project, phase):
    """Run one phase audit through the production context."""
    return StageCheckContext(str(project), "ut_project", "Block", phase).check()


def _write_separated_specs(project, contract_writer, design, plan):
    """Persist separated Design Spec and TestPlan blocks."""
    contract_writer(project / "ut_project/docs/spec/design/Block.md", design)
    contract_writer(project / "ut_project/docs/spec/verification/Block.md", plan)


def _review_push_source(project, contract_writer):
    """Give the synthetic push contract an actual, accepted source mapping before delivery."""
    end = len((project / 'inputs/interface.md').read_text().splitlines())
    contract_writer(project / 'ut_project/docs/spec/verification/Block-line-map.md', {
        'kind': 'line_map', 'dut': 'Block', 'sources': [{'path': 'inputs/interface.md', 'lines': [
            {'start': 1, 'end': end, 'checkpoint': 'OP-PUSH'}]}]})
    layout = StageCheckContext(str(project), 'ut_project', 'Block', 'line_map').layout
    assert source_review(project, layout, 'Block', 'line_map', record=True)['completed'] == ['inputs/interface.md']


def _complete_op(op_id="OP-PUSH", req="R1", **extra):
    """Build a valid 7-element Design Spec operation card."""
    return {
        "id": op_id, "requirement": req,
        "initiator": "upstream", "accept": "in_valid && in_ready",
        "effective": "accept && !flush", "read_at": "posedge clk",
        "effect": "cnt += 1", "visible_at": "next cycle",
        "default": "state unchanged", **extra,
    }


def _base_separated(project):
    """Build a valid separated Design Spec -> TestPlan pair referencing the fixture source."""
    design = {
        "kind": "design",
        "dut": "Block",
        "profile": {"stateful": True, "multi_cycle": False, "backpressure": True,
                    "flush_redirect": False, "same_cycle_concurrency": True, "nondeterminism": True},
        "channels": [{"id": "CH-IN", "requirement": "R1", "signals": "in_valid, in_ready, in_data",
                      "payload": "in_data", "assume": "valid payload stable under stall",
                      "guarantee": "ready handshake respected", "handshake": "in_valid && in_ready",
                      "invalid_payload": "ignored when !in_valid"}],
        "objects_state": [{"id": "ST-CNT", "kind": "state", "requirement": "R1",
                           "reset": "0", "invariant": "0 <= cnt <= 2"}],
        "operations": [_complete_op("OP-PUSH", "R1")],
        "hazards": [{"id": "HZ-RW", "requirements": ["R1"], "operations": ["OP-PUSH"],
                     "rule": "same-cycle read sees old value"}],
        "events": [{"id": "EV-PUSH", "requirement": "R1", "predicate": "in_valid && in_ready",
                    "rtl": "io_in_valid & io_in_ready", "sample_at": "posedge clk"}],
        "behavior_groups": [{"id": "FG-PUSH", "behavior": "Push operation",
                             "source": "inputs/interface.md", "responsibility": "Block",
                             "requirements": ["R1"]}],
        "requirements": [{
            "id": "R1", "statement": "Accepted push updates count",
            "precondition": "not in reset", "observation": "count after edge",
            "timing": "next cycle", "source": "inputs/interface.md",
            "basis": "confirmed", "epistemic": "requirement",
        }],
    }
    plan = {
        "kind": "verification",
        "dut": "Block",
        "checkpoints": [{
            "id": "CK-PUSH", "requirement": "R1",
            "operations": ["OP-PUSH"], "hazards": ["HZ-RW"], "events": ["EV-PUSH"],
            "stimulus": "Drive a legal push handshake", "observation": "EV-PUSH and output count",
            "comparison": "Match independent count model",
        }],
        "scenarios": [{
            "id": "S-PUSH", "requirement": "R1", "tier": "L0", "purpose": "contract",
            "operations": ["OP-PUSH"], "hazards": ["HZ-RW"],
            "stimulus": "One legal push", "expected": "Count increments by one",
            "oracle": "Independent interface model", "completion": "Check response and settle",
            "status": "active",
        }],
        "behavior_matrix": [{
            "id": "M-PUSH", "scenario": "S-PUSH", "checkpoint": "CK-PUSH",
            "operations": ["OP-PUSH"], "hazards": ["HZ-RW"],
            "outcome": "single legal push", "status": "planned",
        }],
    }
    return design, plan


def test_checkpoints_in_verification_spec_and_dual_owner_rejected(project, contract_writer):
    """New projects place checkpoints in TestPlan referencing Design Spec; dual non-empty definitions fail."""
    design, plan = _base_separated(project)
    _write_separated_specs(project, contract_writer, design, plan)
    for phase in ("dut", "groups", "points", "checkpoints", "refine"):
        result = _check(project, phase)
        assert result["ok"], (phase, result)
    assert _check(project, "checkpoints")["checkpoint_owner"] == "verification"
    assert _check(project, "points")["operations"] == 1
    assert _check(project, "refine")["tier_counts"] == {"L0": 1}

    design["checkpoints"] = []
    _write_separated_specs(project, contract_writer, design, plan)
    assert _check(project, "checkpoints")["checkpoint_owner"] == "verification"

    design["checkpoints"] = deepcopy(plan["checkpoints"])
    _write_separated_specs(project, contract_writer, design, plan)
    result = _check(project, "checkpoints")
    assert not result["ok"] and "不能同时在 design 与 verification" in result["error"]


def test_operation_card_profile_and_hazard_completeness(project, contract_writer):
    """Enforce 7-element operation cards, profile vs N/A consistency and active hazard coverage."""
    design, plan = _base_separated(project)
    # Incomplete operation card passes early grouping? Fails at points/specification_review.
    design["operations"][0].pop("default")
    _write_separated_specs(project, contract_writer, design, plan)
    assert _check(project, "groups")["ok"]
    points_res = _check(project, "points")
    assert not points_res["ok"] and "default" in points_res["error"]

    # Profile declaring stateful/flush contradicts N/A sections.
    design["operations"][0] = _complete_op("OP-PUSH", "R1")
    design["objects_state"] = "N/A"
    _write_separated_specs(project, contract_writer, design, plan)
    assert not _check(project, "points")["ok"]

    # Pure combinational module allows both N/A.
    design["profile"] = {k: False for k in design["profile"]}
    design["objects_state"] = "N/A"
    design["hazards"] = "N/A"
    plan["checkpoints"][0].pop("hazards")
    plan["scenarios"][0].pop("hazards")
    plan["behavior_matrix"][0].pop("hazards")
    _write_separated_specs(project, contract_writer, design, plan)
    assert _check(project, "points")["ok"]
    assert _check(project, "refine")["ok"]

    # Orphan active hazard fails refine; marking na with reason passes.
    design["hazards"] = [{"id": "HZ-ORPHAN", "requirements": ["R1"], "rule": "pending collision"}]
    _write_separated_specs(project, contract_writer, design, plan)
    orphan = _check(project, "refine")
    assert not orphan["ok"] and orphan["error_code"] == "UT_REFINE_HAZARDS_UNCOVERED"
    design["hazards"][0].update(status="na", reason="Not reachable in this configuration")
    _write_separated_specs(project, contract_writer, design, plan)
    assert _check(project, "refine")["ok"]


def test_cross_fc_hazard_and_related_requirement_matrix_rows(project, contract_writer):
    """Allow cross-FC matrix rows via shared hazards or related_requirements, while rejecting unrelated pairs."""
    design, plan = _base_separated(project)
    design["requirements"].append({**design["requirements"][0], "id": "R2", "statement": "Flush cancels push"})
    design["behavior_groups"][0]["requirements"].append("R2")
    design["operations"].append(_complete_op("OP-FLUSH", "R2"))
    design["hazards"].append({"id": "HZ-FLUSH", "requirements": ["R1", "R2"],
                              "operations": ["OP-PUSH", "OP-FLUSH"], "rule": "flush overrides push"})
    plan["checkpoints"].append({
        "id": "CK-FLUSH", "requirement": "R2", "hazards": ["HZ-FLUSH"],
        "stimulus": "Drive flush", "observation": "count cleared", "comparison": "count == 0",
    })
    plan["scenarios"].extend([
        {
            "id": "S-FLUSH", "requirement": "R2", "tier": "L2", "purpose": "contract",
            "stimulus": "Drive flush alone", "expected": "count cleared",
            "oracle": "Independent flush spec", "completion": "check count == 0", "status": "active",
        },
        {
            "id": "S-CROSS", "requirement": "R1", "tier": "L3", "purpose": "exploration",
            "hazards": ["HZ-FLUSH"], "stimulus": "push and flush same cycle",
            "expected": "flush wins", "oracle": "HZ-FLUSH rule", "completion": "check count", "status": "active",
        },
    ])
    plan["behavior_matrix"].append({
        "id": "M-FLUSH", "scenario": "S-FLUSH", "checkpoint": "CK-FLUSH",
        "outcome": "standalone flush", "status": "planned",
    })
    # Without shared hazard citation on matrix row -> rejected.
    plan["behavior_matrix"].append({
        "id": "M-CROSS", "scenario": "S-CROSS", "checkpoint": "CK-FLUSH",
        "outcome": "push collides with flush", "status": "planned",
    })
    _write_separated_specs(project, contract_writer, design, plan)
    assert _check(project, "refine")["error_code"] == "UT_REFINE_MATRIX_INVALID"

    # Citing shared HZ-FLUSH on matrix row -> accepted!
    plan["behavior_matrix"][-1]["hazards"] = ["HZ-FLUSH"]
    _write_separated_specs(project, contract_writer, design, plan)
    assert _check(project, "refine")["ok"]

    # related_requirements also unlocks cross-FC linking.
    plan["behavior_matrix"][-1].pop("hazards")
    plan["scenarios"][-1].pop("hazards")
    plan["checkpoints"][-1].pop("hazards")
    design["hazards"][-1].update(status="na", reason="switched to related_requirements check")
    plan["checkpoints"][-1]["related_requirements"] = ["R1"]
    _write_separated_specs(project, contract_writer, design, plan)
    assert _check(project, "refine")["ok"]


def test_design_extensions_reject_bad_links_and_unknown_profile(project, contract_writer):
    """Referencing N/A sections, unknown profile flags, bad tier/purpose or duplicate IDs fail cleanly."""
    design, plan = _base_separated(project)
    design["profile"]["imaginary_flag"] = True
    _write_separated_specs(project, contract_writer, design, plan)
    assert not _check(project, "dut")["ok"]

    design["profile"].pop("imaginary_flag")
    plan["scenarios"][0]["tier"] = "L9"
    _write_separated_specs(project, contract_writer, design, plan)
    assert not _check(project, "refine")["ok"]

    plan["scenarios"][0]["tier"] = "L3"
    plan["scenarios"][0]["purpose"] = "guess"
    _write_separated_specs(project, contract_writer, design, plan)
    assert not _check(project, "refine")["ok"]

    plan["scenarios"][0]["purpose"] = "exploration"
    design["operations"][0]["id"] = "R1"
    _write_separated_specs(project, contract_writer, design, plan)
    assert not _check(project, "dut")["ok"]


@pytest.mark.parametrize("basis,epistemic,extra,accepted", [
    ("confirmed", "requirement", {}, True),
    ("confirmed", "allowed-freedom", {"allowed_set": ["A", "B"]}, True),
    ("inferred", "allowed-freedom", {"latency_window": "1..4 cycles", "next_action": "Confirm window"}, True),
    ("inferred", "impl-fact-pending", {"next_action": "Confirm RTL observation"}, True),
    ("open", "conflict", {"sides": {"spec": "old value", "rtl": "forwarding"}, "next_action": "Resolve conflict"}, True),
    ("open", "conflict", {"next_action": "Missing sides"}, False),
    ("open", "conflict", {"sides": {"spec": "only spec"}, "next_action": "Missing rtl"}, False),
    ("open", "unknown", {"next_action": "Ask owner"}, True),
    ("inferred", "requirement", {"next_action": "Missing"}, False),
    ("confirmed", "impl-fact-pending", {}, False),
    ("confirmed", "conflict", {"sides": {"spec": "a", "rtl": "b"}}, False),
    ("inferred", "unknown", {"next_action": "Ask"}, False),
    ("confirmed", "allowed-freedom", {"allowed_set": []}, False),
])
def test_epistemic_label_and_basis_compatibility(project, contract_writer, basis, epistemic, extra, accepted):
    """Enforce consistent basis/epistemic pairs and conflict sides while preserving legacy basis values."""
    design, plan = _base_separated(project)
    design["requirements"][0].update(basis=basis, epistemic=epistemic, **extra)
    _write_separated_specs(project, contract_writer, design, plan)
    result = _check(project, "dut")
    assert result["ok"] is accepted, result


def test_static_events_api_alignment_and_hazard_coverage_checks(project, contract_writer):
    """Downstream stages consume Design Spec events, operations[].api and hazards."""
    design, plan = _base_separated(project)
    design["operations"][0]["api"] = "push_item"
    design["events"][0].pop("sample_at")
    _write_separated_specs(project, contract_writer, design, plan)
    root = project / "ut_project"
    write_json(root / "results/input_inventory.json",
               inspect_inputs(project, "Block", documents=["inputs/interface.md"],
                              rtl_dirs=["inputs/Block.sv"], mode="provided"))
    contract_writer(root / "docs/reviews/Block-static-review.md", {
        "kind": "static_review", "dut": "Block", "candidates": [],
        "sources": [{"path": "inputs/Block.sv", "review": "Inspected fixture"}]})
    layout = StageCheckContext(str(project), "ut_project", "Block", "static").layout
    source_review(project, layout, "Block", "static", record=True)
    # Missing sample_at fails static grounding check.
    bad_static = _check(project, "static")
    assert not bad_static["ok"] and bad_static["error_code"] == "UT_STATIC_EVENTS_UNGROUNDED"

    design["events"][0]["sample_at"] = "posedge clk"
    _write_separated_specs(project, contract_writer, design, plan)
    ok_static = _check(project, "static")
    assert ok_static["ok"] and ok_static["events"] == 1

    # Missing declared operation API fails api stage.
    env_file = root / "testbenches/block/env.py"
    env_file.write_text("class Env:\n    def send_other(self, v):\n        return v\n")
    bad_api = _check(project, "api")
    assert not bad_api["ok"] and bad_api["error_code"] == "UT_API_OPERATION_MISSING"
    env_file.write_text("class Env:\n    def push_item(self, v):\n        return v\n")
    ok_api = _check(project, "api")
    assert ok_api["ok"] and ok_api["operations_declared"] == 1

    # The same point may explicitly cover both the CK and its Hazard.
    cov_file = root / "testbenches/block/coverage.py"
    cov_file.write_text(
        'from toffee import Bin, CoverGroupDef, CoverPointDef\n'
        'G = CoverGroupDef("ops", (CoverPointDef("p", {"one": Bin.values(1)}, description="[CK-PUSH, HZ-RW] push"),))\n'
    )
    ok_cov = _check(project, "coverage_points")
    assert ok_cov["ok"] and ok_cov["hazards"] == 1

    # If HZ-RW is on a confirmed planned row whose CK is missing coverage, coverage_points fails.
    cov_file.write_text(
        'from toffee import Bin, CoverGroupDef, CoverPointDef\n'
        'G = CoverGroupDef("ops", (CoverPointDef("p", {"one": Bin.values(1)}, description="[CK-OTHER] push"),))\n'
    )
    bad_cov = _check(project, "coverage_points")
    assert not bad_cov["ok"] and bad_cov["error_code"] == "UT_COVERAGE_CHECKPOINTS_MISSING"
    assert bad_cov['observed']['missing_hazards'] == ['HZ-RW']


def test_allowed_freedom_non_blocking_and_spec_ledger_does_not_stale_source_after(project, contract_writer, functional_report):
    """Confirmed allowed-freedom yields PASS, and docs/reviews spec_ledger updates preserve source_after."""
    design, plan = _base_separated(project)
    design["requirements"][0].update(basis="confirmed", epistemic="allowed-freedom", latency_window="1..3 cycles")
    _write_separated_specs(project, contract_writer, design, plan)
    root = project / "ut_project"
    write_json(root / "results/input_inventory.json",
               inspect_inputs(project, "Block", documents=["inputs/interface.md"],
                              rtl_dirs=["inputs/Block.sv"], mode="provided"))
    _review_push_source(project, contract_writer)
    contract_writer(root / "docs/reviews/Block-static-review.md", {
        "kind": "static_review", "dut": "Block", "candidates": [],
        "sources": [{"path": "inputs/Block.sv", "review": "No defect in fixture"}]})
    layout = StageCheckContext(str(project), "ut_project", "Block", "static").layout
    source_review(project, layout, "Block", "static", record=True)
    (root / "testbenches/block/tests/test_contract.py").write_text(
        'def test_value(env, ut_check):\n    ut_check("M-PUSH", expected=1, actual=env.read())\n'
    )
    dut_init = root / "dut/Block/__init__.py"
    dut_init.parent.mkdir(parents=True, exist_ok=True)
    dut_init.write_text("# dut\n")
    native = root / "results/r1/native/coverage.dat"
    native.parent.mkdir(parents=True, exist_ok=True)
    native.write_bytes(b"# SystemC::Coverage-3\n")
    grp = CoverGroupDef("ops", (CoverPointDef("p", {"one": Bin.values(1)}, description="[CK-PUSH, HZ-RW]"),)).instantiate(
        "ops.p", capture=False)
    grp.sample({"p": 1})
    cov = root / "results/r1/functional-coverage.json"
    write_json(cov, functional_report([grp]))
    before_identity = source_identity(root, project)

    # Write dynamic spec_ledger under docs/reviews/ via UTBatchWrite -> source_after stays identical!
    writer = UTBatchWrite(workspace=str(project), project="ut_project", dut="Block",
                          cfg=Config({"write_dirs": ["ut_project"], "un_write_dirs": [], "runtime_options": {}}))
    req = {"kind": "spec_ledger", "updates": [{"section": "entries", "items": [
        {"id": "R1", "status": "allowed-freedom", "evidence": "results/r1",
         "note": "Verified within 1..3 cycle window"},
    ]}]}
    prev = writer.invoke(req)
    assert prev["ok"], prev
    applied = writer.invoke({**req, "action": "apply", "expected_sha256": prev["current_sha256"]})
    assert applied["ok"] and applied["path"].endswith("docs/reviews/Block-spec-ledger.md")
    assert source_identity(root, project) == before_identity

    node = "testbenches/block/tests/test_contract.py::test_value"
    case = {"phases": {ph: {"outcome": "passed", "duration": 0.01, "wasxfail": None}
                       for ph in ("setup", "call", "teardown")},
            "status": "PASS", "selftest": False, "roles": ["api"], "declared_native_seed": 17,
            "scenarios": ["S-PUSH"], "native_duts": [{"class": "DUTBlock", "source": str(dut_init)}],
            "waveforms": [], "waveform_errors": []}
    case["phases"]["call"]["comparisons"] = {"M-PUSH": "PASS"}
    case["phases"]["call"]["contract_checks"] = {"ST-CNT": "PASS", "CH-IN:guarantee": "PASS"}
    fake_rt = {"python": "test", "toffee_version": "2.5.0", "xcomm_version": "test"}
    record = {"dut": "Block", "run": "results/r1", "full_selection": True, "seed": 17,
              "schema_version": 3, "line_coverage_required": False, "order": 1,
              "runtime": fake_rt, "selection": {"targets": ["testbenches/block/tests"], "keyword": "", "markers": ""},
              "returncode": 0, "source_after": before_identity, "files": {}}
    cases = {"cases": {node: case}}
    manifest = {"functional_groups": 1, "artifacts": [
        {"kind": "native", "path": str(native), "sha256": digest(native),
         "build": {"name": "DUTBlock", "build_id": "b1", "files": {str(dut_init): digest(dut_init)}}},
        {"kind": "functional", "path": str(cov), "sha256": digest(cov)}]}
    for fname, payload in (("cases.json", cases), ("manifest.json", manifest), ("receipt.json", record)):
        write_json(root / "results/r1" / fname, payload)
    checked = {"record": record, "cases": cases, "manifest": manifest}
    with patch("toffee_ut.simulation.pytest_runner.runtime_info", return_value=fake_rt), \
         patch("toffee_ut.verification_report.summary.current_run", return_value=checked):
        data = delivery_data(project, "Block", "ut_project")
    assert data["unconfirmed_requirements"] == []
    assert data["allowed_freedom_requirements"] == ["R1"]
    assert data["status"] == "PASS", data
    rendered = render_summary(data)
    for snippet in ("allowed-freedom", "不阻塞", "语义状态与核验台账", "分层测试矩阵",
                    "Block-spec-ledger.md", "OP-PUSH", "HZ-RW", "不变量与通道契约检查", "ST-CNT", "CH-IN:guarantee"):
        assert snippet in rendered, snippet


def test_contract_checks_block_missing_invariant_or_guarantee_but_not_missing_assume(
        project, contract_writer, checked_evidence, functional_report):
    """Standing ST-* invariants and CH-*:guarantee are required when declared; missing assume stays advisory."""
    design, plan = _base_separated(project)
    _write_separated_specs(project, contract_writer, design, plan)
    root = project / "ut_project"
    write_json(root / "results/input_inventory.json",
               inspect_inputs(project, "Block", documents=["inputs/interface.md"],
                              rtl_dirs=["inputs/Block.sv"], mode="provided"))
    _review_push_source(project, contract_writer)
    contract_writer(root / "docs/reviews/Block-static-review.md", {
        "kind": "static_review", "dut": "Block", "candidates": [],
        "sources": [{"path": "inputs/Block.sv", "review": "No defect"}]})
    source_review(project, StageCheckContext(str(project), "ut_project", "Block", "static").layout,
                  "Block", "static", record=True)
    case, = checked_evidence["cases"]["cases"].values()
    case["scenarios"] = ["S-PUSH"]
    case["phases"]["call"]["comparisons"] = {"M-PUSH": "PASS"}
    func_art, = (a for a in checked_evidence["manifest"]["artifacts"] if a["kind"] == "functional")
    grp = CoverGroupDef("ops", (CoverPointDef("p", {"one": Bin.values(1)}, description="[CK-PUSH, HZ-RW]"),)).instantiate(
        "ops.p", capture=False)
    grp.sample({"p": 1})
    write_json(func_art["path"], functional_report([grp]))
    func_art["sha256"] = digest(func_art["path"])
    checked_evidence["record"]["source_after"] = source_identity(root, project)
    for fname, payload in (("cases.json", checked_evidence["cases"]),
                           ("manifest.json", checked_evidence["manifest"]),
                           ("receipt.json", checked_evidence["record"])):
        write_json(root / checked_evidence["record"]["run"] / fname, payload)

    # Missing ST-CNT and CH-IN:guarantee -> INCOMPLETE & comprehensive blocked.
    data = delivery_data(project, "Block", "ut_project")
    assert data["status"] == "INCOMPLETE"
    assert {g["id"] for g in data["contract_check_gaps"]} == {"ST-CNT", "CH-IN:guarantee"}
    assert _check(project, "comprehensive")["error_code"] == "UT_DELIVERY_CONTRACT_CHECK_GAP"

    # Passing ST-CNT and CH-IN:guarantee while omitting CH-IN:assume -> PASS!
    case["phases"]["call"]["contract_checks"] = {"ST-CNT": "PASS", "CH-IN:guarantee": "PASS"}
    write_json(root / checked_evidence["record"]["run"] / "cases.json", checked_evidence["cases"])
    data = delivery_data(project, "Block", "ut_project")
    assert data["contract_check_gaps"] == []
    assert data["contract_checks"]["CH-IN:assume"]["status"] == "MISSING"
    assert data["status"] == "PASS", data


def test_group_level_random_strategies_and_override_and_conflict(project, contract_writer, checked_evidence):
    """Group strategies by tier/operation/hazard work, allow scenario overrides and reject conflicts."""
    design, plan = _base_separated(project)
    design["operations"].append(_complete_op("OP-POP", "R1"))
    plan["scenarios"].append({
        "id": "S-POP", "requirement": "R1", "tier": "L3", "purpose": "contract",
        "operations": ["OP-POP"], "hazards": ["HZ-RW"],
        "stimulus": "Random pop/push", "expected": "Consistent count",
        "oracle": "Independent model", "completion": "Check count", "status": "active",
    })
    plan["behavior_matrix"].append({
        "id": "M-POP", "scenario": "S-POP", "checkpoint": "CK-PUSH",
        "operations": ["OP-POP"], "hazards": ["HZ-RW"],
        "outcome": "random pop/push", "status": "planned",
    })
    _write_separated_specs(project, contract_writer, design, plan)
    root = project / "ut_project"
    write_json(root / "results/input_inventory.json",
               inspect_inputs(project, "Block", documents=["inputs/interface.md"],
                              rtl_dirs=["inputs/Block.sv"], mode="provided"))
    node = next(iter(checked_evidence["cases"]["cases"]))
    case = checked_evidence["cases"]["cases"][node]
    case.update(scenarios=["S-POP"], roles=["random"], declared_native_seed=checked_evidence["record"]["seed"])
    checked_evidence["record"]["source_after"] = source_identity(root, project)
    for fname, payload in (("cases.json", checked_evidence["cases"]),
                           ("manifest.json", checked_evidence["manifest"]),
                           ("receipt.json", checked_evidence["record"])):
        write_json(root / checked_evidence["record"]["run"] / fname, payload)
    review_path = root / "docs/reviews/Block-stage-evidence.md"

    # Tier L0 exempted in one row + hazard HZ-RW tested by S-POP random node -> PASS!
    contract_writer(review_path, {"kind": "stage_evidence", "dut": "Block", "reviews": {"random": {
        "source": "inputs/interface.md", "observation": "Grouped random coverage", "next_action": "None",
        "strategies": [
            {"tier": "L0", "status": "not-applicable", "reason": "Exhaustive single-op unit tests"},
            {"hazard": "HZ-RW", "status": "tested", "nodeid": node},
        ]}}})
    # S-PUSH is in both tier=L0 and hazard=HZ-RW -> conflict without explicit scenario override!
    conflict = _check(project, "random")
    assert not conflict["ok"] and conflict["error_code"] == "UT_RANDOM_STRATEGY_CONFLICT"

    # Explicit scenario override resolves the conflict cleanly!
    contract_writer(review_path, {"kind": "stage_evidence", "dut": "Block", "reviews": {"random": {
        "source": "inputs/interface.md", "observation": "Grouped random coverage", "next_action": "None",
        "strategies": [
            {"tier": "L0", "status": "not-applicable", "reason": "Exhaustive single-op unit tests"},
            {"operation": "OP-POP", "status": "tested", "nodeid": node},
        ]}}})
    ok = _check(project, "random")
    assert ok["ok"], ok

    # Group strategy with tested node that does NOT cover any scenario in the group fails.
    contract_writer(review_path, {"kind": "stage_evidence", "dut": "Block", "reviews": {"random": {
        "source": "inputs/interface.md", "observation": "Wrong group node", "next_action": "Fix",
        "strategies": [
            {"operation": "OP-PUSH", "status": "tested", "nodeid": node},
            {"operation": "OP-POP", "status": "tested", "nodeid": node},
        ]}}})
    assert _check(project, "random")["error_code"] == "UT_RANDOM_EVIDENCE_INVALID"

    # Explicit override resolves two disagreeing groups.
    contract_writer(review_path, {"kind": "stage_evidence", "dut": "Block", "reviews": {"random": {
        "source": "inputs/interface.md", "observation": "Override conflict", "next_action": "None",
        "strategies": [
            {"tier": "L0", "status": "not-applicable", "reason": "Exhaustive L0"},
            {"hazard": "HZ-RW", "status": "tested", "nodeid": node},
            {"scenario": "S-PUSH", "status": "not-applicable", "reason": "Single push is deterministic"},
        ]}}})
    assert _check(project, "random")["ok"]

    # UTBatchWrite supports polymorphic selectors for random strategies.
    writer = UTBatchWrite(workspace=str(project), project="ut_project", dut="Block",
                          cfg=Config({"write_dirs": ["ut_project"], "un_write_dirs": [], "runtime_options": {}}))
    req = {"kind": "stage_evidence", "updates": [{"section": "reviews.random.strategies", "items": [
        {"tier": "L0", "status": "not-applicable", "reason": "Updated L0 reason"},
    ]}]}
    prev = writer.invoke(req)
    assert prev["ok"] and prev["updates"] == {"added": 0, "updated": 1, "unchanged": 0}, prev


def test_ut_contract_check_fixture_records_pass_and_fail(tmp_path):
    """The ut_contract_check fixture records PASS and FAIL in call.contract_checks."""
    import json
    import os
    import subprocess
    import sys

    test_file = tmp_path / "test_contract_hook.py"
    test_file.write_text(
        "def test_ok(ut_contract_check):\n"
        "    observed = int('2')\n"
        "    ut_contract_check('ST-CNT', condition=0 <= observed <= 4)\n"
        "    ut_contract_check('CH-IN:guarantee', condition=observed == 2)\n\n"
        "def test_bad(ut_contract_check):\n"
        "    ut_contract_check('ST-CNT', condition=False, message='overflow')\n",
        encoding="utf-8",
    )
    cases = tmp_path / "cases.json"
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT.parent), str(ROOT.parents[3]), env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "toffee_ut.pytest_plugin",
         f"--toffee-ut-cases={cases}", str(test_file)],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    data = json.loads(cases.read_text(encoding="utf-8"))["cases"]
    ok_key = next(k for k in data if k.endswith("::test_ok"))
    bad_key = next(k for k in data if k.endswith("::test_bad"))
    assert data[ok_key]["phases"]["call"]["contract_checks"] == {"ST-CNT": "PASS", "CH-IN:guarantee": "PASS"}
    assert data[bad_key]["phases"]["call"]["contract_checks"] == {"ST-CNT": "FAIL"}


def test_line_map_accepts_design_anchors_and_blocks_pending_label_escalation(project, contract_writer):
    """Lines may map to FC or OP anchors directly; pending/conflict source lines cannot become confirmed."""
    source = project / "inputs/interface.md"
    source.write_text(
        "标签说明：[设计要求] / [实现事实-待确认] / [明确允许的自由] / [冲突/未知]\n"
        "- OP-PUSH [设计要求]: accepted push increments count\n"
        "- OP-REDIR [实现事实-待确认]: flush beats push\n"
    )
    design, plan = _base_separated(project)
    _write_separated_specs(project, contract_writer, design, plan)
    inventory = project / "ut_project/results/input_inventory.json"
    write_json(inventory, inspect_inputs(project, "Block", documents=["inputs/interface.md"],
                                         rtl_dirs=["inputs/Block.sv"], mode="provided"))
    record_source_documents(project, "Block", "ut_project",
                            capture_source_documents(project, "Block", "ut_project"))
    line_map_path = project / "ut_project/docs/spec/verification/Block-line-map.md"
    contract_writer(line_map_path, {
        "kind": "line_map", "dut": "Block",
        "sources": [{"path": "inputs/interface.md", "lines": [
            {"start": 1, "end": 1, "checkpoint": "R1"},
            {"start": 2, "end": 2, "checkpoint": "OP-PUSH"},
            {"start": 3, "end": 3, "checkpoint": "IGNORE", "reason": "Pending RTL fact, not confirmed"},
        ]}],
    })
    layout = StageCheckContext(str(project), "ut_project", "Block", "line_map").layout
    assert source_review(project, layout, "Block", "line_map", record=True)["completed"] == ["inputs/interface.md"]
    review_res = _check(project, "specification_review")
    assert review_res["ok"] and review_res["ledger"]["requirement"] == 1
    assert review_res["recommendations"]

    contract_writer(line_map_path, {
        "kind": "line_map", "dut": "Block",
        "sources": [{"path": "inputs/interface.md", "lines": [
            {"start": 1, "end": 2, "checkpoint": "OP-PUSH"},
            {"start": 3, "end": 3, "checkpoint": "R1"},
        ]}],
    })
    result = _check(project, "specification_review")
    assert not result["ok"] and result["error_code"] == "UT_SPECIFICATION_BASIS_ESCALATION"


def test_templates_and_batch_writer_support_separated_specs(project):
    """Rendered templates separate Design Spec and TestPlan; UTBatchWrite supports new collections."""
    env = Environment(loader=FileSystemLoader(ROOT / "templates/project"), undefined=StrictUndefined,
                      keep_trailing_newline=True, autoescape=False)
    design_doc = env.get_template("docs/spec/design/{{DUT}}.md.j2").render(DUT="FTQ")
    plan_doc = env.get_template("docs/spec/verification/{{DUT}}.md.j2").render(DUT="FTQ")
    for heading in ("1. 边界与上下文", "2. 接口契约", "3. 对象与状态", "4. 业务操作",
                    "5. 并发与例外矩阵", "6. 可观测事件与映射", "7. 语义状态与核验台账"):
        assert heading in design_doc
    assert "checkpoints:" not in design_doc.split("```yaml", 1)[1].split("```", 1)[0]
    assert "checkpoints: []" in plan_doc
    assert "L0" in plan_doc and "L3" in plan_doc

    writer = UTBatchWrite(workspace=str(project), project="ut_project", dut="Block",
                          cfg=Config({"write_dirs": ["ut_project"], "un_write_dirs": [], "runtime_options": {}}))
    for kind, section, item in (
        ("design", "operations", _complete_op("OP-1", "R1")),
        ("verification", "checkpoints", {"id": "CK-1", "requirement": "R1",
                                         "stimulus": "s", "observation": "o", "comparison": "c"}),
        ("spec_ledger", "entries", {"id": "R1", "status": "still-pending", "note": "awaiting reply"}),
    ):
        req = {"kind": kind, "updates": [{"section": section, "items": [item]}]}
        preview = writer.invoke(req)
        assert preview["ok"], preview
        applied = writer.invoke({**req, "action": "apply", "expected_sha256": preview["current_sha256"]})
        assert applied["ok"], applied


def test_workflow_preserves_all_stage_ids_and_order():
    """Refactor must preserve all 21 top-level and nested stage identifiers in order."""
    data = yaml.safe_load((ROOT / "workflows/ut.yaml").read_text(encoding="utf-8"))

    def names(stages):
        return [(s["name"], names(s["stage"]) if "stage" in s else []) for s in stages]

    assert names(data["stage"]) == [
        ("requirement_analysis_and_planning", []),
        ("dut_function_understanding", []),
        ("functional_specification_analysis", [
            ("dut_function_grouping", []),
            ("function_point_definition", []),
            ("check_point_design", []),
            ("functional_source_review", [
                ("functional_line_mapping_gap_analysis", []),
                ("functional_specification_review", []),
            ]),
        ]),
        ("functional_specification_refine", []),
        ("static_bug_analysis", []),
        ("dut_wrapper_implementation", [
            ("dut_creation_implementation", []),
            ("pytest_fixture_dut_implementation", []),
        ]),
        ("coverage_model_implementation", [
            ("coverage_group_creation", []),
            ("coverage_point_implementation", [
                ("implemente_function_checks_in_batch", []),
            ]),
        ]),
        ("test_environment_implementation", [
            ("human_check_env_specification", []),
            ("bundle_wrapper_design", []),
            ("mock_design_and_implementation", []),
            ("mock_fixture_implementation", []),
            ("mock_functional_test", [
                ("test_mock_components_in_batch", []),
            ]),
            ("env_fixture_implementation", []),
            ("evaluate_env_fixture", []),
            ("human_check_env_implementation", []),
        ]),
        ("basic_api_implementation", []),
        ("reference_model_implementation", []),
        ("reference_model_fixture_imp", []),
        ("basic_api_functional_test", []),
        ("create_test_case_templates", []),
        ("comprehensive_verification_and_bug_analysis", [
            ("test_case_implementation_in_batch", []),
        ]),
        ("refine_test_cases_based_on_functional_points", []),
        ("static_bug_validation", []),
        ("generate_random_test_cases", []),
        ("line_coverage_analysis_and_improvement", []),
        ("verification_review_and_summary", []),
        ("record_and_report_bugs", []),
        ("follow_up_failed_cases", []),
    ]


def test_refine_reports_unlinked_operations_without_blocking(project, contract_writer):
    """Unreferenced Design Spec operations surface a non-blocking refine hint until linked on matrix rows."""
    design, plan = _base_separated(project)
    design["operations"].append(_complete_op("OP-POP", "R1"))
    plan["behavior_matrix"][0].pop("operations")
    _write_separated_specs(project, contract_writer, design, plan)
    unlinked = _check(project, "refine")
    assert unlinked["ok"], unlinked
    assert unlinked["operations"] == 2
    assert unlinked["unlinked_operations"] == ["OP-POP", "OP-PUSH"]
    assert unlinked.get("recommendations")

    plan["behavior_matrix"][0]["operations"] = ["OP-PUSH", "OP-POP"]
    _write_separated_specs(project, contract_writer, design, plan)
    linked = _check(project, "refine")
    assert linked["ok"], linked
    assert linked["operations"] == 2
    assert "unlinked_operations" not in linked
    assert "recommendations" not in linked


def test_confirmed_requirement_with_sides_stays_confirmed(project, contract_writer):
    """Normative spec constraints violated by RTL may stay confirmed/requirement while recording sides."""
    design, plan = _base_separated(project)
    design["requirements"][0]["sides"] = {"spec": "table defines active-low", "rtl": "implements active-high"}
    _write_separated_specs(project, contract_writer, design, plan)
    result = _check(project, "dut")
    assert result["ok"], result
    assert _check(project, "points")["ok"]
    # Conflict epistemic still requires basis=open.
    design["requirements"][0]["epistemic"] = "conflict"
    _write_separated_specs(project, contract_writer, design, plan)
    assert not _check(project, "dut")["ok"]


def test_deadlock_and_bypass_guards_d1_d2_b1_b4(project, contract_writer, checked_evidence):
    """Cover D1/D2/B1/B2/B3/B4 hardening, triage blocking-first ordering and early contract check hints."""
    from toffee_ut.checkers.rules.execution import _missing_contract_check_hint
    from toffee_ut.workspace.specifications import contract_check_targets, matrix_cells

    # B3: confirmed allowed-freedom requires allowed_set or latency_window.
    design, plan = _base_separated(project)
    design["requirements"][0].update(basis="confirmed", epistemic="allowed-freedom")
    _write_separated_specs(project, contract_writer, design, plan)
    assert not _check(project, "dut")["ok"]

    # B2: strict_profile rejects omitted or empty objects_state/hazards when profile flags are true.
    design, plan = _base_separated(project)
    design["objects_state"] = []
    _write_separated_specs(project, contract_writer, design, plan)
    assert not _check(project, "points")["ok"]
    design["objects_state"] = _base_separated(project)[0]["objects_state"]
    design.pop("hazards")
    plan["checkpoints"][0].pop("hazards")
    plan["scenarios"][0].pop("hazards")
    plan["behavior_matrix"][0].pop("hazards")
    _write_separated_specs(project, contract_writer, design, plan)
    assert not _check(project, "points")["ok"]

    # B1: active hazard attached only to a deferred scenario or na matrix row fails refine.
    design, plan = _base_separated(project)
    design["requirements"].append({**design["requirements"][0], "id": "R2", "statement": "Deferred op"})
    design["behavior_groups"][0]["requirements"].append("R2")
    design["hazards"].append({"id": "HZ-HIDDEN", "requirements": ["R2"], "rule": "hidden hazard"})
    plan["checkpoints"].append({
        "id": "CK-DEF", "requirement": "R2", "hazards": ["HZ-HIDDEN"],
        "stimulus": "N/A", "observation": "N/A", "comparison": "N/A",
    })
    plan["scenarios"].append({
        "id": "S-DEF", "requirement": "R2", "hazards": ["HZ-HIDDEN"],
        "stimulus": "N/A", "expected": "N/A", "oracle": "N/A", "completion": "N/A",
        "status": "deferred", "reason": "Deferred for now",
    })
    plan["behavior_matrix"].append({
        "id": "M-DEF", "scenario": "S-DEF", "checkpoint": "CK-DEF",
        "hazards": ["HZ-HIDDEN"], "outcome": "deferred", "status": "na", "reason": "Deferred",
    })
    _write_separated_specs(project, contract_writer, design, plan)
    assert _check(project, "refine")["error_code"] == "UT_REFINE_HAZARDS_UNCOVERED"

    # B4: excluded na hazard cannot unlock cross-FC matrix rows.
    design["hazards"][-1].update(status="na", reason="Excluded")
    plan["behavior_matrix"].append({
        "id": "M-BYPASS", "scenario": "S-PUSH", "checkpoint": "CK-DEF",
        "hazards": ["HZ-HIDDEN"], "outcome": "cross via na hazard", "status": "planned",
    })
    _write_separated_specs(project, contract_writer, design, plan)
    assert _check(project, "refine")["error_code"] == "UT_REFINE_MATRIX_INVALID"

    # D1: contract_check_targets marks invariants/guarantees on deferred requirements as non-required.
    plan["behavior_matrix"].pop()
    design["objects_state"].append({"id": "ST-DEF", "kind": "state", "requirement": "R2", "invariant": "x == 0"})
    design["channels"].append({"id": "CH-DEF", "requirement": "R2", "guarantee": "y == 0"})
    _write_separated_specs(project, contract_writer, design, plan)
    root = project / "ut_project"
    reqs = {r["id"]: r for r in design["requirements"]}
    cells = matrix_cells(root, "Block", {s["id"]: s for s in plan["scenarios"]}, design, plan=plan)
    targets = contract_check_targets(design, requirements=reqs, matrix=cells)
    assert targets["ST-CNT"]["required"] is True
    assert targets["CH-IN:guarantee"]["required"] is True
    assert targets["ST-DEF"]["required"] is False
    assert targets["CH-DEF:guarantee"]["required"] is False

    # D2: random operation/hazard selectors match behavior_matrix links even when absent from scenarios.
    design, plan = _base_separated(project)
    plan["scenarios"][0].pop("operations")
    plan["scenarios"][0].pop("hazards")
    _write_separated_specs(project, contract_writer, design, plan)
    write_json(root / "results/input_inventory.json",
               inspect_inputs(project, "Block", documents=["inputs/interface.md"],
                              rtl_dirs=["inputs/Block.sv"], mode="provided"))
    node = next(iter(checked_evidence["cases"]["cases"]))
    case = checked_evidence["cases"]["cases"][node]
    case.update(scenarios=["S-PUSH"], roles=["random"], declared_native_seed=checked_evidence["record"]["seed"])
    checked_evidence["record"]["source_after"] = source_identity(root, project)
    for fname, payload in (("cases.json", checked_evidence["cases"]),
                           ("manifest.json", checked_evidence["manifest"]),
                           ("receipt.json", checked_evidence["record"])):
        write_json(root / checked_evidence["record"]["run"] / fname, payload)
    contract_writer(root / "docs/reviews/Block-stage-evidence.md", {
        "kind": "stage_evidence", "dut": "Block",
        "reviews": {"random": {
            "source": "inputs/interface.md", "observation": "Covered via matrix op link",
            "next_action": "Keep fixed seed",
            "strategies": [{"operation": "OP-PUSH", "status": "tested", "nodeid": node}],
        }},
    })
    assert _check(project, "random")["ok"]

    # Early non-blocking hint ignores selftest contract_checks and flags missing functional coverage.
    ctx = StageCheckContext(str(project), "ut_project", "Block", "api_tests")
    selftest_case = {"selftest": True, "phases": {"call": {"contract_checks": {"ST-CNT": "PASS", "CH-IN:guarantee": "PASS"}}}}
    hint_missing = _missing_contract_check_hint(ctx, [(checked_evidence, selftest_case)])
    assert hint_missing["missing_contract_checks"] == ["CH-IN:guarantee", "ST-CNT"]
    func_case = {"selftest": False, "phases": {"call": {"contract_checks": {"ST-CNT": "PASS", "CH-IN:guarantee": "PASS"}}}}
    assert _missing_contract_check_hint(ctx, [(checked_evidence, func_case)]) == {}


def test_triage_sorts_blocking_contract_check_gaps_before_fail_and_allows_triaged_fail(
        project, contract_writer, checked_evidence, functional_report):
    """Non-FAIL contract check gaps sort ahead of FAILs, and a triaged FAIL does not deadlock delivery."""
    from toffee_ut.checkers.rules import delivery

    # First verify triaged FAIL on ut_contract_check passes comprehensive().
    design, plan = _base_separated(project)
    _write_separated_specs(project, contract_writer, design, plan)
    root = project / "ut_project"
    write_json(root / "results/input_inventory.json",
               inspect_inputs(project, "Block", documents=["inputs/interface.md"],
                              rtl_dirs=["inputs/Block.sv"], mode="provided"))
    node = next(iter(checked_evidence["cases"]["cases"]))
    case = checked_evidence["cases"]["cases"][node]
    case.update(status="FAIL", scenarios=["S-PUSH"])
    case["phases"]["call"]["outcome"] = "failed"
    case["phases"]["call"]["comparisons"] = {"M-PUSH": "PASS"}
    case["phases"]["call"]["contract_checks"] = {"ST-CNT": "FAIL", "CH-IN:guarantee": "PASS"}
    func_art, = (a for a in checked_evidence["manifest"]["artifacts"] if a["kind"] == "functional")
    grp = CoverGroupDef("ops", (CoverPointDef("p", {"one": Bin.values(1)}, description="[CK-PUSH, HZ-RW]"),)).instantiate(
        "ops.p", capture=False)
    grp.sample({"p": 1})
    write_json(func_art["path"], functional_report([grp]))
    func_art["sha256"] = digest(func_art["path"])
    checked_evidence["record"]["source_after"] = source_identity(root, project)
    for fname, payload in (("cases.json", checked_evidence["cases"]),
                           ("manifest.json", checked_evidence["manifest"]),
                           ("receipt.json", checked_evidence["record"])):
        write_json(root / checked_evidence["record"]["run"] / fname, payload)
    ctx = StageCheckContext(str(project), "ut_project", "Block", "comprehensive")
    # Simulate already-triaged delivery data with 12 FAILs ahead of 1 MISSING gap.
    fake_data = {
        "run": "results/r1", "status": "FAIL", "tests": {"FAIL": 12},
        "checkpoints_for_review": [], "failing_nodes": [node], "issues": [{"id": "BUG-01"}],
        "matrix_gaps": [], "targeted_conflicts": [], "unclassified_failures": [], "issue_problems": [],
        "full_selection": True, "missing_scenarios": [], "unregistered_cases": [],
        "contract_check_gaps": (
            [{"id": f"CH-{i:02d}:guarantee", "kind": "guarantee", "status": "FAIL"} for i in range(12)]
            + [{"id": "ST-ZZ", "kind": "invariant", "status": "MISSING"}]
        ),
    }
    with patch.object(delivery, "_delivery", return_value=fake_data), \
         patch.object(StageCheckContext, "audit", return_value={"ok": True}):
        triaged = delivery.triage(StageCheckContext(str(project), "ut_project", "Block", "triage"))
    assert triaged["ok"] and triaged["contract_check_gaps"][0] == {"id": "ST-ZZ", "kind": "invariant", "status": "MISSING"}
    assert delivery._contract_check_failure(ctx, triaged) is not None
    # When all gaps are FAIL (already triaged), _contract_check_failure returns None.
    assert delivery._contract_check_failure(ctx, {
        "run": "results/r1",
        "contract_check_gaps": [{"id": "ST-CNT", "kind": "invariant", "status": "FAIL"}],
    }) is None


def test_coupled_interaction_matrix_from_touches_and_states(project, contract_writer):
    """Derive op x op (shared touches) and op @ state.phase candidates and enforce explicit disposition."""
    design, plan = _base_separated(project)
    design["objects_state"][0]["states"] = ["empty", "full"]
    design["objects_state"].append({"id": "ST-OTHER", "kind": "state", "requirement": "R1", "states": ["idle"]})
    design["operations"][0]["touches"] = ["ST-CNT"]
    design["operations"].append(_complete_op("OP-POP", "R1", touches=["ST-CNT"]))
    design["operations"].append(_complete_op("OP-ORTHO", "R1", touches=["ST-OTHER"]))
    _write_separated_specs(project, contract_writer, design, plan)

    pts = _check(project, "points")
    assert pts["ok"], pts
    # Only OP-POP and OP-PUSH share ST-CNT; OP-ORTHO stays uncoupled from both!
    assert pts["interaction_candidates"] == [
        "OP-POP x OP-PUSH",
        "OP-ORTHO @ ST-OTHER.idle",
        "OP-POP @ ST-CNT.empty",
        "OP-POP @ ST-CNT.full",
        "OP-PUSH @ ST-CNT.empty",
        "OP-PUSH @ ST-CNT.full",
    ]
    # Missing dispositions fail refine with UT_REFINE_INTERACTIONS_UNCOVERED.
    bad = _check(project, "refine")
    assert not bad["ok"] and bad["error_code"] == "UT_REFINE_INTERACTIONS_UNCOVERED"

    # Typo / reversed pair fails with UT_REFINE_INTERACTIONS_INVALID.
    design["hazards"][0]["interactions"] = ["OP-PUSH x OP-POP"]
    _write_separated_specs(project, contract_writer, design, plan)
    typo = _check(project, "refine")
    assert not typo["ok"] and typo["error_code"] == "UT_REFINE_INTERACTIONS_INVALID"

    # Disposing via grouped active hazard (on planned M-PUSH) + grouped na hazard passes refine.
    design["hazards"][0]["interactions"] = [
        "OP-POP x OP-PUSH",
        "OP-POP @ ST-CNT.full",
        "OP-PUSH @ ST-CNT.empty",
        "OP-PUSH @ ST-CNT.full",
    ]
    design["hazards"].append({
        "id": "HZ-UNREACH", "status": "na", "reason": "Pop on empty prevented; ortho idle has no conflict",
        "interactions": ["OP-POP @ ST-CNT.empty", "OP-ORTHO @ ST-OTHER.idle"],
    })
    _write_separated_specs(project, contract_writer, design, plan)
    ok = _check(project, "refine")
    assert ok["ok"] and ok["interactions"] == 6

    # Invalid touches / duplicate states rejected at dut.
    design["operations"][0]["touches"] = ["ST-MISSING"]
    _write_separated_specs(project, contract_writer, design, plan)
    assert not _check(project, "dut")["ok"]
    design["operations"][0]["touches"] = ["ST-CNT"]
    design["objects_state"][0]["states"] = ["empty", "empty"]
    _write_separated_specs(project, contract_writer, design, plan)
    assert not _check(project, "dut")["ok"]


def test_bug_grouping_hints_non_blocking_for_coarse_bug_ids(project, contract_writer):
    """Warn (without blocking) when one open BUG ID merges distinct ops/scenarios/requirements."""
    from unittest.mock import patch
    from toffee_ut.checkers.project_audit import StageCheckContext
    from toffee_ut.checkers.rules import delivery

    design, plan = _base_separated(project)
    design["operations"].append(_complete_op("OP-POP", "R1"))
    plan["scenarios"][0]["operations"] = ["OP-PUSH"]
    plan["scenarios"].append({
        "id": "S-POP", "requirement": "R1", "operations": ["OP-POP"],
        "stimulus": "pop item", "expected": "item", "oracle": "inputs/spec.md#r1",
        "completion": "one pop", "status": "active",
    })
    plan["behavior_matrix"].append({
        "id": "M-POP", "scenario": "S-POP", "checkpoint": "CK-PUSH",
        "outcome": "pop ok", "status": "planned",
    })
    _write_separated_specs(project, contract_writer, design, plan)

    base_data = {
        "run": "results/r1", "status": "FAIL", "tests": {"FAIL": 2},
        "checkpoints_for_review": [], "failing_nodes": ["t::a", "t::b"],
        "matrix_gaps": [], "targeted_conflicts": [], "unclassified_failures": [],
        "issue_problems": [], "contract_check_gaps": [],
        "full_selection": True, "missing_scenarios": [], "unregistered_cases": [],
    }
    coarse_data = {
        **base_data,
        "issues": [
            {"bug": "001", "case": "001", "state": "open", "requirement": "R1", "nodeids": ["t::a"]},
            {"bug": "001", "case": "002", "state": "open", "requirement": "R1", "nodeids": ["t::b"]},
        ],
        "case_details": {
            "t::a": {"scenarios": ["S-PUSH"]},
            "t::b": {"scenarios": ["S-POP"]},
        },
    }
    same_op_data = {
        **coarse_data,
        "case_details": {
            "t::a": {"scenarios": ["S-PUSH"]},
            "t::b": {"scenarios": ["S-PUSH"]},
        },
    }
    with patch.object(delivery, "_delivery", return_value=coarse_data), \
         patch.object(StageCheckContext, "audit", return_value={"ok": True}):
        triaged = delivery.triage(StageCheckContext(str(project), "ut_project", "Block", "triage"))
    assert triaged["ok"] and len(triaged["bug_grouping_hints"]) == 1
    hint = triaged["bug_grouping_hints"][0]
    assert hint["bug"] == "BUG-001"
    assert hint["operations"] == ["OP-POP", "OP-PUSH"]
    assert hint["scenarios"] == ["S-POP", "S-PUSH"]
    with patch.object(StageCheckContext, "audit", return_value=triaged):
        comp = delivery.comprehensive(StageCheckContext(str(project), "ut_project", "Block", "comprehensive"))
    assert comp["ok"] and comp["bug_grouping_hints"] == triaged["bug_grouping_hints"]

    with patch.object(delivery, "_delivery", return_value=same_op_data), \
         patch.object(StageCheckContext, "audit", return_value={"ok": True}):
        clean = delivery.triage(StageCheckContext(str(project), "ut_project", "Block", "triage"))
    assert clean["ok"] and "bug_grouping_hints" not in clean


def test_refine_warns_non_blocking_on_coarse_hazard_bucket(project, contract_writer):
    """Warn (without blocking) when one active hazard packs more than 12 interaction keys."""
    design, plan = _base_separated(project)
    design["objects_state"][0]["states"] = [f"p{i}" for i in range(5)]
    design["operations"][0]["touches"] = ["ST-CNT"]
    design["operations"].append(_complete_op("OP-POP", "R1", touches=["ST-CNT"]))
    design["operations"].append(_complete_op("OP-CLR", "R1", touches=["ST-CNT"]))
    _write_separated_specs(project, contract_writer, design, plan)
    pts = _check(project, "points")
    assert pts["ok"] and len(pts["interaction_candidates"]) > 12
    design["hazards"][0]["interactions"] = pts["interaction_candidates"]
    _write_separated_specs(project, contract_writer, design, plan)
    ok = _check(project, "refine")
    assert ok["ok"] and ok["coarse_hazards"] == [
        {"id": "HZ-RW", "interactions": len(pts["interaction_candidates"])}
    ]
    assert any("兜底大桶" in msg for msg in ok["recommendations"])


def test_review_and_final_recheck_specification_review_escalation(project, contract_writer):
    """#1: review() and final() re-run specification_review when in scope so escalation cannot bypass."""
    from unittest.mock import patch
    from toffee_ut.checkers.project_audit import StageCheckContext
    from toffee_ut.checkers.rules import delivery

    called = []

    def fake_audit(self, phase):
        called.append(phase)
        if phase == "specification_review":
            return {"ok": False, "error_code": "UT_SPECIFICATION_BASIS_ESCALATION",
                    "error": "escalated", "next_action": "demote"}
        return {"ok": True}

    with patch.object(StageCheckContext, "audit", fake_audit):
        _, failure = delivery._review_selected_specifications(
            StageCheckContext(str(project), "ut_project", "Block", "review"))
    assert failure is not None and "specification_review" in called
    assert any(item["error_code"] == "UT_SPECIFICATION_BASIS_ESCALATION"
               for item in failure["observed"]["failures"])

    called.clear()
    with patch.object(StageCheckContext, "audit", fake_audit):
        fin = delivery.final(StageCheckContext(str(project), "ut_project", "Block", "final"))
    assert not fin["ok"] and fin["error_code"] == "UT_FINAL_PHASE_INCOMPLETE"
    assert fin["observed"]["phase"] == "specification_review"


def test_cross_fc_preserves_scenario_requirement_and_contract_id_collision_fails(project, contract_writer):
    """#2 & #3b: cross-FC planned rows keep s_req obligations; derived contract ID collisions raise."""
    from toffee_ut.workspace.specifications import contract_check_targets, coverage_targets, matrix_cells

    design, plan = _base_separated(project)
    design["requirements"].append({
        "id": "R2", "statement": "Secondary inferred rule", "precondition": "always",
        "observation": "out", "timing": "same cycle", "source": "inputs/Block.sv#L1",
        "basis": "inferred", "next_action": "confirm",
    })
    design["behavior_groups"][0]["requirements"].append("R2")
    design["objects_state"][0]["requirement"] = "R1"
    design["channels"][0]["requirement"] = "R1"
    plan["checkpoints"] = [{
        "id": "CK-R2", "requirement": "R2", "related_requirements": ["R1"],
        "stimulus": "drive", "observation": "obs", "comparison": "cmp",
    }]
    plan["scenarios"][0]["related_requirements"] = ["R2"]
    plan["scenarios"].append({
        "id": "S-R2", "requirement": "R2", "stimulus": "drive r2", "expected": "r2",
        "oracle": "impl", "completion": "done", "status": "deferred", "reason": "cross test",
    })
    plan["behavior_matrix"] = [
        {"id": "M-CROSS", "scenario": "S-PUSH", "checkpoint": "CK-R2",
         "outcome": "cross r1->r2", "status": "planned"},
        {"id": "M-R2-GAP", "scenario": "S-R2", "checkpoint": "CK-R2",
         "outcome": "r2 deferred", "status": "gap", "reason": "deferred"},
    ]
    _write_separated_specs(project, contract_writer, design, plan)
    reqs = {row["id"]: row for row in design["requirements"]}
    scenarios = {row["id"]: row for row in plan["scenarios"]}
    cells = matrix_cells(project / "ut_project", "Block", scenarios, design, plan=plan)
    assert cells["M-CROSS"]["requirement"] == "R2"
    assert cells["M-CROSS"]["scenario_requirement"] == "R1"
    targets = contract_check_targets(design, requirements=reqs, matrix=cells)
    assert targets["ST-CNT"]["required"] is True
    assert targets["CH-IN:guarantee"]["required"] is True
    assert "CK-R2" in coverage_targets(cells, reqs)

    # Derived contract ID collision must fail explicitly rather than silently overwriting.
    design["objects_state"].append({
        "id": "CH-IN:guarantee", "kind": "state", "requirement": "R1", "invariant": "x == 0",
    })
    with pytest.raises(ValueError, match="ID 冲突"):
        contract_check_targets(design, requirements=reqs, matrix=cells)


def test_uncertain_required_contract_check_blocks_delivery(project, contract_writer, checked_evidence, functional_report):
    """#3a: required contract checks with UNCERTAIN status appear in contract_check_gaps and block."""
    from toffee_ut.checkers.rules import delivery
    from toffee_ut.verification_report.summary import delivery_data

    design, plan = _base_separated(project)
    _write_separated_specs(project, contract_writer, design, plan)
    root = project / "ut_project"
    write_json(root / "results/input_inventory.json",
               inspect_inputs(project, "Block", documents=["inputs/interface.md"],
                              rtl_dirs=["inputs/Block.sv"], mode="provided"))
    _review_push_source(project, contract_writer)
    contract_writer(root / "docs/reviews/Block-static-review.md", {
        "kind": "static_review", "dut": "Block", "candidates": [],
        "sources": [{"path": "inputs/Block.sv", "review": "No defect"}]})
    source_review(project, StageCheckContext(str(project), "ut_project", "Block", "static").layout,
                  "Block", "static", record=True)
    case, = checked_evidence["cases"]["cases"].values()
    case["scenarios"] = ["S-PUSH"]
    case["status"] = "UNCERTAIN"
    case["phases"]["call"]["comparisons"] = {"M-PUSH": "PASS"}
    case["phases"]["call"]["contract_checks"] = {"ST-CNT": "PASS", "CH-IN:guarantee": "PASS"}
    func_art, = (a for a in checked_evidence["manifest"]["artifacts"] if a["kind"] == "functional")
    grp = CoverGroupDef("ops", (CoverPointDef("p", {"one": Bin.values(1)}, description="[CK-PUSH, HZ-RW]"),)).instantiate(
        "ops.p", capture=False)
    grp.sample({"p": 1})
    write_json(func_art["path"], functional_report([grp]))
    func_art["sha256"] = digest(func_art["path"])
    checked_evidence["record"]["source_after"] = source_identity(root, project)
    for fname, payload in (("cases.json", checked_evidence["cases"]),
                           ("manifest.json", checked_evidence["manifest"]),
                           ("receipt.json", checked_evidence["record"])):
        write_json(root / checked_evidence["record"]["run"] / fname, payload)
    data = delivery_data(project, "Block", "ut_project")
    assert {g["id"] for g in data["contract_check_gaps"]} == {"ST-CNT", "CH-IN:guarantee"}
    assert all(g["status"] == "UNCERTAIN" for g in data["contract_check_gaps"])
    assert delivery._contract_check_failure(
        StageCheckContext(str(project), "ut_project", "Block", "comprehensive"), data) is not None


def test_random_revalidates_remaining_group_scenarios_after_explicit_override(project, contract_writer, checked_evidence):
    """#4: overriding one scenario in a group must re-check that the group node covers remaining scenarios."""
    from toffee_ut.checkers.rules import random_tests

    design, plan = _base_separated(project)
    plan["scenarios"].append({
        "id": "S-PUSH-2", "requirement": "R1", "tier": "L0", "purpose": "contract",
        "stimulus": "second push", "expected": "ok", "oracle": "inputs/interface.md",
        "completion": "done", "status": "active",
    })
    plan["behavior_matrix"].append({
        "id": "M-PUSH-2", "scenario": "S-PUSH-2", "checkpoint": "CK-PUSH",
        "outcome": "second legal push", "status": "planned",
    })
    _write_separated_specs(project, contract_writer, design, plan)
    root = project / "ut_project"
    node = "testbenches/block/tests/test_contract.py::test_value"
    case = checked_evidence["cases"]["cases"][node]
    case.update(scenarios=["S-PUSH"], roles=["random"], declared_native_seed=checked_evidence["record"]["seed"])
    checked_evidence["record"]["source_after"] = source_identity(root, project)
    for fname, payload in (("cases.json", checked_evidence["cases"]),
                           ("manifest.json", checked_evidence["manifest"]),
                           ("receipt.json", checked_evidence["record"])):
        write_json(root / checked_evidence["record"]["run"] / fname, payload)
    contract_writer(root / "docs/reviews/Block-stage-evidence.md", {
        "kind": "stage_evidence", "dut": "Block",
        "reviews": {"random": {
            "source": "ut_project/docs/spec/verification/Block.md",
            "observation": "L0 grouped test covered S-PUSH only",
            "next_action": "Add S-PUSH-2 random evidence",
            "strategies": [
                {"tier": "L0", "status": "tested", "nodeid": node},
                {"scenario": "S-PUSH", "status": "not-applicable", "reason": "explicit override"},
            ],
        }},
    })
    res = random_tests.random(StageCheckContext(str(project), "ut_project", "Block", "random"))
    assert not res["ok"] and res["error_code"] == "UT_RANDOM_EVIDENCE_INVALID"
    assert res["observed"]["remaining_scenarios"] == ["S-PUSH-2"]


def test_unified_hazard_resolution_and_stale_interactions_when_candidates_empty(
        project, contract_writer, checked_evidence, functional_report):
    """#5 & #6: checkpoint-only hazards bind coverage/random uniformly; stale interactions fail even if candidates empty."""
    from toffee_ut.checkers.rules import coverage_model, random_tests
    from toffee_ut.verification_report.summary import delivery_data

    design, plan = _base_separated(project)
    # Remove matrix/scenario hazards so HZ-RW is linked ONLY via checkpoint.hazards!
    plan["scenarios"][0].pop("hazards", None)
    plan["behavior_matrix"][0].pop("hazards", None)
    # #6: No touches/states -> expected_interactions is empty, yet stale interactions must fail refine!
    design["hazards"][0]["interactions"] = ["OP-PUSH x OP-STALE"]
    _write_separated_specs(project, contract_writer, design, plan)
    bad = _check(project, "refine")
    assert not bad["ok"] and bad["error_code"] == "UT_REFINE_INTERACTIONS_INVALID"

    # Clear stale interactions; verify random_tests resolves checkpoint-only HZ-RW!
    design["hazards"][0].pop("interactions", None)
    _write_separated_specs(project, contract_writer, design, plan)
    ctx_r = StageCheckContext(str(project), "ut_project", "Block", "random")
    from toffee_ut.workspace.specifications import matrix_cells, resolve_checkpoints
    ck_rows, _ = resolve_checkpoints(ctx_r.design, ctx_r.verification_optional)
    ck_by_id = {r["id"]: r for r in ck_rows}
    matrix = matrix_cells(ctx_r.root, ctx_r.dut, ctx_r.scenarios, ctx_r.design, plan=ctx_r.verification_optional)
    assert random_tests._group_scenarios(ctx_r, "hazard", "HZ-RW", matrix=matrix, ck_by_id=ck_by_id) == {"S-PUSH"}

    # #5: coverage_model must require explicit [HZ-RW] (not waive via [CK-PUSH])!
    ctx_cov = StageCheckContext(str(project), "ut_project", "Block", "coverage_points")
    items = coverage_model.coverage_batch_items(
        ctx_cov, model={"groups": True, "points": True, "checkpoints": {"CK-PUSH"}})
    assert items["missing"] == [] and items["missing_hazards"] == ["HZ-RW"]

    # #5: summary must report missing_hazards and hazard_summary count from checkpoint-only link!
    root = project / "ut_project"
    write_json(root / "results/input_inventory.json",
               inspect_inputs(project, "Block", documents=["inputs/interface.md"],
                              rtl_dirs=["inputs/Block.sv"], mode="provided"))
    _review_push_source(project, contract_writer)
    contract_writer(root / "docs/reviews/Block-static-review.md", {
        "kind": "static_review", "dut": "Block", "candidates": [],
        "sources": [{"path": "inputs/Block.sv", "review": "No defect"}]})
    source_review(project, StageCheckContext(str(project), "ut_project", "Block", "static").layout,
                  "Block", "static", record=True)
    case, = checked_evidence["cases"]["cases"].values()
    case["scenarios"] = ["S-PUSH"]
    case["phases"]["call"]["comparisons"] = {"M-PUSH": "PASS"}
    case["phases"]["call"]["contract_checks"] = {"ST-CNT": "PASS", "CH-IN:guarantee": "PASS"}
    func_art, = (a for a in checked_evidence["manifest"]["artifacts"] if a["kind"] == "functional")
    grp = CoverGroupDef("ops", (CoverPointDef("p", {"one": Bin.values(1)}, description="[CK-PUSH]"),)).instantiate(
        "ops.p", capture=False)
    grp.sample({"p": 1})
    write_json(func_art["path"], functional_report([grp]))
    func_art["sha256"] = digest(func_art["path"])
    checked_evidence["record"]["source_after"] = source_identity(root, project)
    for fname, payload in (("cases.json", checked_evidence["cases"]),
                           ("manifest.json", checked_evidence["manifest"]),
                           ("receipt.json", checked_evidence["record"])):
        write_json(root / checked_evidence["record"]["run"] / fname, payload)
    data = delivery_data(project, "Block", "ut_project")
    assert data["functional_coverage"]["missing_hazards"] == ["HZ-RW"]
    assert data["functional_coverage"]["covered"] is False
    assert data["hazard_summary"] == [{"id": "HZ-RW", "status": "active", "cells": 1}]
    assert data["status"] == "INCOMPLETE"
    assert not data['specification_issues'] and not data['functional_coverage']['missing_checkpoints']
    for phase in ('refine_tests', 'review', 'final'):
        problem = coverage_model.functional_coverage_blocker(data, 'ut_project', phase)
        assert problem['error_code'] == 'UT_FUNCTIONAL_COVERAGE_INCOMPLETE'
        assert problem['observed']['missing_hazards'] == ['HZ-RW'] and 'HZ-RW' in problem['error']
        assert problem['observed']['missing_hazards_total'] == 1
    assert '未命中的必测 Hazard: HZ-RW' in render_summary(data)
    from toffee_ut.tools import UTProject

    tool = UTProject(workspace=str(project), project='ut_project', dut='Block', cfg=Config({'write_dirs': ['ut_project']}))
    result = tool.invoke({'action': 'summary'})
    assert result['missing_hazards'] == ['HZ-RW'] and result['missing_hazards_total'] == 1
