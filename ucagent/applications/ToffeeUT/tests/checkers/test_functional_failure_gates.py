"""Exercise functional FAIL acceptance with synthetic evidence, never a DUT run."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from toffee_ut.workspace.specifications import read_spec
from toffee_ut.verification_report.summary import delivery_data
from toffee_ut.checkers import ToffeeUTChecker
from toffee_ut.workspace.paths import write_json
from toffee_ut.simulation.waveform import validate_waveform_evidence as validate_production_waveform


@pytest.fixture
def functional_evidence(project, checked_evidence, attach_wave, audit_case_writer, contract_writer, monkeypatch):
    """Provide a directed raw FAIL whose sample is replayable from controlled waveform bytes."""
    root = project / "ut_project"
    checked = checked_evidence
    node, case = next(iter(checked["cases"]["cases"].items()))
    case.update(status="FAIL", roles=["api", "random"], declared_native_seed=checked["record"]["seed"])
    case["phases"]["call"]["outcome"] = "failed"
    checked["record"].update(full_selection=False, line_coverage_required=True)
    checked["manifest"]["artifacts"] = checked["manifest"]["artifacts"][:1]
    issue_path = root / "docs/bugs/open/BUG-001-CASE-001-functional/report.md"
    issue = {"kind": "issue", "run": checked["record"]["run"], "nodeids": [node],
             "classification": "rtl", "requirement": "R1", "evidence": "Controlled call-phase mismatch",
             "next_action": "Keep the assertion and request a design fix",
             "waveform_evidence": [attach_wave(node)]}
    audit_case_writer(issue_path, issue)
    review_path = root / "docs/reviews/Block-stage-evidence.md"
    contract_writer(review_path, {"kind": "stage_evidence", "dut": "Block", "reviews": {"random": {
        "source": "inputs/interface.md", "observation": "Directed random mismatch",
        "next_action": "Preserve the failing result", "strategies": [
            {"scenario": "S1", "status": "tested", "nodeid": node}]}}})

    validator = Mock(wraps=validate_production_waveform)
    monkeypatch.setattr("toffee_ut.simulation.waveform.validate_waveform_evidence", validator)
    return SimpleNamespace(workspace=project, root=root, checked=checked, node=node, case=case,
                           issue_path=issue_path, issue=issue, review_path=review_path,
                            writer=contract_writer, write_case=audit_case_writer, validator=validator)


def check_gate(evidence, phase):
    """Exercise the public checker delegation without constructing or advancing a Mission."""
    checker = ToffeeUTChecker(phase=phase, dut="Block")
    checker.set_workspace(str(evidence.workspace))
    return checker.do_check()


@pytest.mark.parametrize('phase', ['api_tests', 'random', 'case_batch'])
@pytest.mark.parametrize('status', ['PASS', 'FAIL'])
def test_same_class_from_other_package_cannot_earn_credit(functional_evidence, phase, status):
    """The recorded case and build may agree and still use the wrong DUT."""
    evidence = functional_evidence
    other = evidence.root / 'dut/Other/__init__.py'
    other.parent.mkdir()
    other.write_text('class DUTBlock: pass\n')
    evidence.case['status'] = status
    evidence.case['phases']['call']['outcome'] = 'passed' if status == 'PASS' else 'failed'
    evidence.case['native_duts'][0]['source'] = str(other)
    evidence.checked['manifest']['artifacts'][0]['build']['files'] = {str(other): 'fixture'}
    passed, result = check_gate(evidence, phase)
    assert not passed and 'dut/Block/__init__.py' in result['error'], result
    # Isolate delivery registration from the independent CASE waveform validation.
    evidence.issue_path.unlink()
    evidence.checked['record']['full_selection'] = True
    evidence.checked['record']['line_coverage_required'] = False
    data = delivery_data(evidence.workspace, 'Block', 'ut_project')
    assert data['unregistered_cases'] == [evidence.node] and data['status'] != 'PASS'
    assert data['native_coverage']['line']['found'] == 0


@pytest.mark.parametrize("phase", ["api_tests", "random"])
@pytest.mark.parametrize('index_only', [False, True])
def test_confirmed_rtl_fail_is_executed_without_changing_raw_verdict(functional_evidence, phase, index_only):
    """Valid directed failures need no complete selection, coverage goal or residual closure."""
    evidence = functional_evidence
    if index_only:
        manifest = evidence.checked['manifest']
        build = manifest['artifacts'].pop()['build']
        build['simulator'] = 'uvs'
        manifest['native_builds'] = [build]
        evidence.case['native_duts'][0]['simulator'] = 'uvs'
        evidence.checked['record']['line_coverage_required'] = False
    design_path = evidence.root / "docs/spec/design/Block.md"
    design = read_spec(design_path, "design", "Block")
    design["requirements"].append({**design["requirements"][0], "id": "R2", "basis": "open",
                                   "next_action": "Clarify this separate requirement"})
    evidence.writer(design_path, design)
    plan_path = evidence.root / "docs/spec/verification/Block.md"
    plan = read_spec(plan_path, "verification", "Block")
    plan["scenarios"].append({**plan["scenarios"][0], "id": "S2", "requirement": "R2",
                              "status": "deferred", "reason": "Not part of this directed selection"})
    evidence.writer(plan_path, plan)
    if phase == "random":
        review = read_spec(evidence.review_path, "stage_evidence", "Block")
        review["reviews"]["random"]["strategies"].append(
            {"scenario": "S2", "status": "not-applicable", "reason": "Await a confirmed input domain"})
        evidence.writer(evidence.review_path, review)
    original = deepcopy(evidence.checked)
    passed, result = check_gate(evidence, phase)
    assert passed, result
    evidence.validator.assert_called_once_with(str(evidence.workspace), "ut_project", "Block", evidence.checked,
                                               [evidence.node], evidence.issue["waveform_evidence"])
    assert evidence.checked == original and evidence.case["status"] == "FAIL"


REJECTION_REASONS = {
    "unconfirmed": ("RTL issue", "已确认"),
    "verification": ("验证基础设施", "verification"),
    "missing_issue": ("CASE 报告", "case report", "RTL issue"),
    "closed_issue": ("RTL issue", "closed"),
    "historical_issue": ("RTL issue", "历史"),
    "other_issue_node": ("RTL issue",),
    "inferred_requirement": ("已确认", "confirmed requirement"),
    "missing_waveform": ("waveform",),
    "missing_analysis": ("analysis",),
    "wrong_value": ("mismatch", "values", "取值"),
    "ERROR": ("状态", "已执行结果", "executed result", "status"),
    "INCOMPLETE": ("状态", "已执行结果", "executed result", "status"),
    "UNCERTAIN": ("状态", "已执行结果", "executed result", "status"),
    "missing_native": ("native", "原生"),
    "other_native_class": ("native", "原生"),
    "unmanifested_source": ("native", "原生"),
    "other_manifest_class": ("native", "原生"),
    "missing_manifest": ("native", "原生"),
    "wrong_role": ("API 用例", "API case", "random 标记", "random marker"),
    "wrong_scenario": ("场景", "scenario"),
    "missing_scenario": ("场景", "scenario"),
    "selftest": ("selftest", "API 用例"),
    "other_dut": ("DUT",),
}


@pytest.mark.parametrize("phase", ["api_tests", "random"])
@pytest.mark.parametrize("invalid", [
    "unconfirmed", "verification", "missing_issue", "closed_issue", "historical_issue", "other_issue_node",
    "inferred_requirement", "missing_waveform", "missing_analysis", "wrong_value", "ERROR", "INCOMPLETE", "UNCERTAIN",
    "missing_native", "other_native_class", "unmanifested_source", "other_manifest_class", "missing_manifest",
    "wrong_role", "wrong_scenario", "missing_scenario", "selftest", "other_dut",
])
def test_unproved_or_infrastructure_failures_are_not_functional_credit(functional_evidence, phase, invalid):
    """A raw FAIL or an issue's rtl label alone must never waive the established prerequisites."""
    evidence = functional_evidence
    if invalid in {"unconfirmed", "verification"}:
        evidence.issue["classification"] = invalid
    elif invalid == "missing_issue":
        evidence.issue_path.unlink()
    elif invalid == "closed_issue":
        destination = evidence.root / "docs/bugs/closed" / evidence.issue_path.parent.name
        destination.parent.mkdir(parents=True, exist_ok=True)
        evidence.issue_path.parent.rename(destination)
    elif invalid == "historical_issue":
        evidence.issue["run"] = "results/another-run"
    elif invalid == "other_issue_node":
        evidence.issue["nodeids"] = ["tests/other.py::test_other"]
    elif invalid == "inferred_requirement":
        path = evidence.root / "docs/spec/design/Block.md"
        design = read_spec(path, "design", "Block")
        design["requirements"][0].update(basis="inferred", next_action="Find an independent source")
        evidence.writer(path, design)
    elif invalid == "missing_waveform":
        evidence.issue.pop("waveform_evidence")
    elif invalid == "missing_analysis":
        evidence.issue["waveform_evidence"][0]["analysis"] = ""
    elif invalid == "wrong_value":
        evidence.issue["waveform_evidence"][0]["values"]["TOP.response"] = "10zx"
    elif invalid in {"ERROR", "INCOMPLETE", "UNCERTAIN"}:
        evidence.case["status"] = invalid
    elif invalid == "missing_native":
        evidence.case["native_duts"] = []
    elif invalid == "other_native_class":
        evidence.case["native_duts"][0]["class"] = "DUTOther"
    elif invalid == "unmanifested_source":
        evidence.case["native_duts"][0]["source"] = str(evidence.root / "dut/Other/__init__.py")
    elif invalid == "other_manifest_class":
        evidence.checked["manifest"]["artifacts"][0]["build"]["name"] = "DUTOther"
    elif invalid == "missing_manifest":
        evidence.checked["manifest"]["artifacts"] = []
    elif invalid == "wrong_role":
        evidence.case["roles"] = []
    elif invalid == "wrong_scenario":
        evidence.case["scenarios"] = ["unknown"]
    elif invalid == "missing_scenario":
        evidence.case["scenarios"] = []
    elif invalid == "selftest":
        evidence.case["selftest"] = True
    elif invalid == "other_dut":
        evidence.checked["record"]["dut"] = "Other"
    if invalid not in {"missing_issue", "closed_issue"}:
        evidence.write_case(evidence.issue_path, evidence.issue)
    passed, result = check_gate(evidence, phase)
    assert not passed, (invalid, result)
    assert isinstance(result, dict) and result["ok"] is False
    assert result.get("error_code") and result.get("error") and result.get("next_action"), result
    message = f"{result['error']} {result.get('detail', '')}"
    assert any(reason in message for reason in REJECTION_REASONS[invalid]), (invalid, result)
    if invalid in {"missing_waveform", "missing_analysis", "wrong_value"}:
        evidence.validator.assert_called_once()


