"""Exercise the execution-phase gates with controlled run receipts, never a native DUT."""

from copy import deepcopy

import pytest

from toffee_ut.workspace.specifications import read_spec
from toffee_ut.checkers.rules import execution, random_tests
from toffee_ut.checkers.project_audit import StageCheckContext


def make_context(project, monkeypatch, phase, runs=()):
    """Build the real stage context with the controlled current cases."""
    batches = [item if isinstance(item, tuple) else (item, item["cases"]["cases"]) for item in runs]
    monkeypatch.setattr(execution, "current_case_runs", lambda *args, **kwargs: batches)
    return StageCheckContext(str(project), "ut_project", "Block", phase)


@pytest.fixture
def two_scenarios(project, contract_writer):
    """Declare a second active scenario so batch and random coverage are distinguishable."""
    path = project / "ut_project/docs/spec/verification/Block.md"
    specification = read_spec(path, "verification", "Block")
    specification["scenarios"].append({**specification["scenarios"][0], "id": "S2"})
    specification['behavior_matrix'].append({**specification['behavior_matrix'][0], 'id': 'M2', 'scenario': 'S2'})
    contract_writer(path, specification)
    return project


@pytest.fixture
def run_case(checked_evidence):
    """Edit the controlled case population without inventing a second native run."""
    def configure(nodes=None, **changes):
        """Replace case identities and fields on the existing recorded run fixture."""
        template = next(iter(checked_evidence["cases"]["cases"].values()))
        values = {}
        for node in nodes or [next(iter(checked_evidence["cases"]["cases"]))]:
            case = deepcopy(template)
            case.setdefault("phases", {}).setdefault("call", {})["outcome"] = "passed"
            case.update(changes)
            values[node] = case
        checked_evidence["cases"]["cases"] = values
        return values
    return configure


def test_env_selftest_requires_a_current_nonvacuous_pass(project, checked_evidence, run_case, monkeypatch):
    """A marker alone cannot replace an executed environment self-test."""
    cases = run_case(selftest=True, roles=["envcheck"], status="PASS")
    case, = cases.values()
    context = make_context(project, monkeypatch, "env_selftest", [checked_evidence])
    result = execution.env_selftest(context)
    assert result == {"ok": True, "phase": "env_selftest", "role": "envcheck", "cases": 1}

    case["status"] = "FAIL"
    result = execution.env_selftest(context)
    assert not result["ok"] and result["phase"] == "env_selftest"
    assert result["error_code"] == "UT_ENVCHECK_SELFTEST_FAILED"
    assert result["next_action"]

    case.update(status="PASS", roles=["modelcheck"])
    result = execution.env_selftest(context)
    assert not result["ok"] and result["error_code"] == "UT_ENVCHECK_SELFTEST_MISSING"

    case["roles"] = ["envcheck"]
    path = project / "ut_project/testbenches/block/tests/test_contract.py"
    path.write_text('import pytest\n@pytest.mark.selftest\n@pytest.mark.envcheck\n'
                    '@pytest.mark.scenario("S1")\ndef test_value():\n    pass\n')
    result = execution.env_selftest(context)
    assert not result["ok"] and result["error_code"] == "UT_ENVCHECK_SELFTEST_VACUOUS"
    assert "test_value" in result["error"]


