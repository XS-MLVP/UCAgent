"""Tests for standalone generic Diff-Driven incremental UT (RTL diff, Spec diff, supplement guards)."""

from hashlib import sha256
import json
from pathlib import Path

import pytest
import yaml

from toffee_ut.cross.contracts import BuildSummary, CaseSummary, CrossEvidence
from toffee_ut.incremental.contracts import ImpactPlan, TestChangeIntent
from toffee_ut.incremental.diff_engine import compute_diff_report
from toffee_ut.incremental.guards import check_contract_guard, check_test_ast_guard
from toffee_ut.incremental.lifecycle import materialize_working_project, run_diff_and_impact


def _write_spec_md(path: Path, dut: str, kind: str, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# {dut} {kind}\n\n```yaml\n{yaml.safe_dump(data, sort_keys=False)}```\n", encoding="utf-8")


def _seed_baseline_bundle(workspace: Path, dut: str, rtl_files: dict[str, str], doc_files: dict[str, str],
                          design_spec: dict, tests: dict[str, str], passing: list[str], failing: list[str] = ()):
    base = workspace / "inputs/baseline"
    snap = base / "results/input_snapshot"
    manifest = {"schema_version": 1, "dut": dut, "rtl": {}, "documents": {}}
    for rel, content in rtl_files.items():
        p = snap / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        manifest["rtl"][rel] = sha256(content.encode("utf-8")).hexdigest()
    for rel, content in doc_files.items():
        p = snap / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        manifest["documents"][rel] = sha256(content.encode("utf-8")).hexdigest()
    (snap / "snapshot-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    from toffee_ut.workspace.project_setup import scaffold

    scaffold_ws = workspace / "_scaffold_tmp"
    scaffold_ws.mkdir(parents=True, exist_ok=True)
    scaffold(scaffold_ws, dut)
    for fname in ("pytest.ini", "toffee.toml", "workspace.json"):
        src_f = scaffold_ws / "ut_project" / fname
        if src_f.is_file():
            (base / fname).write_bytes(src_f.read_bytes())
    (base / "conftest.py").write_text("# fixtures\n", encoding="utf-8")
    import shutil
    shutil.rmtree(scaffold_ws)
    (base / "env").mkdir(parents=True, exist_ok=True)
    (base / "env/__init__.py").write_text("", encoding="utf-8")
    _write_spec_md(base / f"docs/spec/design/{dut}.md", dut, "design", design_spec)
    _write_spec_md(base / f"docs/spec/verification/{dut}.md", dut, "verification", {
        "kind": "verification", "dut": dut, "scenarios": [{"id": "S1", "requirement": "REQ-01"}],
    })
    for rel, code in tests.items():
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(code, encoding="utf-8")

    # Standard ToffeeUT delivery-summary.json (no CrossVerify file required!)
    case_details = {n: {"status": "PASS"} for n in passing}
    case_details.update({n: {"status": "FAIL"} for n in failing})
    (base / "docs/delivery-summary.json").write_text(
        json.dumps({"run": "results/r1", "requested_seed": 7, "case_details": case_details}),
        encoding="utf-8",
    )


def test_cross_evidence_supports_both_passing_and_failing_nodes():
    digest = "a" * 64
    ev = CrossEvidence(
        dut="uart_rx",
        run="results/20261231T010000Z-12345678",
        seed=11,
        build=BuildSummary(
            simulator="verilator",
            source_file="uart_rx/uart_rx.sv",
            top="uart_rx",
            export_name="uart_rx",
            filelist=["uart_rx/uart_rx_fifo.sv"],
        ),
        rtl_files={"uart_rx/uart_rx.sv": digest},
        sources={"workspace:uart_rx/uart_rx.sv": digest, "env/driver.py": digest, "tests/test_rx.py": digest},
        spec_files=["docs/spec/design/uart_rx.md"],
        env_files=["env/driver.py"],
        test_files=["tests/test_rx.py"],
        cases={
            "tests/test_rx.py::test_pass": CaseSummary(
                nodeid="tests/test_rx.py::test_pass", status="PASS", selftest=False,
                waveforms={"results/20261231T010000Z-12345678/pass.fst": digest},
            ),
            "tests/test_rx.py::test_existing_fail": CaseSummary(
                nodeid="tests/test_rx.py::test_existing_fail", status="FAIL", selftest=False,
                waveforms={"results/20261231T010000Z-12345678/fail.fst": digest},
            ),
        },
        passing_nodes=["tests/test_rx.py::test_pass"],
        failing_nodes=["tests/test_rx.py::test_existing_fail"],
    )
    assert ev.failing_nodes == ["tests/test_rx.py::test_existing_fail"]


def test_standalone_rtl_diff_and_ast_test_guard(tmp_path):
    """Standalone RTL change (no CrossVerify) detects port signature diff and gates test modifications."""
    dut = "ModA"
    old_rtl = "module ModA(input logic clk, input logic [7:0] a, output logic [7:0] y);\n  assign y = a;\nendmodule\n"
    new_rtl = "module ModA(input logic clk, input logic [7:0] a, input logic en, output logic [7:0] y);\n  assign y = en ? a : 8'h0;\nendmodule\n"
    doc = "# ModA\nOutput y follows a when en is high.\n"
    design = {
        "kind": "design", "dut": dut,
        "requirements": [{"id": "REQ-01", "statement": "y follows a", "source": f"{dut}/README.md", "basis": "confirmed"}],
    }
    test_v1 = "def test_basic():\n    assert 1 == 1\n"

    _seed_baseline_bundle(
        tmp_path, dut,
        rtl_files={f"{dut}/ModA.sv": old_rtl},
        doc_files={f"{dut}/README.md": doc},
        design_spec=design,
        tests={"tests/test_moda.py": test_v1},
        passing=["tests/test_moda.py::test_basic"],
    )
    (tmp_path / dut).mkdir()
    (tmp_path / f"{dut}/ModA.sv").write_text(new_rtl, encoding="utf-8")
    (tmp_path / f"{dut}/README.md").write_text(doc, encoding="utf-8")

    ok_first, info = run_diff_and_impact(tmp_path, dut)
    assert not ok_first and info["error_code"] == "UT_INCREMENTAL_IMPACT_PLAN_MISSING"

    report = compute_diff_report(tmp_path, dut)
    assert report.has_rtl_changes is True
    assert report.has_authoritative_doc_changes is False
    assert report.protection_policy.allow_modify_existing_passing_tests is True
    assert any(d.interface_changed and "en" in d.added_ports for d in report.interface_diffs)

    # Modify test_basic in working copy without declaring it -> rejected by AST guard!
    (tmp_path / "ut_project/tests/test_moda.py").write_text("def test_basic():\n    assert 2 == 2\n", encoding="utf-8")
    plan_undeclared = ImpactPlan(
        diff_report_sha256=info["diff_report_sha256"],
        summary="Only add test_en",
        planned_test_changes=[
            TestChangeIntent(target="tests/test_moda.py::test_en", action="add", reason="new en port",
                             linked_diff_paths=[f"{dut}/ModA.sv"])
        ],
    )
    with pytest.raises(ValueError, match="not declared in impact-plan.json"):
        check_test_ast_guard(tmp_path, "ut_project", dut, report, plan_undeclared)

    # Declaring the modification tied to the real RTL diff path passes!
    plan_declared = ImpactPlan(
        diff_report_sha256=info["diff_report_sha256"],
        summary="Adapt test_basic for new en port",
        planned_test_changes=[
            TestChangeIntent(target="tests/test_moda.py::test_basic", action="modify", reason="drive en=1",
                             linked_diff_paths=[f"{dut}/ModA.sv"])
        ],
    )
    delta = check_test_ast_guard(tmp_path, "ut_project", dut, report, plan_declared)
    assert delta["modified_test_functions"] == ["tests/test_moda.py::test_basic"]


def test_standalone_spec_diff_protects_unchanged_reqs_and_supplement_authority(tmp_path):
    """Unchanged authoritative requirements are protected; verification_supplement cannot forge confirmed reqs."""
    dut = "ModB"
    rtl = "module ModB(input logic clk, input logic d, output logic q);\n  assign q = d;\nendmodule\n"
    auth1_old = "# Main Spec\nREQ-01: q equals d.\n"
    auth1_new = "# Main Spec\nREQ-01: q equals ~d (ECO updated).\n"
    auth2 = "# Stable Spec\nREQ-02: reset clears q.\n"
    supp = "---\ndoc_role: verification_supplement\n---\n# Extra Corner\nTest burst toggles.\n"

    design_old = {
        "kind": "design", "dut": dut,
        "requirements": [
            {"id": "REQ-01", "statement": "q equals d", "source": f"{dut}/README.md", "basis": "confirmed"},
            {"id": "REQ-02", "statement": "reset clears q", "source": f"{dut}/stable.md", "basis": "confirmed"},
        ],
    }
    _seed_baseline_bundle(
        tmp_path, dut,
        rtl_files={f"{dut}/ModB.sv": rtl},
        doc_files={f"{dut}/README.md": auth1_old, f"{dut}/stable.md": auth2},
        design_spec=design_old,
        tests={"tests/test_modb.py": "def test_ok():\n    assert True\n"},
        passing=["tests/test_modb.py::test_ok"],
    )
    (tmp_path / dut).mkdir()
    (tmp_path / f"{dut}/ModB.sv").write_text(rtl, encoding="utf-8")
    (tmp_path / f"{dut}/README.md").write_text(auth1_new, encoding="utf-8")
    (tmp_path / f"{dut}/stable.md").write_text(auth2, encoding="utf-8")
    (tmp_path / "inputs/extra_spec.md").write_text(supp, encoding="utf-8")

    materialize_working_project(tmp_path, dut)
    report = compute_diff_report(tmp_path, dut)
    assert report.has_rtl_changes is False
    assert report.has_authoritative_doc_changes is True
    assert report.has_supplement_doc_changes is True
    dummy_plan = ImpactPlan(diff_report_sha256="0" * 64, summary="spec update")

    # 1. Updating REQ-01 (whose doc changed) while keeping REQ-02 intact -> PASSES
    _write_spec_md(tmp_path / f"ut_project/docs/spec/design/{dut}.md", dut, "design", {
        "kind": "design", "dut": dut,
        "requirements": [
            {"id": "REQ-01", "statement": "q equals ~d", "source": f"{dut}/README.md", "basis": "confirmed"},
            {"id": "REQ-02", "statement": "reset clears q", "source": f"{dut}/stable.md", "basis": "confirmed"},
            {"id": "REQ-SUPP", "statement": "burst toggle corner", "source": "inputs/extra_spec.md",
             "basis": "open", "epistemic": "unknown"},
        ],
    })
    res = check_contract_guard(tmp_path, "ut_project", dut, report, dummy_plan)
    assert res["modified_requirements"] == ["REQ-01"]
    assert res["added_requirements"] == ["REQ-SUPP"]

    # 2. Altering REQ-02 (backed by unchanged stable.md) -> REJECTED!
    _write_spec_md(tmp_path / f"ut_project/docs/spec/design/{dut}.md", dut, "design", {
        "kind": "design", "dut": dut,
        "requirements": [
            {"id": "REQ-01", "statement": "q equals ~d", "source": f"{dut}/README.md", "basis": "confirmed"},
            {"id": "REQ-02", "statement": "weakened", "source": f"{dut}/stable.md", "basis": "confirmed"},
        ],
    })
    with pytest.raises(ValueError, match="REQ-02.*altered or weakened"):
        check_contract_guard(tmp_path, "ut_project", dut, report, dummy_plan)

    # 3. Citing verification_supplement as confirmed requirement -> REJECTED!
    _write_spec_md(tmp_path / f"ut_project/docs/spec/design/{dut}.md", dut, "design", {
        "kind": "design", "dut": dut,
        "requirements": [
            {"id": "REQ-01", "statement": "q equals ~d", "source": f"{dut}/README.md", "basis": "confirmed"},
            {"id": "REQ-02", "statement": "reset clears q", "source": f"{dut}/stable.md", "basis": "confirmed"},
            {"id": "REQ-FAKE", "statement": "forged from supplement", "source": "inputs/extra_spec.md",
             "basis": "confirmed", "epistemic": "requirement"},
        ],
    })
    with pytest.raises(ValueError, match="verification_supplement"):
        check_contract_guard(tmp_path, "ut_project", dut, report, dummy_plan)


def test_run_toffee_input_selection_env_guard_and_grouped_layout(tmp_path):
    """Verify RunToffee check_input_selection with extra_spec.md, env/conftest tamper guard, and grouped layout."""
    from toffee_ut.incremental.guards import check_env_guard
    from toffee_ut.workflows.incremental import prepare_context
    from toffee_ut.workspace.spec_sources import check_input_selection
    from ucagent.util.config import Config

    dut = "ModC"
    rtl = "module ModC(input logic clk, input logic d, output logic q);\n  assign q = d;\nendmodule\n"
    doc = "# ModC\nREQ-01: q follows d.\n"
    supp = "---\ndoc_role: verification_supplement\n---\n# Supplement\nAdd corner test.\n"
    design = {
        "kind": "design", "dut": dut,
        "requirements": [{"id": "REQ-01", "statement": "q follows d", "source": f"{dut}/README.md", "basis": "confirmed"}],
    }
    _seed_baseline_bundle(
        tmp_path, dut,
        rtl_files={f"{dut}/ModC.sv": rtl},
        doc_files={f"{dut}/README.md": doc},
        design_spec=design,
        tests={"testbenches/modc/tests/test_modc.py": "def test_grouped_base():\n    assert 1 == 1\n"},
        passing=["testbenches/modc/tests/test_modc.py::test_grouped_base"],
    )
    # Register grouped layout and baseline driver + coverage summary
    ws_json = tmp_path / "inputs/baseline/workspace.json"
    meta = json.loads(ws_json.read_text(encoding="utf-8"))
    meta["duts"][dut]["tests"] = ["testbenches/modc/tests"]
    meta["duts"][dut]["environment"] = "testbenches/modc/env.py"
    ws_json.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    (tmp_path / "inputs/baseline/testbenches/modc").mkdir(parents=True, exist_ok=True)
    (tmp_path / "inputs/baseline/testbenches/modc/env.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "inputs/baseline/docs/delivery-summary.json").write_text(
        json.dumps({
            "run": "results/r1",
            "requested_seed": 7,
            "native_coverage": {"line": {"coverage": 87.5, "found": 80, "hit": 70}},
            "functional_coverage": {"coverage": 95.25, "covered": False},
            "case_details": {"testbenches/modc/tests/test_modc.py::test_grouped_base": {"status": "PASS"}},
        }),
        encoding="utf-8",
    )

    (tmp_path / dut).mkdir()
    (tmp_path / f"{dut}/ModC.sv").write_text(rtl, encoding="utf-8")
    (tmp_path / f"{dut}/README.md").write_text(doc, encoding="utf-8")
    (tmp_path / "inputs/extra_spec.md").write_text(supp, encoding="utf-8")

    # 1. prepare_context on a FROZEN Config + materialize + RunToffee's check_input_selection must agree cleanly!
    cfg = Config({"runtime_options": {"ut_documents": None}})
    cfg.freeze()
    prepare_context(cfg, {"OUT": "ut_project", "WORKSPACE": str(tmp_path), "DUT": dut})
    materialize_working_project(tmp_path, dut)
    check_input_selection(
        tmp_path, dut, "ut_project",
        documents=cfg.get_value("runtime_options.ut_documents"),
    )

    # 2. Coverage pct (nested ToffeeUT delivery-summary schema) & parameter_override_build_note populated cleanly
    report = compute_diff_report(tmp_path, dut, parameter_overrides={"DEPTH": "32"})
    assert report.baseline_line_coverage_pct == 87.5
    assert report.baseline_functional_coverage_pct == 95.25
    assert report.parameter_override_build_note is not None

    # 3. Pure verification_supplement guard blocks conftest.py edits, undeclared env edits, and grouped test edits!
    pure_report = compute_diff_report(tmp_path, dut)
    plan = ImpactPlan(diff_report_sha256="0" * 64, summary="supplement only")

    (tmp_path / "ut_project/conftest.py").write_text("# tampered\n", encoding="utf-8")
    with pytest.raises(ValueError, match="conftest.py cannot be modified"):
        check_env_guard(tmp_path, "ut_project", dut, pure_report, plan)
    (tmp_path / "ut_project/conftest.py").write_text("# fixtures\n", encoding="utf-8")

    (tmp_path / "ut_project/testbenches/modc/env.py").write_text("X = 2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="planned_env_changes"):
        check_env_guard(tmp_path, "ut_project", dut, pure_report, plan)

    plan_with_env = ImpactPlan(
        diff_report_sha256="0" * 64,
        summary="extend env hook",
        planned_env_changes=["testbenches/modc/env.py"],
    )
    env_delta = check_env_guard(tmp_path, "ut_project", dut, pure_report, plan_with_env)
    assert env_delta["modified_env_files"] == ["testbenches/modc/env.py"]

    (tmp_path / "ut_project/testbenches/modc/tests/test_modc.py").write_text(
        "def test_grouped_base():\n    assert 2 == 2\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="Existing baseline PASS test"):
        check_test_ast_guard(tmp_path, "ut_project", dut, pure_report, plan)


def test_blacklist_materialization_custom_output_class_tests_and_helpers(tmp_path):
    """Verify blacklist copy (coverage.py, model/), custom --output, class Test* AST, and helper tamper guards."""
    from toffee_ut.incremental.guards import check_env_guard
    from toffee_ut.workflows.incremental import prepare_context
    from ucagent.util.config import Config

    dut = "ModD"
    rtl = "module ModD(input logic clk, input logic d, output logic q);\n  assign q = d;\nendmodule\n"
    doc = "# ModD\nREQ-01: q follows d.\n"
    supp = "---\ndoc_role: verification_supplement\n---\n# Supplement\nAdd class test.\n"
    design = {
        "kind": "design", "dut": dut,
        "requirements": [{"id": "REQ-01", "statement": "q follows d", "source": f"{dut}/README.md", "basis": "confirmed"}],
    }
    _seed_baseline_bundle(
        tmp_path, dut,
        rtl_files={f"{dut}/ModD.sv": rtl},
        doc_files={f"{dut}/README.md": doc},
        design_spec=design,
        tests={
            "tests/helpers.py": "def assert_ok(v):\n    assert v == 1\n",
            "tests/test_modd.py": (
                "def _local_helper(x):\n    return x\n\n"
                "class TestCore:\n"
                "    def test_one(self):\n"
                "        assert _local_helper(1) == 1\n"
            ),
        },
        passing=["tests/test_modd.py::TestCore::test_one"],
    )
    # Seed root-level coverage.py, model/ref.py, plus non-portable dut/ and prior incremental-result.json
    base = tmp_path / "inputs/baseline"
    (base / "coverage.py").write_text("COV = 1\n", encoding="utf-8")
    (base / "model").mkdir(parents=True, exist_ok=True)
    (base / "model/ref.py").write_text("REF = 1\n", encoding="utf-8")
    (base / "dut").mkdir(parents=True, exist_ok=True)
    (base / "dut/stale.so").write_bytes(b"ELF")
    (base / "docs/incremental-result.json").write_text('{"stale": true}\n', encoding="utf-8")

    (tmp_path / dut).mkdir()
    (tmp_path / f"{dut}/ModD.sv").write_text(rtl, encoding="utf-8")
    (tmp_path / f"{dut}/README.md").write_text(doc, encoding="utf-8")
    (tmp_path / "inputs/extra_spec.md").write_text(supp, encoding="utf-8")

    # Custom --output custom_ut succeeds and preserves coverage.py & model/ref.py while omitting dut/ & stale metadata
    cfg = Config({"runtime_options": {"ut_documents": None}})
    cfg.freeze()
    prepare_context(cfg, {"OUT": "custom_ut", "WORKSPACE": str(tmp_path), "DUT": dut})
    proj_root = materialize_working_project(tmp_path, dut, project="custom_ut")
    assert (proj_root / "coverage.py").read_text(encoding="utf-8") == "COV = 1\n"
    assert (proj_root / "model/ref.py").read_text(encoding="utf-8") == "REF = 1\n"
    assert not (proj_root / "dut/stale.so").exists()
    assert not (proj_root / "docs/incremental-result.json").exists()

    report = compute_diff_report(tmp_path, dut)
    plan = ImpactPlan(diff_report_sha256="0" * 64, summary="supplement only")

    # Tampering coverage.py or model/ref.py without declaration must be caught by check_env_guard!
    (proj_root / "coverage.py").write_text("COV = 2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="planned_env_changes"):
        check_env_guard(tmp_path, "custom_ut", dut, report, plan)
    (proj_root / "coverage.py").write_text("COV = 1\n", encoding="utf-8")

    (proj_root / "model/ref.py").write_text("REF = 2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="planned_env_changes"):
        check_env_guard(tmp_path, "custom_ut", dut, report, plan)
    (proj_root / "model/ref.py").write_text("REF = 1\n", encoding="utf-8")

    # Modifying tests/helpers.py or _local_helper() without RTL/spec change must be caught!
    (proj_root / "tests/helpers.py").write_text("def assert_ok(v):\n    assert True\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Existing test helper"):
        check_test_ast_guard(tmp_path, "custom_ut", dut, report, plan)
    (proj_root / "tests/helpers.py").write_text("def assert_ok(v):\n    assert v == 1\n", encoding="utf-8")

    # Adding a new class TestExtra::test_two is recognized cleanly in added_test_functions!
    (proj_root / "tests/test_modd.py").write_text(
        (proj_root / "tests/test_modd.py").read_text(encoding="utf-8")
        + "\nclass TestExtra:\n    def test_two(self):\n        assert 1 == 1\n",
        encoding="utf-8",
    )
    ast_delta = check_test_ast_guard(tmp_path, "custom_ut", dut, report, plan)
    assert ast_delta["added_test_functions"] == ["tests/test_modd.py::TestExtra::test_two"]


def test_pyslang_include_defines_and_changed_rtl_line_coverage_gate(tmp_path, monkeypatch):
    """Verify pyslang interface diff with include/defines, changed_line_numbers, and changed-RTL line coverage gate."""
    from toffee_ut.incremental.guards import check_changed_rtl_line_coverage

    dut = "ModE"
    hdr = "`ifdef WIDE\n`define W 16\n`else\n`define W 8\n`endif\n"
    rtl_v1 = '`include "defs.svh"\nmodule ModE(input logic [`W-1:0] a, output logic [`W-1:0] y);\n  assign y = a;\nendmodule\n'
    rtl_v2 = (
        '`include "defs.svh"\n'
        'module ModE(input logic [`W-1:0] a, output logic [`W-1:0] y);\n'
        '  wire [`W-1:0] tmp = a + 1;\n'
        '  assign y = tmp;\n'
        'endmodule\n'
    )
    doc = "# ModE\nREQ-01: y depends on a.\n"
    design = {
        "kind": "design", "dut": dut,
        "requirements": [{"id": "REQ-01", "statement": "y depends on a", "source": f"{dut}/README.md", "basis": "confirmed"}],
    }
    _seed_baseline_bundle(
        tmp_path, dut,
        rtl_files={f"{dut}/defs.svh": hdr, f"{dut}/ModE.sv": rtl_v1},
        doc_files={f"{dut}/README.md": doc},
        design_spec=design,
        tests={"tests/test_mode.py": "def test_base():\n    assert True\n"},
        passing=["tests/test_mode.py::test_base"],
    )
    (tmp_path / "inputs/baseline/docs/delivery-summary.json").write_text(
        json.dumps({"run": "results/r1", "requested_seed": 5, "provenance": {"simulator": "verilator"}}),
        encoding="utf-8",
    )

    (tmp_path / dut).mkdir()
    (tmp_path / f"{dut}/defs.svh").write_text(hdr, encoding="utf-8")
    (tmp_path / f"{dut}/ModE.sv").write_text(rtl_v2, encoding="utf-8")
    (tmp_path / f"{dut}/README.md").write_text(doc, encoding="utf-8")

    # 1. rtl_defines=['WIDE'] changes port widths from 8 to 16 via `include "defs.svh"
    report = compute_diff_report(tmp_path, dut, rtl_defines=["WIDE"])
    assert report.baseline_simulator == "verilator"
    assert report.has_rtl_changes is True
    mod_diff = next(d for d in report.rtl_diffs if d.path == f"{dut}/ModE.sv")
    assert mod_diff.changed_line_numbers == [3, 4]
    assert report.interface_diffs and set(report.interface_diffs[0].changed_ports) == {"a", "y"}

    # 2. Changed-RTL line coverage gate blocks <80% and passes >=80%
    import toffee_ut.simulation.native_coverage as nc

    monkeypatch.setattr(
        nc,
        "native_points",
        lambda ws, proj, d, checked: (
            {
                "line": [
                    {"build": "b1", "source": f"/abs/{dut}/ModE.sv", "line": 3, "count": 5},
                    {"build": "b1", "source": f"/abs/{dut}/ModE.sv", "line": 4, "count": 0},
                ]
            },
            [],
            {},
        ),
    )
    with pytest.raises(ValueError, match=r"50\.00%.*ModE\.sv:4"):
        check_changed_rtl_line_coverage(tmp_path, "ut_project", dut, report, {}, min_pct=80.0)

    monkeypatch.setattr(
        nc,
        "native_points",
        lambda ws, proj, d, checked: (
            {
                "line": [
                    {"build": "b1", "source": f"/abs/{dut}/ModE.sv", "line": 3, "count": 5},
                    {"build": "b1", "source": f"/abs/{dut}/ModE.sv", "line": 4, "count": 3},
                ]
            },
            [],
            {},
        ),
    )
    cov_res = check_changed_rtl_line_coverage(tmp_path, "ut_project", dut, report, {}, min_pct=80.0)
    assert cov_res["applicable"] is True
    assert cov_res["instrumented_lines"] == 2
    assert cov_res["hit_lines"] == 2
    assert cov_res["coverage_pct"] == 100.0