@pytest.mark.parametrize('body', ['pass', 'assert True', 'return None'])
def test_random_pass_needs_an_implemented_test(functional_evidence, body):
    """A random-only task cannot count a passing empty test with a native registration."""
    evidence = functional_evidence
    evidence.case['status'] = 'PASS'
    evidence.case['phases']['call']['outcome'] = 'passed'
    (evidence.root / evidence.node.partition('::')[0]).write_text(f'def test_value():\n    {body}\n')
    passed, result = check_gate(evidence, 'random')
    assert not passed and result['observed']['vacuous_nodes'] == [evidence.node], result


def test_random_fail_still_requires_the_declared_native_seed(functional_evidence):
    """Validated root-cause evidence cannot compensate for a wrong random seed."""
    evidence = functional_evidence
    evidence.case["declared_native_seed"] += 1
    assert not check_gate(evidence, "random")[0]
    evidence.validator.assert_not_called()


@pytest.mark.parametrize("phase", ["api_tests", "random"])
def test_existing_pass_path_needs_no_issue_or_waveform_exception(functional_evidence, phase):
    """Ordinary functional PASS keeps the existing stage conditions without new evidence fields."""
    evidence = functional_evidence
    evidence.case["status"] = "PASS"
    evidence.case["phases"]["call"]["outcome"] = "passed"
    evidence.issue_path.unlink()
    passed, result = check_gate(evidence, phase)
    assert passed, result
    evidence.validator.assert_not_called()