def test_mock_selftests_and_each_discovered_component(project, checked_evidence, monkeypatch):
    """Component batches use the same source names and current mockcheck PASS evidence."""
    bench = project / "ut_project/testbenches/block"
    result = execution.mock_batch(make_context(project, monkeypatch, "mock_batch", [checked_evidence]))
    assert not result["ok"] and result["error_code"] == "UT_MOCK_BATCH_NO_COMPONENTS"
    (bench / "mock_bus.py").write_text('"""Controlled stand-in used only by its self-test."""\n')
    path = bench / "tests/test_mock_bus.py"
    path.write_text('import pytest\n@pytest.mark.selftest\n@pytest.mark.mockcheck\n'
                    'def test_mock_bus():\n    actual = int("1")\n    assert actual == 1\n')
    node = "testbenches/block/tests/test_mock_bus.py::test_mock_bus"
    template = next(iter(checked_evidence["cases"]["cases"].values()))
    case = {**deepcopy(template), "selftest": True, "roles": ["mockcheck"], "status": "PASS"}
    checked_evidence["cases"]["cases"] = {node: case}

    tests = make_context(project, monkeypatch, "mock_tests", [checked_evidence])
    assert execution.mock_tests(tests) == {"ok": True, "phase": "mock_tests",
                                           "role": "mockcheck", "cases": 1}
    batch = make_context(project, monkeypatch, "mock_batch", [checked_evidence])
    assert execution.mock_batch_items(batch) == (["mock_bus"], ["mock_bus"])
    assert execution.mock_batch(batch) == {"ok": True, "phase": "mock_batch",
                                           "components": 1, "cases": 1}
    from toffee_ut.checkers import ToffeeUTExecutionBatchChecker

    checker = ToffeeUTExecutionBatchChecker("mock_batch", dut="Block").set_workspace(str(project))
    assert checker._current_items() == (["mock_bus"], ["mock_bus"])

    case["status"] = "FAIL"
    assert not execution.mock_tests(tests)["ok"]
    result = execution.mock_batch(batch)
    assert not result["ok"] and result["error_code"] == "UT_MOCKCHECK_SELFTEST_FAILED"
    case["status"] = "PASS"
    (bench / "mock_queue.py").write_text('"""Second stand-in without a selftest entry."""\n')
    result = execution.mock_batch(batch)
    assert not result["ok"] and result["error_code"] == "UT_MOCK_BATCH_INCOMPLETE"
    assert result["observed"]["missing_components"] == ["mock_queue"]
    (bench / "mock_queue.py").unlink()


def test_model_fixture_cannot_hide_one_failing_self_test(project, checked_evidence, monkeypatch):
    """Every matching modelcheck self-test must pass, not merely one of them."""
    base = "testbenches/block/tests/test_contract.py::test_value"
    template = next(iter(checked_evidence["cases"]["cases"].values()))
    first = {**deepcopy(template), "selftest": True, "roles": ["modelcheck"], "status": "PASS"}
    second = deepcopy(first)
    checked_evidence["cases"]["cases"] = {base + "[one]": first, base + "[two]": second}
    context = make_context(project, monkeypatch, "model_fixture", [checked_evidence])
    assert execution.model_fixture(context)["ok"]

    second["status"] = "FAIL"
    result = execution.model_fixture(context)
    assert not result["ok"] and result["error_code"] == "UT_MODELCHECK_SELFTEST_FAILED"
    assert result["observed"]["failing_total"] == 1

    first["roles"] = second["roles"] = ["envcheck"]
    result = execution.model_fixture(context)
    assert not result["ok"] and result["error_code"] == "UT_MODELCHECK_SELFTEST_MISSING"


def test_api_smoke_accepts_one_scenario_but_checks_all_current_api_nodes(
        two_scenarios, checked_evidence, run_case, monkeypatch):
    """One targeted result is sufficient. A second invalid API result still blocks."""
    checked_evidence["record"]["full_selection"] = False
    cases = run_case(roles=["api"], selftest=False, status="PASS", scenarios=["S1"])
    context = make_context(two_scenarios, monkeypatch, "api_tests", [checked_evidence])
    assert context.check()["cases"] == 1
    node, case = next(iter(cases.items()))
    other = node + "[other]"
    cases[other] = {**case, "scenarios": ["unknown"]}
    result = context.check()
    assert not result["ok"] and result["error_code"] == "UT_API_TESTS_INVALID"
    assert result["observed"]["problems"][0]["nodeid"] == other
    assert "scenario" in result["next_action"]
    cases[other]["scenarios"] = ["S2"]
    assert context.check()["cases"] == 2


