"""Delivery-stage gates keep full statistics separate from contradictory or unproved evidence."""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from toffee_ut.verification_report import summary as audit
from toffee_ut.verification_report.rendering import SUMMARY_JSON, machine_summary, render_summary
from toffee_ut.checkers.project_audit import StageCheckContext


NODE = "testbenches/block/tests/test_contract.py::test_value"


def write_contract(path, data):
    """Write one canonical typed Markdown contract without relying on plugin scaffolding."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n# Contract\n\n```yaml\n" + yaml.safe_dump(data, sort_keys=False) + "```\n")


def case(status="PASS"):
    """Return one synthetic exact-node case with complete phases."""
    return {
        "status": status,
        "phases": {phase: {"outcome": "passed" if status == "PASS" else "failed",
                           "duration": 0.01, "wasxfail": None}
                   for phase in ("setup", "call", "teardown")},
        "selftest": False,
        "scenarios": ["S1"],
        "native_duts": [{"class": "DUTBlock", "source": "dut/Block/__init__.py"}],
        "declared_native_seed": 17,
        "waveforms": [],
        "waveform_errors": [],
    }


def checked(run="results/full", *, order=1, seed=17, status="PASS", source="source-a",
            build_id="build-a"):
    """Build one recorded run projection for conflict and delivery unit checks."""
    return {
        'published': order + 1,
        "record": {"dut": "Block", "run": run, "order": order, "seed": seed,
                   "source_after": {"source": source}, "schema_version": 3,
                   "full_selection": True, "line_coverage_required": False,
                   "runtime": {"python": "/synthetic/python"}, "selection": {"targets": ["tests"]},
                   "returncode": 0, "files": {}},
        "cases": {"cases": {NODE: case(status)}},
        "manifest": {"artifacts": [{
            "kind": "native", "path": "dut/Block/__init__.py", "sha256": "synthetic",
            "build": {"name": "DUTBlock", "build_id": build_id,
                      "files": {"dut/Block/__init__.py": "synthetic"}}}]},
    }


def report_data():
    """Minimal complete delivery projection consumed by the human renderer."""
    data = {
        "status": "INCOMPLETE", "run": "results/run-1", "tests": {"PASS": 1}, "full_selection": True,
        "problems": [], "missing_scenarios": [], "unconfirmed_requirements": ["R1"],
        "scope_exclusions": [], "static_candidates": [], "unregistered_cases": [],
        "unclassified_failures": [], "failing_nodes": [], "issues": [], "issue_problems": [],
        "matrix_gaps": [], "matrix": {}, "targeted_conflicts": [], "rca": {}, "rca_warnings": [],
        "checkpoints": {}, "checkpoints_for_review": [],
        "progress": {"groups": 0, "functions": 0, "checkpoints": 0, "checkpoint_results": {},
                                        "planned": 0, "compared": 0, "cell_results": {}, "percent": None},
        "scenarios": {"S1": {"scope": "active", "nodeids": [NODE], "outcomes": {"PASS": 1}}},
        "functional_coverage": {"covered": True, "groups": []},
        "native_coverage": {"required": False, "review": {"state": "missing"},
                            "targets": {metric: {"threshold": None, "state": "not_collected",
                                                 "effective_coverage": None, "justified_points": 0,
                                                 "optional_points": 0}
                                        for metric in ("line", "branch", "toggle")},
                            **{metric: {"state": "not_collected", "coverage": None, "hit": 0, "found": 0}
                               for metric in ("line", "branch", "toggle")}},
        "requested_seed": 17, "coverage_artifacts": [],
        "case_counts": {"all": {"total": 1, "outcomes": {"PASS": 1}},
                        "functional": {"total": 1, "outcomes": {"PASS": 1}},
                        "selftest": {"total": 0, "outcomes": {}}},
        "case_details": {NODE: case()},
        "contracts": {"design_path": "docs/spec/design/Block.md",
                      "verification_path": "docs/spec/verification/Block.md",
                      "requirements": {"R1": {"id": "R1", "basis": "inferred",
                                              "source": "inputs/interface.md",
                                              "statement": "Identity is preserved"}},
                      "scenarios": {"S1": {"id": "S1", "requirement": "R1", "status": "active"}}},
        "provenance": {"project_root": "/work/ut_project", "workspace_root": "/work",
                       "runtime": {"python": "/runtime/bin/python"},
                       "selection": {"targets": ["tests"]}, "returncode": 0,
                       "source_identity": None, "native_builds": [], "raw_artifacts": []},
    }
    data["case_details"][NODE] = case()
    return data


def context(tmp_path, phase, *, design=None, enabled_stages=None):
    """Create one public StageCheckContext for the exact phase under test."""
    root = Path(tmp_path) / "ut_project"
    root.mkdir(parents=True, exist_ok=True)
    if design is not None:
        write_contract(root / "docs/spec/design/Block.md", {"kind": "design", "dut": "Block", **design})
    return StageCheckContext(str(tmp_path), "ut_project", "Block", phase, seed=17,
                             line_coverage_required=False, enabled_stages=enabled_stages)


@pytest.fixture
def prerequisite_audits(monkeypatch):
    """Replace only cross-phase prerequisites; the public check dispatcher stays real."""
    def install(audits=None):
        configured = dict(audits or {})

        def audit_phase(self, phase):
            value = configured.get(phase)
            if callable(value):
                return value()
            if value is not None:
                return value
            if phase == "triage":
                return replace(self, phase="triage").check()
            return {"ok": True, "phase": phase}

        monkeypatch.setattr(StageCheckContext, "audit", audit_phase)
    return install


def write_stage_evidence(ctx, run="results/run-1", reviews=None):
    """Create a source-linked review entry and one independent source file."""
    source = Path(ctx.workspace) / "inputs/interface.md"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("Independent fixture source\n")
    write_contract(ctx.root / "docs/reviews/Block-stage-evidence.md", {
        "kind": "stage_evidence", "dut": "Block",
        "reviews": reviews if reviews is not None else {"review": {
            "run": run, "source": "inputs/interface.md",
            "observation": "Reviewed current matrix and cases",
            "next_action": "Resolve the remaining disclosed gaps"}},
    })


def write_summary_files(ctx, data):
    """Publish the same machine and human bytes final requires."""
    machine = ctx.root / SUMMARY_JSON
    machine.parent.mkdir(parents=True, exist_ok=True)
    machine.write_bytes(machine_summary(data))
    report = ctx.root / "docs/Report.md"
    report.write_bytes("\n# Block 单元验证报告\n\n".encode("utf-8")
                       + render_summary(data).encode("utf-8") + b"\n")
    (Path(ctx.workspace) / 'README.md').write_text('\n# Workspace\n\nSynthetic project for stage checks.\n')


def delivery_fixture(monkeypatch, data):
    """Feed one projection through the established lookup used by every phase."""
    monkeypatch.setattr(audit, "delivery_data", lambda *args, **kwargs: data)


def test_check_dispatches_each_delivery_phase_with_its_own_contract(
        monkeypatch, tmp_path, prerequisite_audits):
    """The public phase dispatcher returns ok/phase and explicit bounded failures, never None or bool."""
    data = report_data()
    delivery_fixture(monkeypatch, data)
    prerequisite_audits()
    design = {"behavior_groups": [{"id": "G1"}], "checkpoints": [{"id": "C1"}]}
    for phase in ("triage", "comprehensive", "review", "final"):
        ctx = context(tmp_path, phase, design=design)
        write_stage_evidence(ctx)
        write_summary_files(ctx, data)
        result = ctx.check()
        assert result["ok"] is True and result["phase"] == phase, result
    ctx = context(tmp_path, "review", design=design)
    write_stage_evidence(ctx)
    assert ctx.check()["aggregation"]["groups"]["state"] == "ok"

    data["matrix_gaps"] = [{"id": "M2", "checkpoint": "C1", "scenario": "S1", "status": "gap", "outcome": "reset", "reason": "Not executed"}]
    ctx = context(tmp_path, "comprehensive", design=design)
    assert ctx.check()["ok"] is True and ctx.check()["matrix_gaps"] == data["matrix_gaps"]
    ctx = context(tmp_path, "final")
    write_summary_files(ctx, data)
    result = ctx.check()
    assert result["ok"] is False and result["phase"] == "final"
    assert result["error_code"] == "UT_DELIVERY_MATRIX_GAP"
    assert result["next_action"] and result["observed"]["gaps"] == data["matrix_gaps"]


def test_comprehensive_blocks_only_same_source_build_seed_conflicts(
        monkeypatch, tmp_path, prerequisite_audits):
    """A conflicting targeted FAIL cannot be ignored, while an unrelated delta is not a rerun demand."""
    data = report_data()
    delivery_fixture(monkeypatch, data)
    prerequisite_audits()
    ctx = context(tmp_path, "comprehensive")
    assert ctx.check()["ok"] is True
    data["targeted_conflicts"] = [{"nodeid": NODE, "run": "results/targeted",
                                   "order": 2, "status": "FAIL", "full_run": "results/run-1",
                                   "full_order": 1, "full_status": "PASS", "seed": 17}]
    result = ctx.check()
    assert result["ok"] is False and result["error_code"] == "UT_DELIVERY_TARGET_CONFLICT"
    assert result["observed"]["full_run"] == "results/run-1"
    assert data["tests"] == {"PASS": 1}


def test_review_aggregates_selected_contracts_and_reports_scoped_absence(
        monkeypatch, tmp_path, prerequisite_audits):
    """Missing scoped artifacts are explicit not-applicable results, not crashes or PASS claims."""
    data = report_data()
    delivery_fixture(monkeypatch, data)
    prerequisite_audits()
    ctx = context(tmp_path, "review", enabled_stages=frozenset({"verification_review_and_summary"}))
    write_stage_evidence(ctx)
    result = ctx.check()
    assert result["ok"] is True and result["phase"] == "review"
    for phase in ("groups", "checkpoints", "refine", "line_map", "static_validation"):
        assert result["aggregation"][phase]["state"] == "not_applicable"

    design = {"behavior_groups": [{"id": "G1"}], "checkpoints": [{"id": "C1"}]}
    ctx = context(tmp_path, "review", design=design)
    write_stage_evidence(ctx)
    prerequisite_audits({"groups": {"ok": False, "error_code": "UT_STAGE_EVIDENCE_MISSING",
                                    "error": "Behavior groups must classify every requirement",
                                    "next_action": "Update behavior_groups"}})
    result = ctx.check()
    assert result["ok"] is False and result["error_code"] == "UT_REVIEW_AGGREGATE_FAILED"
    assert result["observed"]["phases"]["groups"]["state"] == "failed"
    assert result["observed"]["phases"]["checkpoints"]["state"] == "ok"


def test_review_discloses_matrix_gaps_without_manufacturing_a_pass(
        monkeypatch, tmp_path, prerequisite_audits):
    """A mandatory matrix gap is actionable and cannot disappear into a passing review."""
    data = report_data()
    data["matrix_gaps"] = [{"id": "M2", "checkpoint": "C1", "scenario": "S1", "status": "gap", "outcome": "reset cancel", "reason": "Not executed"}]
    delivery_fixture(monkeypatch, data)
    prerequisite_audits()
    ctx = context(tmp_path, "review", enabled_stages=frozenset({"verification_review_and_summary"}))
    write_stage_evidence(ctx)
    result = ctx.check()
    assert result["ok"] is False and result["error_code"] == "UT_DELIVERY_MATRIX_GAP"
    assert result["observed"]["gaps"] == data["matrix_gaps"]
    assert result["expected"] and result["artifact"].endswith("docs/spec/verification/Block.md")


@pytest.mark.parametrize('phase,code', [('review', 'UT_REVIEW_NATIVE_COVERAGE'), ('final', 'UT_FINAL_NATIVE_COVERAGE')])
def test_native_coverage_problem_list_belongs_to_the_failing_stage(tmp_path, monkeypatch, prerequisite_audits, phase, code):
    """Both stages show just the native problems in report order and retain their own repair code."""
    data = report_data()
    native = ['native_line_coverage_not_collected', 'native_line_coverage_review_missing']
    data['problems'] = [native[0], 'static_review_missing', native[1]]
    delivery_fixture(monkeypatch, data)
    prerequisite_audits()
    ctx = context(tmp_path, phase)
    write_stage_evidence(ctx)
    result = ctx.check()
    assert result['error_code'] == code and result['observed']['problems'] == native
    data['problems'] = ['native_line_coverage_run_required']
    result = ctx.check()
    assert result['error_code'] == code and 'RunToffee()' in result['next_action']


def test_scoped_delivery_still_discloses_absent_static_review(project, checked_evidence, contract_writer):
    """A delivery-only task can publish an incomplete report without waiving full-workflow obligations."""
    root = project / 'ut_project'
    (root / 'docs/reviews/Block-static-review.md').unlink()
    run = checked_evidence['record']['run']
    contract_writer(root / 'docs/reviews/Block-stage-evidence.md', {
        'kind': 'stage_evidence', 'dut': 'Block', 'reviews': {'review': {
            'run': run, 'source': 'inputs/interface.md', 'observation': 'The selected DUT node ran.',
            'next_action': 'Static source review remains outside this task.'}}})
    data = audit.summarize(project, 'Block', 'ut_project', line_coverage_required=False, seed=17)
    assert data['status'] == 'INCOMPLETE' and data['problems'] == ['static_review_missing']
    selected = frozenset({'verification_review_and_summary', 'record_and_report_bugs'})
    for phase in ('review', 'final'):
        ctx = StageCheckContext(str(project), 'ut_project', 'Block', phase, seed=17,
                                line_coverage_required=False, enabled_stages=selected)
        result = ctx.check()
        assert result['ok'] and result['verification_status'] == 'INCOMPLETE', result
        assert not replace(ctx, enabled_stages=None).check()['ok']


@pytest.mark.parametrize('label, target, code', [
    ('[设计要求]', 'C1', None),
    ('[实现事实-待确认]', 'C1', 'UT_SPECIFICATION_BASIS_ESCALATION'),
    ('[冲突/未知]', 'R1', 'UT_SPECIFICATION_BASIS_ESCALATION'),
    ('[未知]', 'IGNORE', 'UT_SPECIFICATION_REVIEW_CHECKPOINT_UNLINKED'),
    ('[设计要求]', None, 'UT_LINE_MAP_INCOMPLETE'),
    ('[设计要求]', 'stale', 'UT_LINE_MAP_INCOMPLETE'),
])
def test_source_verdict_across_entry_points(project, checked_evidence, contract_writer, label, target, code):
    """An otherwise clean run needs the same independent source through every delivery entry point."""
    import json
    from ucagent import Config
    from toffee_ut.tools import UTProject
    from toffee_ut.workspace.paths import write_json
    from toffee_ut.workspace.project_setup import inspect_inputs, scaffold
    from toffee_ut.workspace.source_review import source_review
    from toffee_ut.workspace.spec_sources import capture_source_documents, record_source_documents

    root = project / 'ut_project'
    (project / 'inputs/interface.md').write_text(f'{label} Identity is preserved.\n')
    inventory = inspect_inputs(project, 'Block', documents=['inputs/interface.md'],
                               rtl_dirs=['inputs/Block.sv'], mode='provided')
    write_json(root / 'results/input_inventory.json', inventory)
    record_source_documents(project, 'Block', 'ut_project',
                            capture_source_documents(project, 'Block', 'ut_project', inventory=inventory))
    scaffold(project, 'Block')
    ctx = StageCheckContext(str(project), 'ut_project', 'Block', 'specification_review',
                            seed=17, line_coverage_required=False)
    line_map = root / 'docs/spec/verification/Block-line-map.md'
    if target is None:
        line_map.unlink()
    else:
        line = {'start': 1, 'end': 1, 'checkpoint': 'C1' if target == 'stale' else target}
        if target == 'IGNORE':
            line['reason'] = 'Informative only'
        contract_writer(line_map, {
            'kind': 'line_map', 'dut': 'Block', 'sources': [{'path': 'inputs/interface.md', 'lines': [line]}]})
        if target != 'stale':
            assert source_review(project, ctx.layout, 'Block', 'line_map', record=True,
                                 reviewed_sources=['inputs/interface.md'])['completed']
    contract_writer(root / 'docs/reviews/Block-stage-evidence.md', {
        'kind': 'stage_evidence', 'dut': 'Block', 'reviews': {'review': {
            'run': checked_evidence['record']['run'], 'source': 'inputs/interface.md',
            'observation': 'Identity sampled.', 'next_action': 'Verify the source.'}}})
    assert ctx.check().get('error_code') == code
    tool = UTProject(workspace=str(project), project='ut_project', dut='Block', cfg=Config({'write_dirs': ['ut_project']}))
    result = tool.invoke({'action': 'summary'})
    data = json.loads((root / SUMMARY_JSON).read_text())
    assert result['status'] == data['status'] == ('INCOMPLETE' if code else 'PASS')
    assert data['checkpoints']['C1']['status'] == data['status']
    if code:
        assert result['specification_issues'][0]['error_code'] == code
        assert 'inputs/interface.md' in next(line for line in (root / 'docs/Report.md').read_text().splitlines()
                                             if line.startswith('- 规格来源：'))
    for phase, enabled in [('review', {'verification_review_and_summary'}), ('final', {'record_and_report_bugs'})]:
        gate = replace(ctx, phase=phase, enabled_stages=frozenset(enabled)).check()
        assert gate.get('error_code') == code, gate
        assert gate['ok'] == (code is None)
    assert replace(ctx, phase='final').check()['ok'] == (code is None)
    if code:
        case, = checked_evidence['cases']['cases'].values()
        case['status'] = 'FAIL'
        case['phases']['call'].update(outcome='failed', comparisons={'M1': 'FAIL'})
        failed = audit.delivery_data(project, 'Block', 'ut_project')
        assert failed['status'] == failed['checkpoints']['C1']['status'] == 'FAIL'
        assert failed['specification_issues'][0]['error_code'] == code


def test_all_mapped_sources_and_selected_files_participate_in_delivery(project, checked_evidence, contract_writer):
    """A second mapped source cannot be hidden by citing only the first or dropping inventory entries."""
    from ucagent import Config
    from toffee_ut.tools import UTProject
    from toffee_ut.workspace.paths import write_json
    from toffee_ut.workspace.project_setup import inspect_inputs
    from toffee_ut.workspace.source_review import source_review
    from toffee_ut.workspace.spec_sources import capture_source_documents, record_source_documents

    root = project / 'ut_project'
    other = 'inputs/extra.md'
    (project / other).write_text('[设计要求] Inputs\n[未知] Output identity\n')
    documents = ['inputs/interface.md', other]
    inventory = inspect_inputs(project, 'Block', documents=documents, rtl_dirs=['inputs/Block.sv'], mode='provided')
    path = root / 'results/input_inventory.json'
    write_json(path, inventory)
    record_source_documents(project, 'Block', 'ut_project',
                            capture_source_documents(project, 'Block', 'ut_project', inventory=inventory))
    contract_writer(root / 'docs/spec/verification/Block-line-map.md', {
        'kind': 'line_map', 'dut': 'Block', 'sources': [
            {'path': 'inputs/interface.md', 'lines': [{'start': 1, 'end': 4, 'checkpoint': 'R1'}]},
            {'path': other, 'lines': [{'start': 1, 'end': 1, 'checkpoint': 'C1'},
                                      {'start': 2, 'end': 2, 'checkpoint': 'C1'}]}]})
    ctx = StageCheckContext(str(project), 'ut_project', 'Block', 'specification_review')
    assert set(source_review(project, ctx.layout, 'Block', 'line_map', record=True)['completed']) == set(documents)
    tool = UTProject(workspace=str(project), project='ut_project', dut='Block', cfg=Config({
        'write_dirs': ['ut_project'], 'runtime_options': {'ut_documents': documents}}))
    result = tool.invoke({'action': 'summary'})
    assert result['status'] == 'INCOMPLETE'
    issue, = result['specification_issues']
    assert issue['error_code'] == ctx.check()['error_code'] == 'UT_SPECIFICATION_BASIS_ESCALATION'
    assert issue['observed'] == {'source': other, 'line': 2, 'marker': '[未知]', 'target': 'C1', 'requirement': 'R1'}
    (root / 'docs/spec/verification/Block-line-map.md').write_text('```yaml\nkind: line_map\nsources: [\n```\n')
    malformed = tool.invoke({'action': 'summary'})
    assert malformed['status'] == 'INCOMPLETE' and 'UT_LINE_MAP_INCOMPLETE' in malformed['problems']
    inventory['documents'].clear()
    write_json(path, inventory)
    assert ctx.check()['error_code'] == 'UT_INPUT_SELECTION_CHANGED'
    assert audit.delivery_data(project, 'Block', 'ut_project')['status'] == 'INCOMPLETE'
    inventory.update(document_paths=[], document_mode='derive')
    write_json(path, inventory)
    result = tool.invoke({'action': 'summary'})
    assert result['status'] == 'INCOMPLETE' and 'UT_INPUT_SELECTION_CHANGED' in result['problems']
    # A direct caller without configured selectors must still disclose the orphaned confirmed source.
    data = audit.delivery_data(project, 'Block', 'ut_project')
    assert data['status'] == data['checkpoints']['C1']['status'] == 'INCOMPLETE'
    assert data['specification_issues'][0]['observed']['unmapped_confirmed_sources'][0]['requirement'] == 'R1'


def test_summary_tool_reports_the_same_gap_and_coverage_policy_as_final(project, checked_evidence, contract_writer):
    """Direct project tools with no override use the recorded run policy and explain INCOMPLETE."""
    from ucagent import Config
    from toffee_ut.tools import UTProject

    path = project / 'ut_project/docs/spec/verification/Block.md'
    plan = audit.read_spec(path, 'verification', 'Block')
    gap = {'id': 'M2', 'checkpoint': 'C1', 'scenario': 'S1', 'status': 'gap',
           'outcome': 'reset', 'reason': 'Still needs an independent comparison.'}
    contract_writer(path, {**plan, 'behavior_matrix': [*plan['behavior_matrix'], gap]})
    tool = UTProject(workspace=str(project), project='ut_project', dut='Block', cfg=Config({'write_dirs': ['ut_project']}))
    summary = tool.invoke({'action': 'summary'})
    final = tool.invoke({'action': 'audit', 'phase': 'final'})
    assert summary['ok'] and summary['status'] == 'INCOMPLETE' and summary['problems'] == []
    assert final['error_code'] == 'UT_DELIVERY_MATRIX_GAP'
    assert final['observed']['gaps'] == summary['matrix_gaps'] == [gap]
    assert summary['targeted_conflicts'] == []


def test_review_rejects_non_mapping_reviews_without_an_attribute_error(
        monkeypatch, tmp_path, prerequisite_audits):
    """A malformed reviews field stays a located contract failure instead of crashing the phase."""
    data = report_data()
    delivery_fixture(monkeypatch, data)
    prerequisite_audits()
    ctx = context(tmp_path, "review", enabled_stages=frozenset({"verification_review_and_summary"}))
    write_stage_evidence(ctx, reviews=["not", "a", "mapping"])
    result = ctx.check()
    assert result["ok"] is False and result["error_code"] == "UT_REVIEW_EVIDENCE_INVALID"
    assert result["artifact"].endswith("docs/reviews/Block-stage-evidence.md")
    assert result["next_action"]


def test_targeted_conflict_requires_current_same_source_build_and_seed(monkeypatch, tmp_path):
    """Only a recorded current targeted failure that contradicts a matching full PASS is a conflict."""
    full = checked()
    target = checked("results/targeted", order=2, status="FAIL")
    monkeypatch.setattr(audit, "current_case_runs", lambda *args, **kwargs: [(target, {NODE})])

    assert audit.targeted_conflicts(tmp_path, "Block", "ut_project", full) == [{
        "nodeid": NODE, "run": "results/targeted", "order": 2, "status": "FAIL",
         "full_run": "results/full", "full_order": 1, "full_status": "PASS", "seed": 17}]

    # A different node in the full selection used a second package. This node did not.
    full['manifest']['native_builds'] = [{'name': 'DUTOther', 'build_id': 'other',
                                          'files': {'dut/Other/__init__.py': 'other'}}]
    assert audit.targeted_conflicts(tmp_path, 'Block', 'ut_project', full)[0]['status'] == 'FAIL'
    without_builds = deepcopy(target)
    without_builds['manifest'] = {'artifacts': []}
    monkeypatch.setattr(audit, 'current_case_runs', lambda *args, **kwargs: [(without_builds, {NODE})])
    assert audit.targeted_conflicts(tmp_path, 'Block', 'ut_project', full) == []
    without_registration = deepcopy(full)
    without_registration['cases']['cases'][NODE]['native_duts'] = []
    monkeypatch.setattr(audit, 'current_case_runs', lambda *args, **kwargs: [(target, {NODE})])
    assert audit.targeted_conflicts(tmp_path, 'Block', 'ut_project', without_registration) == []
    setup_error = deepcopy(target)
    setup_error['cases']['cases'][NODE].update(status='ERROR', native_duts=[])
    monkeypatch.setattr(audit, 'current_case_runs', lambda *args, **kwargs: [(setup_error, {NODE})])
    assert audit.targeted_conflicts(tmp_path, 'Block', 'ut_project', full)[0]['status'] == 'ERROR'

    for change in ({"seed": 18}, {"source": "source-b"}, {"build_id": "build-b"}):
        mismatch = checked("results/targeted", order=2, status="FAIL", **change)
        monkeypatch.setattr(audit, "current_case_runs",
                            lambda *args, _target=mismatch, **kwargs: [(_target, {NODE})])
        assert audit.targeted_conflicts(tmp_path, "Block", "ut_project", full) == []
    full['record']['order'] = 3
    older = checked("results/targeted", order=1, status="FAIL")
    monkeypatch.setattr(audit, "current_case_runs", lambda *args, **kwargs: [(older, {NODE})])
    assert audit.targeted_conflicts(tmp_path, "Block", "ut_project", full) == []
    older['published'] = 5
    assert audit.targeted_conflicts(tmp_path, 'Block', 'ut_project', full)[0]['status'] == 'FAIL'


def test_delivery_data_surfaces_matrix_gaps_and_keeps_full_counts(monkeypatch, tmp_path):
    """Summary and review consume one status that cannot hide an active mandatory matrix gap."""
    root = tmp_path / "ut_project"
    write_contract(root / 'docs/spec/design/Block.md', {
        'kind': 'design', 'dut': 'Block', 'behavior_groups': [{'id': 'G1', 'requirements': ['R1']}],
        'checkpoints': [{'id': 'C1', 'requirement': 'R1', 'comparison': 'Check cancellation after reset'}]})
    write_contract(root / "docs/spec/verification/Block.md", {
        "kind": "verification", "dut": "Block",
        "behavior_matrix": [{"id": "M1", "checkpoint": "C1", "scenario": "S1", "outcome": "reset cancel", "status": "gap",
                             "reason": "Reset contract is not confirmed"}],
        "scenarios": [{"id": "S1", "requirement": "R1"}],
    })
    write_contract(root / "docs/reviews/Block-static-review.md", {
        "kind": "static_review", "dut": "Block", "candidates": []})
    source = root / "dut/Block/__init__.py"
    source.parent.mkdir(parents=True)
    source.write_text('"""Synthetic native identity fixture."""\n')
    full = checked()
    full["manifest"]["artifacts"][0]["build"]["files"] = {str(source): "synthetic"}
    full["cases"]["cases"][NODE]["native_duts"] = [{"class": "DUTBlock", "source": str(source)}]
    requirements = {"R1": {"id": "R1", "basis": "confirmed", "source": "inputs/interface.md"}}
    monkeypatch.setattr(audit, "contracts", lambda *args: (root, requirements))
    monkeypatch.setattr(audit, "verification_plan",
                        lambda *args: {"S1": {"id": "S1", "requirement": "R1", "status": "active"}})
    monkeypatch.setattr(audit, "current_run", lambda *args, **kwargs: full)
    monkeypatch.setattr(audit, "current_case_runs", lambda *args, **kwargs: [])
    monkeypatch.setattr(audit, "scan_current_issues", lambda *args, **kwargs: ([], []))
    monkeypatch.setattr(audit, "non_verifying_cases", lambda *args, **kwargs: [])
    empty_native = {metric: {"state": "not_collected", "coverage": None, "hit": 0, "found": 0}
                    for metric in ("line", "branch", "toggle")}
    empty_native.update({"review": {"state": "missing"}, "targets": {
        metric: {"threshold": None, "state": "not_collected", "effective_coverage": None,
                 "justified_points": 0, "optional_points": 0}
        for metric in ("line", "branch", "toggle")}})
    monkeypatch.setattr("toffee_ut.simulation.native_coverage.coverage_data", lambda *args, **kwargs: deepcopy(empty_native))

    data = audit.delivery_data(tmp_path, "Block", "ut_project")
    assert data["matrix_gaps"] == [{"id": "M1", "checkpoint": "C1", "status": "gap", "scenario": "S1", "outcome": "reset cancel",
                                    "reason": "Reset contract is not confirmed"}]
    assert data["tests"] == {"PASS": 1}
    assert data["status"] == "INCOMPLETE"
    assert data['progress']['percent'] is None and data['checkpoints']['C1']['status'] == 'INCOMPLETE'
    assert "- 必须比较但仍缺失的矩阵项：" in render_summary(data)
    assert data["targeted_conflicts"] == []


def test_final_counts_come_from_current_delivery_without_stage_work(
        monkeypatch, project, prerequisite_audits, attach_batch_checker):
    """Only the current full-run gate can publish delivery counts."""
    from toffee_ut.checkers import ToffeeUTDeliveryChecker

    data = report_data()
    delivery_fixture(monkeypatch, data)
    prerequisite_audits()
    ctx = context(project, "final")
    write_summary_files(ctx, data)
    checker = attach_batch_checker(ToffeeUTDeliveryChecker("final", dut="Block"))
    monkeypatch.setattr(checker, "context", lambda: ctx)
    assert checker.do_check(is_complete=True)[0]
    assert "[PASS: 1 | CASE: 0]" in checker.get_stage().title()
    data["problems"].append("native_line_coverage_review_stale")
    passed, result = checker.do_check(is_complete=True)
    assert not passed and result["error_code"] == "UT_FINAL_NATIVE_COVERAGE"
    assert "PASS:" not in checker.get_stage().title()


def test_final_allows_honest_fail_but_blocks_conflicts(
        monkeypatch, tmp_path, prerequisite_audits):
    """Delivery may report FAIL/INCOMPLETE, yet contradictory targeted evidence still closes the gate."""
    state = {"data": report_data()}
    delivery_fixture(monkeypatch, state["data"])
    prerequisite_audits()
    ctx = context(tmp_path, "final")
    write_summary_files(ctx, state["data"])
    monkeypatch.setattr(audit, "delivery_data", lambda *args, **kwargs: state["data"])
    assert ctx.check()["ok"] is True

    failing = deepcopy(state["data"])
    failing.update(status="FAIL", tests={"FAIL": 1}, failing_nodes=[NODE])
    failing["case_details"][NODE]["status"] = "FAIL"
    state["data"] = failing
    write_summary_files(ctx, failing)
    result = ctx.check()
    assert result["ok"] is True and result["verification_status"] == "FAIL"

    # The recorded role is authoritative even without an explicit verification label.
    failing["case_details"][NODE]["selftest"] = True
    write_summary_files(ctx, failing)
    result = ctx.check()
    assert not result["ok"] and result["error_code"] == "UT_FINAL_VERIFICATION_FAILURE"
    assert result["observed"]["failed_selftests"] == [NODE]
    failing["case_details"][NODE]["selftest"] = False

    failing["targeted_conflicts"] = [{"nodeid": NODE, "run": "results/targeted", "order": 2,
                                      "status": "FAIL", "full_run": "results/run-1",
                                      "full_order": 1, "full_status": "PASS", "seed": 17}]
    write_summary_files(ctx, failing)
    result = ctx.check()
    assert result["ok"] is False and result["error_code"] == "UT_DELIVERY_TARGET_CONFLICT"