@pytest.mark.parametrize("phase,role", [("env_selftest", "envcheck"), ("model_fixture", "modelcheck"),
                                       ("mock_tests", "mockcheck")])
def test_infrastructure_selftests_still_require_pass(functional_evidence, phase, role):
    """An rtl issue must not provide a FAIL exception for environment, model or Mock facilities."""
    evidence = functional_evidence
    evidence.case.update(selftest=True, roles=[role])
    assert not check_gate(evidence, phase)[0]
    evidence.case["status"] = "PASS"
    evidence.case["phases"]["call"]["outcome"] = "passed"
    assert check_gate(evidence, phase)[0]
    evidence.validator.assert_not_called()


def test_mock_batch_rejects_an_empty_component_batch(functional_evidence):
    """A mockcheck PASS alone cannot substitute for a real Mock component batch."""
    evidence = functional_evidence
    evidence.case.update(selftest=True, roles=["mockcheck"], status="PASS")
    evidence.case["phases"]["call"]["outcome"] = "passed"
    passed, result = check_gate(evidence, "mock_batch")
    assert not passed and result["error_code"] == "UT_MOCK_BATCH_NO_COMPONENTS"
    assert result["next_action"]


@pytest.mark.parametrize("phase", ["api_tests", "random"])
def test_timeline_only_receipt_cannot_give_functional_credit(functional_evidence, phase):
    """An incomplete timeline cannot substitute for replayable waveform fields."""
    evidence = functional_evidence
    sample, = evidence.issue["waveform_evidence"]
    payload = {"dut": "Block", "project": "ut_project", "nodeid": evidence.node,
               "run": evidence.checked["record"]["run"],
               "timeline": [{"time": sample["at_time"], "values": sample["values"]}]}
    reference = "results/waveform-evidence/synthetic.json"
    write_json(evidence.root / reference, payload)
    evidence.issue["waveform_evidence"] = [{"nodeid": evidence.node, "receipt": reference,
                                            "at_time": sample["at_time"], "analysis": sample["analysis"]}]
    evidence.write_case(evidence.issue_path, evidence.issue)
    passed, result = check_gate(evidence, phase)
    assert not passed, result
    assert evidence.case["status"] == "FAIL"
    evidence.validator.assert_called_once()