@pytest.mark.parametrize("variant", ["pass", "fail"])
def test_api_tests_require_native_scenario_links_and_reject_unattributed_fail(project, checked_evidence, monkeypatch, variant):
    """Both API verdicts need this DUT's scenario identity and a manifest build, including native_builds."""
    case = next(iter(checked_evidence["cases"]["cases"].values()))
    case.update(roles=["api"], selftest=False, status="PASS")
    case["phases"]["call"]["outcome"] = "passed"
    artifact, = [row for row in checked_evidence["manifest"]["artifacts"] if row["kind"] == "native"]
    checked_evidence["manifest"]["artifacts"].remove(artifact)
    checked_evidence["manifest"]["native_builds"] = [artifact["build"]]
    context = make_context(project, monkeypatch, "api_tests", [checked_evidence])
    assert execution.api_tests(context)["ok"]

    case["scenarios"] = []
    result = execution.api_tests(context)
    assert not result["ok"] and result["error_code"] == "UT_API_TESTS_INVALID"
    assert result["observed"]["problems"][0]["problem"] == "scenario_link"

    case["scenarios"] = ["S1"]
    native_duts = deepcopy(case["native_duts"])
    case["native_duts"] = []
    result = execution.api_tests(context)
    assert not result["ok"] and result["error_code"] == "UT_API_TESTS_INVALID"
    assert result["observed"]["problems"][0]["problem"] == "native_build"

    case["native_duts"] = native_duts
    native_duts[0]['simulator'] = 'verilator'
    artifact['build']['simulator'] = 'vcs'
    result = execution.api_tests(context)
    assert not result['ok'] and result['observed']['problems'][0]['problem'] == 'native_build'
    artifact['build']['simulator'] = 'verilator'
    assert execution.api_tests(context)['ok']
    if variant == "fail":
        case["status"] = "FAIL"
        case["phases"]["call"]["outcome"] = "failed"
        result = execution.api_tests(context)
        assert not result["ok"] and result["error_code"] == "UT_API_TESTS_INVALID"
        assert "open RTL issue" in result["error"]
    else:
        case["status"] = "ERROR"
        result = execution.api_tests(context)
        assert not result["ok"] and result["error_code"] == "UT_API_TESTS_INVALID"


def test_templates_allow_explicit_failure_but_reject_silent_empty(project, two_scenarios, monkeypatch):
    """A named placeholder may wait for implementation; pass and constant-only bodies may not."""
    path = project / "ut_project/testbenches/block/tests/test_contract.py"
    context = make_context(project, monkeypatch, "templates")

    def write(body, marker='"S1", "S2"'):
        path.write_text(f'import pytest\n@pytest.mark.scenario({marker})\n'
                        f'def test_value():\n    {body}\n')

    write('pytest.fail("pending implementation")')
    # A missing run history must not make the offline literal template check fail.
    monkeypatch.setattr(execution, "current_case_runs", lambda *args, **kwargs: [])
    assert execution.templates(context)["ok"]

    write('assert False, "Not implemented"')
    assert execution.templates(context)["ok"]

    write("pass")
    result = execution.templates(context)
    assert not result["ok"] and result["error_code"] == "UT_TEMPLATE_SILENT_EMPTY"
    assert "test_value" in result["error"]

    write("assert True")
    result = execution.templates(context)
    assert not result["ok"] and result["error_code"] == "UT_TEMPLATE_SILENT_EMPTY"

    write('pytest.fail("pending implementation")', marker='"S1"')
    result = execution.templates(context)
    assert not result["ok"] and result["error_code"] == "UT_TEMPLATE_SCENARIOS_MISSING"
    assert result["observed"]["missing_scenarios"] == ["S2"]


def test_case_batch_requires_current_native_execution(project, checked_evidence, run_case, monkeypatch):
    """Static implemented entries do not replace a current executed functional result."""
    context = make_context(project, monkeypatch, "case_batch")
    result = execution.case_batch(context)
    assert not result["ok"] and result["error_code"] == "UT_CASE_BATCH_RUN_INCOMPLETE"

    case, = run_case(selftest=False, scenarios=["S1"], status="PASS").values()
    case["roles"] = ["api"]
    context = make_context(project, monkeypatch, "case_batch", [checked_evidence])
    assert execution.case_batch_items(context) == (["S1"], ["S1"])
    result = execution.case_batch(context)
    assert result == {"ok": True, "phase": "case_batch", "scenarios": 1, "cases": 1}

    native_duts = deepcopy(case["native_duts"])
    case["native_duts"] = []
    result = execution.case_batch(make_context(project, monkeypatch, "case_batch", [checked_evidence]))
    assert not result["ok"] and result["error_code"] == "UT_CASE_BATCH_NATIVE_MISSING"
    assert result["observed"]["unregistered_nodes"]

    case["native_duts"] = native_duts
    case["scenarios"] = ["unknown"]
    result = execution.case_batch(make_context(project, monkeypatch, "case_batch", [checked_evidence]))
    assert not result["ok"] and result["error_code"] == "UT_CASE_BATCH_UNKNOWN_SCENARIO"


def _param_marked_source():
    """Declare scenario IDs on pytest parameters instead of a literal test decorator."""
    return ('import pytest\n'
            '@pytest.mark.parametrize("value", [\n'
            '    pytest.param(1, id="one", marks=pytest.mark.scenario("S1")),\n'
            '    pytest.param(2, id="two", marks=pytest.mark.scenario("S2")),\n'
            '])\n'
            'def test_value(value):\n'
            '    actual = int("1")\n'
            '    assert actual == value\n')


def _param_cases(template, **changes):
    """Build one current functional case per parameterized node and scenario."""
    cases = {}
    for suffix, scenario in (("one", "S1"), ("two", "S2")):
        case = deepcopy(template)
        case.update(selftest=False, roles=["api"], scenarios=[scenario], status="PASS", **changes)
        case['phases']['call']['comparisons'] = {'M1' if suffix == 'one' else 'M2': 'PASS'}
        case.setdefault("phases", {}).setdefault("call", {})["outcome"] = "passed"
        cases[f"testbenches/block/tests/test_contract.py::test_value[{suffix}]"] = case
    return cases


def test_comparison_cannot_claim_another_scenario_or_hide_a_failure(two_scenarios, checked_evidence):
    """A call must compare its own matrix IDs and propagate mismatches."""
    (two_scenarios / 'ut_project/testbenches/block/tests/test_contract.py').write_text(_param_marked_source())
    case, = checked_evidence['cases']['cases'].values()
    ctx = StageCheckContext(str(two_scenarios), 'ut_project', 'Block', 'case_batch')
    for invalid in ({'M2': 'PASS'}, {'M1': 'FAIL'}, {'missing': 'PASS'}):
        case['phases']['call']['comparisons'] = invalid
        result = ctx.check()
        assert not result['ok'] and 'ut_check' in result['error']


def test_active_scenario_with_only_a_gap_still_needs_execution(project, checked_evidence, contract_writer):
    """A gap is neither a batch exemption nor a planned comparison."""
    path = project / 'ut_project/docs/spec/verification/Block.md'
    plan = read_spec(path, 'verification', 'Block')
    plan['behavior_matrix'][0].update(status='gap', reason='Unconfirmed response deadline')
    contract_writer(path, plan)
    case, = checked_evidence['cases']['cases'].values()
    call = case['phases'].pop('call')
    ctx = StageCheckContext(str(project), 'ut_project', 'Block', 'case_batch')
    assert execution.case_batch_items(ctx) == (['S1'], [])
    case['phases']['call'] = {**call, 'comparisons': {}}
    assert execution.case_batch_items(ctx) == (['S1'], ['S1'])