@pytest.mark.parametrize("sample", ["missing", "borrowed", "correct"])
def test_each_case_report_needs_its_own_waveinfo_evidence(functional_evidence, attach_wave, sample):
    """Separate CASE reports cannot borrow another failing node's waveform, even with identical bytes."""
    evidence = functional_evidence
    other = evidence.node + "[second]"
    evidence.checked["cases"]["cases"][other] = deepcopy(evidence.case)
    evidence.checked["cases"]["cases"][other]["waveforms"] = []
    other_sample = attach_wave(other, "second.vcd")
    second = deepcopy(evidence.issue)
    second["nodeids"] = [other]
    if sample == "correct":
        second["waveform_evidence"] = [other_sample]
    elif sample == "borrowed":
        second["waveform_evidence"] = [{**second["waveform_evidence"][0], "nodeid": other}]
    else:
        second.pop("waveform_evidence")
    evidence.write_case(evidence.root / "docs/bugs/open/BUG-001-CASE-002-second/report.md", second)
    passed, result = check_gate(evidence, "api_tests")
    assert passed == (sample == "correct"), result
    assert evidence.validator.call_count == 2
    assert all(case["status"] == "FAIL" for case in evidence.checked["cases"]["cases"].values())


@pytest.mark.parametrize("phase", ["api_tests", "random"])
def test_directed_stage_requires_case_report_naming_for_current_failures(functional_evidence, phase):
    """Directed functional FAIL credit uses the same one-CASE-per-node report gate as delivery."""
    evidence = functional_evidence
    legacy = evidence.root / "docs/bugs/open/legacy-directed.md"
    evidence.writer(legacy, evidence.issue)
    evidence.issue_path.unlink()
    evidence.issue_path.with_name('original.log').unlink()
    evidence.issue_path.parent.rmdir()
    original = legacy.read_bytes()
    passed, result = check_gate(evidence, phase)
    assert not passed and ("CASE 报告" in result["error"] or "case reports" in result.get("detail", ""))
    assert legacy.read_bytes() == original
    evidence.validator.assert_not_called()