def test_partial_batch_title_reconciles_against_receipts_on_resume(
        two_scenarios, checked_evidence, attach_batch_checker):
    """A resumed batch keeps its denominator but loses credit for withdrawn evidence."""
    from toffee_ut.checkers import ToffeeUTExecutionBatchChecker

    (two_scenarios / 'ut_project/testbenches/block/tests/test_contract.py').write_text(_param_marked_source())
    cases = checked_evidence["cases"]["cases"]
    original = cases.copy()
    cases.clear()

    def resume():
        checker = attach_batch_checker(ToffeeUTExecutionBatchChecker("case_batch", dut="Block", batch_size=2))
        checker.on_init()
        return checker

    checker = resume()
    assert "[场景: 0/2 | 本批: 0/2]" in checker.get_stage().title()
    cases.update(original)
    assert not checker.do_check()[0]
    assert "[场景: 1/2 | 本批: 1/2]" in checker.get_stage().title()
    assert "[场景: 1/2 | 本批: 1/2]" in resume().get_stage().title()
    cases.clear()
    assert "[场景: 0/2 | 本批: 0/2]" in resume().get_stage().title()


def test_batch_advances_by_scenario_only_after_all_its_comparisons(
        two_scenarios, checked_evidence, contract_writer, attach_batch_checker):
    """Keep one scenario together across nodes and reopen it if a comparison goes missing."""
    from toffee_ut.checkers import ToffeeUTExecutionBatchChecker

    root = two_scenarios / 'ut_project'
    (root / 'testbenches/block/tests/test_contract.py').write_text(_param_marked_source())
    path = root / 'docs/spec/verification/Block.md'
    plan = read_spec(path, 'verification', 'Block')
    plan['behavior_matrix'].append({**plan['behavior_matrix'][0], 'id': 'M3', 'outcome': 'boundary'})
    contract_writer(path, plan)
    checked_evidence['record']['full_selection'] = False
    cases = checked_evidence['cases']['cases']
    node, case = next(iter(cases.items()))
    checker = attach_batch_checker(ToffeeUTExecutionBatchChecker('case_batch', dut='Block', batch_size=1))
    checker.on_init()
    title = checker.get_stage().title
    assert "[场景: 0/2 | 本批: 0/1]" in title()
    passed, result = checker.do_check()
    assert not passed and result['diagnostic']['observed']['items'] == ['S1']
    assert result['diagnostic']['observed']['missing_cells'] == ['M3']
    assert checker.batch_task.source_task_list == ['S1', 'S2']

    boundary = cases[node + '[boundary]'] = deepcopy(case)
    boundary['status'] = 'FAIL'
    boundary['phases']['call'].update(outcome='failed', comparisons={'M3': 'FAIL'})
    passed, result = checker.do_check(is_complete=True)
    assert not passed and result['diagnostic']['observed']['items'] == ['S2']
    assert result['diagnostic']['observed']['missing_cells'] == ['M2']
    assert "[场景: 1/2 | 本批: 0/1]" in title()
    cases.update(_param_cases(case))
    assert checker.do_check(is_complete=True)[0]

    assert "[场景: 2/2]" in title()
    del cases[node + '[boundary]']
    passed, result = checker.do_check(is_complete=True)
    assert not passed and result['diagnostic']['observed']['items'] == ['S1']
    assert result['diagnostic']['observed']['missing_cells'] == ['M3']
    assert "[场景: 1/2 | 本批: 0/1]" in title()


def test_parameter_marked_scenarios_rely_on_current_recorded_cases(project, two_scenarios,
                                                                 checked_evidence, monkeypatch):
    """A current recorded node may supply the scenario membership the literal scan cannot see."""
    path = project / "ut_project/testbenches/block/tests/test_contract.py"
    path.write_text(_param_marked_source())
    template = next(iter(checked_evidence["cases"]["cases"].values()))
    checked_evidence["cases"]["cases"] = _param_cases(template)

    assert execution.templates(make_context(project, monkeypatch, "templates", [checked_evidence]))["ok"]
    assert execution.case_batch(make_context(project, monkeypatch, "case_batch", [checked_evidence]))["ok"]


def test_hook_marked_scenarios_rely_on_current_recorded_cases(project, two_scenarios,
                                                           checked_evidence, monkeypatch):
    """Collection hooks are behavior, so their membership comes from the recorded run, not source text."""
    (project / "ut_project/conftest.py").write_text(
        'import pytest\n'
        'def pytest_collection_modifyitems(items):\n'
        '    for item in items:\n'
        '        item.add_marker(pytest.mark.scenario("S1"))\n'
        '        item.add_marker(pytest.mark.scenario("S2"))\n')
    path = project / "ut_project/testbenches/block/tests/test_contract.py"
    path.write_text('def test_value():\n    actual = int("1")\n    assert actual == 1\n')
    template = next(iter(checked_evidence["cases"]["cases"].values()))
    case = {**deepcopy(template), "selftest": False, "roles": ["api"],
            "scenarios": ["S1", "S2"], "status": "PASS"}
    case['phases']['call']['comparisons']['M2'] = 'PASS'
    case["phases"]["call"]["outcome"] = "passed"
    node = "testbenches/block/tests/test_contract.py::test_value"
    checked_evidence["cases"]["cases"] = {node: case}

    assert execution.templates(make_context(project, monkeypatch, "templates", [checked_evidence]))["ok"]
    assert execution.case_batch(make_context(project, monkeypatch, "case_batch", [checked_evidence]))["ok"]


def test_dynamic_marks_cannot_be_impersonated_by_selftest_or_wrong_build(project, two_scenarios,
                                                                         checked_evidence, monkeypatch):
    """Dynamic membership still needs non-selftest execution with this DUT's recorded build."""
    path = project / "ut_project/testbenches/block/tests/test_contract.py"
    path.write_text(_param_marked_source())
    template = next(iter(checked_evidence["cases"]["cases"].values()))
    cases = _param_cases(template)
    cases[next(iter(cases))]["selftest"] = True
    checked_evidence["cases"]["cases"] = cases

    # The literal parameter declarations still satisfy the template gate; a selftest
    # cannot stand in for that scenario's functional execution.
    templates = execution.templates(make_context(project, monkeypatch, "templates", [checked_evidence]))
    assert templates["ok"]
    batch = execution.case_batch(make_context(project, monkeypatch, "case_batch", [checked_evidence]))
    assert not batch["ok"] and batch["error_code"] == "UT_CASE_BATCH_RUN_INCOMPLETE"
    assert batch["observed"]["missing_scenarios"] == ["S1"]
    assert batch["observed"]["missing_cells"] == ["M1"]

    cases = _param_cases(template)
    for case in cases.values():
        case["native_duts"][0]["source"] = str(project / "dut/Other/__init__.py")
    checked_evidence["cases"]["cases"] = cases
    assert execution.templates(make_context(project, monkeypatch, "templates", [checked_evidence]))["ok"]
    result = execution.case_batch(make_context(project, monkeypatch, "case_batch", [checked_evidence]))
    assert not result["ok"] and result["error_code"] in {
        "UT_CASE_BATCH_NATIVE_MISSING", "UT_CASE_BATCH_RUN_INCOMPLETE"}


def test_random_rejects_a_foreign_native_class(project):
    """A random PASS from another DUT class is not current evidence for this DUT."""
    ctx = StageCheckContext(str(project), 'ut_project', 'Block', 'random')
    source_path = project / "ut_project/dut/Block/__init__.py"
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_text("# synthetic native package identity\n")
    source = str(source_path.resolve())
    checked = {"record": {"seed": 17}, "manifest": {"artifacts": [
        {"kind": "native", "build": {"name": "DUTBlock", "build_id": "unit", "files": {source: "sha"}}}]}}
    case = {"selftest": False, "scenarios": ["S1"], "roles": ["random"],
            "native_duts": [{"class": "DUTOther", "source": source}],
            "declared_native_seed": 17, "status": "PASS"}
    assert "身份" in random_tests._random_case_problem(ctx, "S1", checked, case)

    case["native_duts"] = [{"class": "DUTBlock", "source": source}]
    assert random_tests._random_case_problem(ctx, "S1", checked, case) is None
    outside = project / "inputs/other.py"
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_text("# another package\n")
    case["native_duts"] = [{"class": "DUTBlock", "source": str(outside.resolve())}]
    # Even when the manifest lists it, a foreign source does not belong to this package.
    checked["manifest"]["artifacts"][0]["build"]["files"][str(outside.resolve())] = "sha"
    assert "包来源" in random_tests._random_case_problem(ctx, "S1", checked, case)