@pytest.mark.parametrize("phase", ["api_tests", "random"])
def test_duplicate_current_open_case_reports_cannot_waive_a_failure(functional_evidence, phase):
    """The same run/node cannot be registered twice as a current open classification."""
    evidence = functional_evidence
    evidence.write_case(evidence.root / "docs/bugs/open/BUG-001-CASE-002-facility/report.md", {
        **evidence.issue, "classification": "verification", "evidence": "Known checker decoding error"})
    passed, result = check_gate(evidence, phase)
    assert not passed
    message = f"{result['error']} {result.get('detail', '')}"
    assert "already registered" in message or "登记为本轮开放的当前分类" in message
    assert evidence.validator.call_count == 1


def test_delivery_uses_the_same_rtl_waveinfo_validation(functional_evidence):
    """Sharing attribution must preserve the existing delivery verdict and evidence checks."""
    evidence = functional_evidence
    assert delivery_data(evidence.workspace, "Block", "ut_project")["status"] == "FAIL"
    evidence.validator.assert_called_once()
    evidence.issue.pop("waveform_evidence")
    evidence.write_case(evidence.issue_path, evidence.issue)
    with pytest.raises(ValueError, match="waveform_evidence"):
        delivery_data(evidence.workspace, "Block", "ut_project")


@pytest.mark.parametrize("phase", ["api_tests", "random"])
@pytest.mark.parametrize("body", [
    'pytest.fail("pending implementation")',
    'assert False, "pending implementation"',
    'raise AssertionError("pending implementation")',
])
def test_rtl_issue_cannot_give_failure_only_templates_functional_execution_credit(functional_evidence, phase, body):
    """The RTL FAIL exception must retain the implemented-test gate's known-empty-body safeguard."""
    evidence = functional_evidence
    path = evidence.root / "testbenches/block/tests/test_contract.py"
    path.write_text('import pytest\n@pytest.mark.scenario("S1")\n'
                    'def test_value(env):\n    ' + body + '\n')
    passed, result = check_gate(evidence, phase)
    assert not passed, "The new functional FAIL exception credited a known failure-only template"
    assert ("failure-only" in result["error"] or "仅失败占位" in result["error"])
    assert "test_value" in result["error"]
    assert evidence.case["status"] == "FAIL"


@pytest.mark.parametrize("phase", ["api_tests", "random"])
def test_directed_functional_failure_does_not_require_unselected_templates_implemented(functional_evidence, phase):
    """An unrelated template must not turn a directed API check into a full implementation gate."""
    evidence = functional_evidence
    path = evidence.root / "testbenches/block/tests/test_contract.py"
    path.write_text('import pytest\n@pytest.mark.scenario("S1")\n'
                    'async def test_value(env):\n    await env.check_transaction()\n'
                    '    pytest.fail("actual mismatch")\n'
                    'def test_pending(env):\n    pytest.fail("pending implementation")\n')
    passed, result = check_gate(evidence, phase)
    assert passed, result
    assert evidence.case["status"] == "FAIL"


@pytest.mark.parametrize("phase", ["api_tests", "random"])
@pytest.mark.parametrize("real_work", [False, True])
def test_functional_failure_identity_handles_class_and_separator_in_parameter_id(functional_evidence, phase, real_work):
    """Class/parameter nodeids use the same narrow template identity as batch implementation checks."""
    evidence = functional_evidence
    path = evidence.root / "testbenches/block/tests/test_contract.py"
    body = '        await env.check_transaction()\n' if real_work else ''
    path.write_text('import pytest\nclass TestQueue:\n    @pytest.mark.scenario("S1")\n'
                    '    async def test_value(self, env):\n' + body +
                    '        pytest.fail("recorded failure")\n')
    old = evidence.node
    evidence.node = old.partition("::")[0] + "::TestQueue::test_value[left::right]"
    evidence.checked["cases"]["cases"] = {evidence.node: evidence.case}
    evidence.issue["nodeids"] = [evidence.node]
    evidence.issue["waveform_evidence"][0]["nodeid"] = evidence.node
    evidence.write_case(evidence.issue_path, evidence.issue)
    review = read_spec(evidence.review_path, "stage_evidence", "Block")
    review["reviews"]["random"]["strategies"][0]["nodeid"] = evidence.node
    evidence.writer(evidence.review_path, review)
    passed, result = check_gate(evidence, phase)
    assert passed == real_work, result
    assert evidence.case["status"] == "FAIL"
    if real_work:
        evidence.validator.assert_called_once()
    else:
        evidence.validator.assert_not_called()