def test_random_accepts_multiple_runs_and_justified_non_applicability(project, two_scenarios,
                                                                       checked_evidence, contract_writer,
                                                                       monkeypatch):
    """A review decides every scenario, may use multiple runs, and must justify inapplicability."""
    review_path = project / "ut_project/docs/reviews/Block-stage-evidence.md"
    template = next(iter(checked_evidence["cases"]["cases"].values()))
    first = deepcopy(checked_evidence)
    first["record"]["run"] = "results/random-one"
    first["record"]["seed"] = 17
    second = deepcopy(checked_evidence)
    second["record"]["run"] = "results/random-two"
    second["record"]["seed"] = 23
    node_one = "testbenches/block/tests/test_contract.py::test_value[one]"
    node_two = "testbenches/block/tests/test_contract.py::test_value[two]"
    case_one = {**deepcopy(template), "selftest": False, "roles": ["random"], "scenarios": ["S1"],
                "status": "PASS", "declared_native_seed": 17}
    case_two = {**deepcopy(template), "selftest": False, "roles": ["random"], "scenarios": ["S2"],
                "status": "PASS", "declared_native_seed": 23}
    first["cases"]["cases"] = {node_one: case_one}
    second["cases"]["cases"] = {node_two: case_two}
    review = {"kind": "stage_evidence", "dut": "Block", "reviews": {"random": {
        "source": "inputs/interface.md", "observation": "Two runs explored both scenarios",
        "next_action": "Keep the seeded evidence", "strategies": [
            {"scenario": "S1", "status": "tested", "nodeid": node_one},
            {"scenario": "S2", "status": "tested", "nodeid": node_two}]}}}
    contract_writer(review_path, review)
    context = make_context(project, monkeypatch, "random", [(first, first["cases"]["cases"]),
                                                             (second, second["cases"]["cases"])])
    result = context.check()
    assert result["ok"] and result["runs"] == ["results/random-one", "results/random-two"]

    review["reviews"]["random"]["run"] = "results/random-one"
    contract_writer(review_path, review)
    result = context.check()
    assert not result["ok"] and result["error_code"] == "UT_RANDOM_RUN_MISMATCH"

    review["reviews"]["random"].pop("run")
    review["reviews"]["random"]["strategies"] = [
        {"scenario": "S1", "status": "not-applicable", "reason": "One legal input has no random domain"},
        {"scenario": "S2", "status": "not-applicable", "reason": "The oracle is defined per fixed identity"}]
    contract_writer(review_path, review)
    assert context.check()["ok"]

    review["reviews"]["random"]["strategies"][0].pop("reason")
    contract_writer(review_path, review)
    result = context.check()
    assert not result["ok"] and result["error_code"] == "UT_RANDOM_NOT_APPLICABLE_UNJUSTIFIED"

    review["reviews"]["random"]["strategies"] = [
        {"scenario": "S1", "status": "tested", "nodeid": node_one},
        {"scenario": "S2", "status": "tested", "nodeid": node_two}]
    contract_writer(review_path, review)
    case_one["declared_native_seed"] = 18
    result = context.check()
    assert not result["ok"] and result["error_code"] == "UT_RANDOM_EVIDENCE_INVALID"
    assert result["observed"]["declared_native_seed"] == 18


def test_random_missing_review_is_a_bounded_failure(project, checked_evidence, monkeypatch):
    """Absent review evidence names the document and the exact repair action."""
    context = make_context(project, monkeypatch, "random", [checked_evidence])
    result = context.check()
    assert not result["ok"] and result["phase"] == "random"
    assert result["error_code"] == "UT_RANDOM_REVIEW_MISSING"
    assert result["artifact"] == "ut_project/docs/reviews/Block-stage-evidence.md"
    assert "ut_stages.md" in result["next_action"]


def test_batch_items_share_manifest_identity_and_whole_component_names(project, checked_evidence,
                                                                       monkeypatch):
    """Batch completion uses recorded class/source identity and unambiguous component names."""
    case = next(iter(checked_evidence["cases"]["cases"].values()))
    context = make_context(project, monkeypatch, "case_batch", [checked_evidence])
    assert execution.case_batch_items(context) == (["S1"], ["S1"])
    source = case["native_duts"][0]["source"]
    case["native_duts"][0]["source"] = str(project / "dut/Other/__init__.py")
    assert execution.case_batch_items(context) == (["S1"], [])
    case["native_duts"][0]["source"] = source

    bench = project / "ut_project/testbenches/block"
    for name in ("mock_a", "mock_ab"):
        (bench / f"{name}.py").write_text(f'"""Component {name}."""\n')
    path = bench / "tests/test_mock_ab.py"
    path.write_text('import pytest\n@pytest.mark.selftest\n@pytest.mark.mockcheck\n'
                    'def test_mock_ab():\n    actual = int("1")\n    assert actual == 1\n')
    node = "testbenches/block/tests/test_mock_ab.py::test_mock_ab"
    template = next(iter(checked_evidence["cases"]["cases"].values()))
    checked_evidence["cases"]["cases"] = {
        node: {**deepcopy(template), "selftest": True, "roles": ["mockcheck"], "status": "PASS"}}
    batch = make_context(project, monkeypatch, "mock_batch", [checked_evidence])
    assert execution.mock_batch_items(batch) == (["mock_a", "mock_ab"], ["mock_ab"])
    result = execution.mock_batch(batch)
    assert not result["ok"] and result["error_code"] == "UT_MOCK_BATCH_INCOMPLETE"
    assert result["observed"]["missing_components"] == ["mock_a"]


def test_stage_context_dispatches_execution_rules(project, checked_evidence, monkeypatch):
    """The real phase catalog and context surface return the same bounded result contract."""
    case = next(iter(checked_evidence["cases"]["cases"].values()))
    case["roles"] = ["api"]
    context = make_context(project, monkeypatch, "api_tests", [checked_evidence])
    result = context.check()
    assert result["ok"] and result["phase"] == "api_tests"
    batch = make_context(project, monkeypatch, "case_batch", [checked_evidence])
    assert execution.case_batch_items(batch) == (["S1"], ["S1"])


def test_api_requires_active_scenario_and_observed_native_comparison(
        project, checked_evidence, run_case, monkeypatch, contract_writer):
    path = project / "ut_project/docs/spec/verification/Block.md"
    plan = read_spec(path, "verification", "Block")
    for tag, status in (("S2", "deferred"), ("S3", "out-of-domain")):
        plan["scenarios"].append({**plan["scenarios"][0], "id": tag, "status": status, "reason": "Not scheduled"})
    contract_writer(path, plan)
    case, = run_case(roles=["api"], selftest=False, status="PASS").values()
    context = make_context(project, monkeypatch, "api_tests", [checked_evidence])
    for tags in (["S2"], ["S3"], ["S2", "S3"]):
        case["scenarios"] = tags
        assert context.check()["error_code"] == "UT_API_ACTIVE_SCENARIO_MISSING"
    case["scenarios"] = ["S1", "S2"]
    assert context.check()["ok"]
    call = case["phases"]["call"]
    evidence = call.pop("native_comparison")
    assert context.check()["error_code"] == "UT_API_TRANSACTION_MISSING"
    for override in ({"instance": "another"}, {"output": ""}, {"drive": 0}, {"sample": 1}, {"compare": 2}):
        call["native_comparison"] = {**evidence, **override}
        assert context.check()["error_code"] == "UT_API_TRANSACTION_MISSING"
