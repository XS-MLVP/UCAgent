"""Real Toffee/pytest adapter runs on pure Python; no demonstration RTL is built."""

import json
from pathlib import Path

import pytest

from toffee_ut.verification_report.summary import delivery_data
from toffee_ut.simulation.run_state import prune_runs, read_run_state
from toffee_ut.simulation.pytest_runner import current_case_runs, current_run, run_tests, runtime_info, validate_run
from toffee_ut.tools import UTProject
from ucagent.util.config import Config


@pytest.mark.parametrize("workers", [1, 2])
def test_real_runner_retains_all_canonical_outcomes(project, workers):
    """Parametrized identities and full-phase classification survive serial and xdist transport."""
    code = '''"""Pure pytest outcome adapter contract."""
import pytest

@pytest.mark.scenario("S1")
@pytest.mark.parametrize("value", [0, 1], ids=["zero", "one::exact"])
def test_pass(value, ut_check):
    ut_check('M1', expected=value, actual=int(str(value)))

@pytest.mark.uncertain(reason="Unit contract evidence pending", reference="R1")
def test_uncertain():
    assert True

@pytest.mark.uncertain(reason="Cannot hide a real failure")
def test_fail(ut_check):
    ut_check('M1', expected=3, actual=3)
    ut_check('M2', expected=3, actual=4)
    ut_check('M3', expected=3, actual=3)

@pytest.mark.xfail(reason="Unit test expects failure")
def test_xfail():
    assert False

@pytest.mark.xfail(reason="Unit test expects strict xpass", strict=True)
def test_xpass():
    assert True

@pytest.mark.skip(reason="Adapter skip path")
def test_skip():
    pass

@pytest.fixture
def bad_cleanup():
    yield
    raise RuntimeError("independent cleanup error")

@pytest.mark.uncertain(reason="Cannot hide a cleanup error")
def test_error(bad_cleanup):
    assert True
'''
    test = project / "ut_project/testbenches/block/tests/test_contract.py"
    test.write_text(code)
    result = run_tests(project, "Block", workers=workers, seed=37)
    assert result["ok"], result
    assert result["tests"] == {"PASS": 2, "UNCERTAIN": 1, "FAIL": 1, "XFAIL": 1, "XPASS": 1, "SKIP": 1, "ERROR": 1}
    checked = current_run(project, "ut_project")
    assert result["uncertain_total"] == 1 and result["uncertain"] == checked["manifest"]["uncertain"]
    # A test-only Toffee report is not evidence of functional coverage.
    assert checked["manifest"]["functional_groups"] == 0
    html = f"{result['run']}/coverage.html"
    assert result["coverage_reports"] == {"html": html}
    assert (project / "ut_project" / html).is_file()
    assert delivery_data(project, "Block", "ut_project")["functional_coverage"]["state"] == "missing_report"
    assert checked["record"]["returncode"] == 1
    assert checked["record"]["seed"] == 37 and checked["cases"]["requested_seed"] == 37
    assert any("[one::exact]" in node for node in checked["cases"]["cases"])
    for case in checked['cases']['cases'].values():
        if case['status'] in ('PASS', 'FAIL'):
            expected = {'M1': 'PASS'} if case['status'] == 'PASS' else {'M1': 'PASS', 'M2': 'FAIL'}
            assert case['phases']['call']['comparisons'] == expected
    error = next(row for node, row in checked["cases"]["cases"].items() if "test_error" in node)
    assert error["status"] == "ERROR" and error["phases"]["call"]["uncertain"]


def test_scoreboard_history_is_local_to_the_node_and_matrix_cell(project):
    """Check Toffee's own running counts across helpers, matrix cells and parameterized nodes."""
    test = project / 'ut_project/testbenches/block/tests/test_contract.py'
    test.write_text('''import pytest
from toffee import ScoreboardMismatch

@pytest.fixture
def receive(ut_check):
    return lambda value: ut_check('M1', expected=1, actual=value)

@pytest.mark.selftest
@pytest.mark.parametrize('wrong', [2, 3])
def test_stream(ut_check, receive, wrong):
    receive(1)
    ut_check('M2', expected=0, actual=0)
    with pytest.raises(ScoreboardMismatch) as rejected:
        ut_check('M1', expected=1, actual=wrong)
    status = rejected.value.status
    assert (status.name, status.checked, status.passed, status.failed) == ('M1', 2, 1, 1)
''')
    result = run_tests(project, 'Block', workers=1)
    assert result['ok'] and result['tests'] == {'PASS': 2}, result


@pytest.mark.parametrize('workers', [1, 2])
def test_managed_checks_never_publish_tautologies_as_success(project, workers):
    """Run actual pytest with parameterized IDs; reject weak passes and preserve earlier real mismatches."""
    test = project / 'ut_project/testbenches/block/tests/test_contract.py'
    test.write_text('''import pytest

@pytest.mark.scenario('S1')
@pytest.mark.parametrize('obs', [42], ids=['first::lane'])
def test_alias(ut_check, ut_contract_check, obs):
    ok = obs == obs
    ut_contract_check('ST-1', condition=ok)
    expected = obs
    ut_check('M1', expected=expected, actual=obs)

def same(sample):
    return sample == sample

@pytest.mark.xfail(False, reason='inactive')
def test_helper():
    assert same(int('42'))

@pytest.mark.scenario('S1')
def test_contract(ut_contract_check):
    obs = int('42')
    ut_contract_check('ST-1', condition=obs == obs)

@pytest.mark.scenario('S1')
def test_mismatch(ut_check):
    obs = int('42')
    ut_check('M1', expected=0, actual=obs)
    assert obs == obs

@pytest.mark.scenario('S1')
def test_caught(ut_check, ut_contract_check):
    obs = int('42')
    with pytest.raises(AssertionError):
        ut_contract_check('ST-1', condition=obs == 0)
    try:
        ut_check('M1', expected=0, actual=obs)
    except Exception as exc:
        print(exc)
    ut_check('M1', expected=42, actual=obs)

@pytest.mark.scenario('S1')
def test_valid(ut_check):
    samples = list(range(3))
    ut_check('M1', expected=True, actual=0 <= len(samples) <= 4)
''')
    result = run_tests(project, 'Block', workers=workers)
    assert result['ok'] and result['tests'] == {'PASS': 1, 'FAIL': 5}, result
    cases = current_run(project, 'ut_project')['cases']['cases']
    for name, case in cases.items():
        call = case['phases']['call']
        if name.endswith('::test_valid'):
            assert case['status'] == 'PASS' and call['comparisons'] == {'M1': 'PASS'}
        elif name.endswith('::test_mismatch'):
            assert call['comparisons'] == {'M1': 'FAIL'} and 'UT_TEST_WEAK_ASSERTION' not in call['failure']
        elif name.endswith('::test_caught'):
            assert 'UT_TEST_SWALLOWED_FAILURE' in call['failure']
            assert call['comparisons'] == {'M1': 'FAIL'} and call['contract_checks'] == {'ST-1': 'FAIL'}
        else:
            assert 'UT_TEST_WEAK_ASSERTION' in call['failure']
            assert not call.get('contract_checks') and not call.get('comparisons')


@pytest.mark.parametrize('workers', [1, 2])
def test_weak_branches_are_local_to_the_executed_node(project, workers, checked_evidence):
    """A sibling's unused branch cannot erase a real comparison or manufacture a CASE."""
    from toffee_ut.checkers.project_audit import audit_project
    from toffee_ut.workspace.testbench_analysis import weak_assertion_cases

    test = project / 'ut_project/testbenches/block/tests/test_contract.py'
    test.write_text('''import pytest
from types import SimpleNamespace

reference = 42

def verify(value, ut_check):
    ut_check('M1', expected=reference, actual=value)

def compare(a, b, ut_check):
    ut_check('M1', expected=a, actual=b)

@pytest.mark.scenario('S1')
@pytest.mark.parametrize('reference', [42, 77])
def test_scope(reference, ut_check):
    verify(reference, ut_check)

@pytest.mark.scenario('S1')
@pytest.mark.parametrize('obs', [42, 77], ids=['good::lane', 'bad::lane'])
def test_value(obs, ut_check):
    env = SimpleNamespace(result=obs, ut_check=ut_check)
    if obs == 77:
        expected = env.result
        env.ut_check('M1', expected=expected, actual=env.result)
    else:
        env.ut_check('M1', expected=42, actual=env.result)

@pytest.mark.parametrize('obs', [42, 77])
def test_assert(obs, ut_check):
    if obs == 77:
        assert obs == obs
    else:
        ut_check('M1', expected=42, actual=obs)

@pytest.mark.parametrize('obs', [42, 77])
def test_forward(obs, ut_check):
    if obs == 77:
        compare(obs, obs, ut_check)
    else:
        compare(42, obs, ut_check)
''')
    result = run_tests(project, 'Block', workers=workers, waveforms=False, line_coverage_required=False)
    assert result['ok'] and result['tests'] == {'PASS': 4, 'FAIL': 4}, result
    cases = current_run(project, 'ut_project')['cases']['cases']
    weak = weak_assertion_cases(project, 'ut_project', cases)
    assert len(weak) == 3
    for node, case in cases.items():
        call = case['phases']['call']
        if node.endswith(('[42]', '[good::lane]')):
            assert node not in weak and case['status'] == 'PASS' and call['comparisons'] == {'M1': 'PASS'}
        elif node.endswith('test_scope[77]'):
            assert node not in weak and call['comparisons'] == {'M1': 'FAIL'} and 'ScoreboardMismatch' in call['failure']
        else:
            assert node in weak and 'UT_TEST_WEAK_ASSERTION' in call['failure'] and not call.get('comparisons')
    # The source gate still requires repairing the bad branch, even on a targeted good run.
    assert audit_project(project, 'Block', phase='tests')['error_code'] == 'UT_TEST_WEAK_ASSERTION'
    native = next(iter(checked_evidence['cases']['cases'].values()))['native_duts']
    checked_evidence['cases']['cases'] = {node: {**case, 'native_duts': native} for node, case in cases.items()
                                          if '::test_value[' in node}
    summary = delivery_data(project, 'Block', 'ut_project')
    good = next(node for node in cases if node.endswith('[good::lane]'))
    assert summary['matrix']['M1']['comparisons'] == {good: 'PASS'}
    assert list(summary['weak_assertions']) == summary['failing_nodes'] == [good.replace('good::', 'bad::')]


def test_rejected_calls_never_publish_comparison_credit(project, checked_evidence, contract_writer):
    """Test errors stay failures; only a reached mismatch can close a matrix/contract obligation."""
    from toffee_ut.workspace.specifications import read_spec

    root = project / 'ut_project'
    path = root / 'docs/spec/design/Block.md'
    design = read_spec(path, 'design', 'Block')
    design['objects_state'] = [{'id': 'ST-1', 'requirements': ['R1'], 'invariant': 'within range'}]
    contract_writer(path, design)
    (root / 'testbenches/block/tests/test_contract.py').write_text('''import pytest

@pytest.mark.scenario('S1')
@pytest.mark.parametrize('mode', ['mutable', 'type', 'caught', 'mismatch', 'violation'])
def test_value(mode, ut_check, ut_contract_check):
    obs = int('42')
    buf = [obs]
    if mode == 'mutable':
        ut_check('M1', expected=buf, actual=buf)
    if mode == 'type':
        ut_contract_check('ST-1', condition=obs)
    if mode == 'caught':
        with pytest.raises(TypeError):
            ut_contract_check('ST-1', condition=obs)
        ut_contract_check('ST-1', condition=obs == 42)
    if mode == 'mismatch':
        ut_check('M1', expected=0, actual=obs)
    if mode == 'violation':
        ut_contract_check('ST-1', condition=obs == 0)
''')
    result = run_tests(project, 'Block', workers=2, waveforms=False, line_coverage_required=False)
    assert result['ok'] and result['tests'] == {'FAIL': 5}, result
    native = next(iter(checked_evidence['cases']['cases'].values()))['native_duts']
    for node, case in current_run(project, 'ut_project')['cases']['cases'].items():
        call = case['phases']['call']
        checked_evidence['cases']['cases'] = {node: {**case, 'native_duts': native}}
        data = delivery_data(project, 'Block', 'ut_project')
        assert data['status'] == 'FAIL' and data['failing_nodes'] == [node]
        mismatch, violation = node.endswith('[mismatch]'), node.endswith('[violation]')
        assert data['progress']['cell_results'] == ({'FAIL': 1} if mismatch else {'MISSING': 1})
        assert data['progress']['percent'] == (100 if mismatch else 0)
        assert data['contract_checks']['ST-1']['status'] == ('FAIL' if violation else 'MISSING')
        assert bool(call.get('invalid_checks')) is not (mismatch or violation)
        if node.endswith('[caught]'):
            assert 'UT_TEST_SWALLOWED_FAILURE' in call['failure']


def test_exit_zero_uncertain_is_not_a_pass_or_a_native_dut_run(project):
    """No native registration means no hardware credit, even with exit code zero."""
    test = project / "ut_project/testbenches/block/tests/test_contract.py"
    test.write_text('import pytest\n@pytest.mark.scenario("S1")\n@pytest.mark.uncertain(reason="Unconfirmed oracle")\n'
                    'def test_uncertain():\n    assert True\n')
    result = run_tests(project, "Block")
    assert result["ok"] and result["tests"] == {"UNCERTAIN": 1}
    assert current_run(project, "ut_project")["record"]["returncode"] == 0
    summary = delivery_data(project, "Block", "ut_project")
    assert summary["status"] == "INCOMPLETE"
    assert set(summary["problems"]) == {"missing_per_case_native_registration", "missing_native_build_evidence",
                                        "static_review_missing", "native_line_coverage_not_collected", "native_line_coverage_review_missing",
                                        "non_verifying_tests", "UT_INPUT_INVENTORY_MISSING"}
    assert summary['specification_issues'][0]['artifact'] == 'results/input_inventory.json'


def test_partial_selection_and_source_edits_cannot_reuse_full_green(project):
    """Each new launch has its own selection and any subsequent source edit invalidates it."""
    first = run_tests(project, "Block")
    assert first["ok"] and first["full_selection"]
    second = run_tests(project, "Block", keyword="value")
    assert second["ok"] and not second["full_selection"] and second["run"] != first["run"]
    test = project / "ut_project/testbenches/block/tests/test_contract.py"
    test.write_text(test.read_text() + "\n# changed after execution\n")
    with pytest.raises(ValueError, match="不适用"):
        current_run(project, "ut_project")


def test_failed_launch_preserves_full_and_reports_attempt(project, monkeypatch):
    """A preflight error and subsequent incomplete attempts preserve the same full and delta."""
    full = run_tests(project, "Block")
    assert full["ok"]
    test = project / "ut_project/testbenches/block/tests/test_contract.py"
    node = test.relative_to(project / "ut_project").as_posix() + "::test_value"
    assert run_tests(project, "Block", targets=[node])["ok"]
    before = read_run_state(project, "ut_project", "Block")
    def unavailable():
        """Fail before any test process starts."""
        raise ValueError("runtime unavailable")

    with monkeypatch.context() as missing:
        missing.setattr("toffee_ut.simulation.pytest_runner.runtime_info", unavailable)
        with pytest.raises(ValueError, match="runtime unavailable"):
            run_tests(project, "Block")
    assert read_run_state(project, "ut_project", "Block") == before

    assert not run_tests(project, "Block", keyword="does_not_exist")["ok"]
    empty = read_run_state(project, "ut_project", "Block")
    assert empty["full"] == before["full"] and empty["delta"] == before["delta"]
    assert empty["latest"]["status"] == "RUN_INCOMPLETE"
    test.write_text('raise RuntimeError("collection-time failure")\n')
    assert not run_tests(project, "Block")["ok"]
    state = read_run_state(project, "ut_project", "Block")
    assert state["latest"]["run"] != empty["latest"]["run"]
    assert state["full"] == before["full"] and state["delta"] == before["delta"]
    assert state["latest"]["status"] == "RUN_INCOMPLETE"
    with pytest.raises(ValueError, match="RUN_INCOMPLETE"):
        current_run(project, "ut_project")


def test_delta_keeps_failures_per_case_until_a_full_run_covers_them(project):
    """Per-node updates survive separate calls and leave the published full counts intact."""
    root = project / "ut_project"
    test = root / "testbenches/block/tests/test_contract.py"
    test.write_text('''def test_a(request):
    assert not any('::test_a' in arg for arg in request.config.invocation_params.args)

def test_b():
    assert int('2') == 2
''')
    a, b = (test.relative_to(root).as_posix() + f"::test_{name}" for name in ("a", "b"))
    first = run_tests(project, "Block")
    full_receipt = root / first["run"] / "receipt.json"
    original = full_receipt.read_bytes()
    assert run_tests(project, "Block", targets=[a])["tests"] == {"FAIL": 1}
    assert run_tests(project, "Block", targets=[b])["tests"] == {"PASS": 1}
    tool = UTProject(workspace=str(project), project="ut_project", dut="Block", cfg=Config({"runtime_options": {}}))
    runs = tool.invoke({"action": "runs"})
    assert runs["full_run"] == first["run"]
    assert {row["nodeid"]: row["result"] for row in runs["delta"]} == {a: "FAIL", b: "PASS"}
    assert delivery_data(project, "Block", "ut_project")["tests"] == {"PASS": 2}
    assert {node: case["status"] for _, cases in current_case_runs(project, "ut_project", "Block")
            for node, case in cases.items()} == {a: "FAIL", b: "PASS"}
    assert not run_tests(project, "Block", targets=[a], cancelled=lambda: True)["ok"]
    runs = tool.invoke({"action": "runs"})
    assert {row["nodeid"]: row["status"] for row in runs["delta"]} == {a: "complete", b: "complete"}
    assert [(row["nodeid"], row["status"]) for row in runs["case_attempts"]] == [(a, "CANCELLED")]
    selected = current_run(project, "ut_project", "Block", nodeid=a)
    assert selected["cases"]["cases"][a]["status"] == "FAIL"
    assert selected["case_attempt"]["status"] == "CANCELLED"
    assert current_run(project, "ut_project", "Block", nodeid=b)["cases"]["counts"] == {"PASS": 1}
    assert full_receipt.read_bytes() == original
    review = root / "docs/reviews/pinned.md"
    review.parent.mkdir(exist_ok=True)
    review.write_text(f'Coverage evidence from {first["run"]}.\n')
    assert not run_tests(project, "Block", cancelled=lambda: True)["ok"]
    assert tool.invoke({"action": "runs"})["delta"] == runs["delta"]
    final = run_tests(project, "Block")
    assert final["full_run"] == final["run"] != first["run"] and final["delta_count"] == 0
    assert all(not (root / row["run"]).exists() for row in runs["delta"] + runs["case_attempts"])
    assert full_receipt.read_bytes() == original
    review.unlink()
    assert run_tests(project, "Block")["ok"]
    assert not full_receipt.parent.exists() and (root / final["run"]).exists()
    assert read_run_state(project, "ut_project", "Block")["previous_full"]["run"] == final["run"]


def test_targeted_runs_and_interrupted_attempts_do_not_displace_other_seeds(project):
    """A different seed's later execution cannot turn a targeted failure back into a full PASS."""
    root = project / 'ut_project'
    test = root / 'testbenches/block/tests/test_contract.py'
    test.write_text('def test_value(request):\n'
                    '    targeted = any("::test_value" in arg for arg in request.config.invocation_params.args)\n'
                    '    assert not targeted or request.config.getoption("toffee_ut_seed") != 7\n')
    node = test.relative_to(root).as_posix() + '::test_value'
    assert run_tests(project, 'Block', seed=7)['tests'] == {'PASS': 1}
    failed = run_tests(project, 'Block', targets=[node], seed=7)
    assert failed['tests'] == {'FAIL': 1}
    assert not run_tests(project, 'Block', targets=[node], seed=7, cancelled=lambda: True)['ok']
    passed = run_tests(project, 'Block', targets=[node], seed=9)
    assert passed['tests'] == {'PASS': 1}
    assert current_run(project, 'ut_project', 'Block', nodeid=node)['record']['seed'] == 9
    assert current_run(project, 'ut_project', 'Block', nodeid=node, seed=9)['case_attempt'] is None
    assert run_tests(project, 'Block', seed=9)['delta_count'] == 1
    selected = current_run(project, 'ut_project', 'Block', nodeid=node, seed=7)
    assert selected['record']['run'] == failed['run'] and selected['case_attempt']['status'] == 'CANCELLED'


def test_grouped_project_fixture_edits_invalidate_full_evidence(project):
    """Project-level providers outside testbenches are inputs to grouped projects too."""
    from toffee_ut.simulation.pytest_runner import RunSourceStale

    root = project / 'ut_project'
    (root / 'helpers').mkdir()
    (root / 'helpers/fixtures.py').write_text('FLAG = True\n')
    (root / 'fixtures.py').write_text('import pytest\nfrom .helpers.fixtures import FLAG\n'
                                      '@pytest.fixture\ndef flag(): return FLAG\n')
    (root / 'conftest.py').write_text('from ut_project.fixtures import flag\n')
    (root / 'testbenches/block/tests/test_contract.py').write_text('def test_case(flag): assert flag\n')
    assert run_tests(project, 'Block')['tests'] == {'PASS': 1}
    (root / 'helpers/fixtures.py').write_text('FLAG = False\n')
    provider = root / 'fixtures.py'
    provider.write_text(provider.read_text().replace('return FLAG', 'return bool(FLAG)'))
    with pytest.raises(RunSourceStale) as stale:
        current_run(project, 'ut_project', 'Block', full=True)
    assert {'fixtures.py', 'helpers/fixtures.py'} <= set(stale.value.changed)
    assert run_tests(project, 'Block')['tests'] == {'FAIL': 1}


def test_invalid_index_is_preserved_for_recovery(project):
    """A truncated index or missing publication slot must name the file and stop before writing."""
    path = project / 'ut_project/results/Block-runs.json'
    initial = read_run_state(project, 'ut_project', 'Block')
    damaged = json.dumps({**initial, 'full': {}})
    del initial['full']
    path.parent.mkdir(exist_ok=True)
    for text in ('{', json.dumps(initial), damaged):
        path.write_text(text)
        with pytest.raises(ValueError, match='Block-runs.json.*restore'):
            run_tests(project, 'Block')
        assert path.read_text() == text


def test_pruning_preserves_unrecognized_records_and_incomplete_orders(project):
    """A fresh full run can retire only known, older records for its DUT."""
    root = project / 'ut_project'
    assert run_tests(project, 'Block')['ok']
    assert run_tests(project, 'Block')['ok']
    for i, (name, version, order) in enumerate([('receipt', 2, 1), ('attempt', 1, 1), ('receipt', 3, None)]):
        folder = root / f'results/20000101T000000Z-{i:08x}'
        folder.mkdir()
        (folder / f'{name}.json').write_text(json.dumps({'run': f'results/{folder.name}', 'dut': 'Block',
                                                         'schema_version': version, 'order': order}))
    assert prune_runs(project, 'ut_project', 'Block') == 0
    assert len(list((root / 'results').glob('20000101T000000Z-*/*.json'))) == 3


def test_full_publish_retains_delta_completed_after_it_started(project, monkeypatch):
    """A late delta is preserved even when a full run publishes after it."""
    from toffee_ut.simulation import pytest_runner as runner

    node = "testbenches/block/tests/test_contract.py::test_value"
    execute = runner.execute
    def interleave(command, *args):
        """Complete another invocation after the full run has reserved its order."""
        if node not in command:
            assert run_tests(project, "Block", targets=[node])["ok"]
        return execute(command, *args)

    monkeypatch.setattr(runner, "execute", interleave)
    full = run_tests(project, "Block")
    state = read_run_state(project, "ut_project", "Block")
    assert full["ok"] and state["full"]["run"] == full["run"]
    selected = current_run(project, 'ut_project', 'Block', nodeid=node, seed=1)
    assert selected['cases']['cases'][node]['status'] == 'PASS' and selected['record']['run'] != full['run']
    assert selected['published'] > state['full']['order']


def test_case_reuse_tracks_shared_dependencies_and_later_edits(project):
    """A change in one test file invalidates that file and its known consumers."""
    root = project / "ut_project"
    tests = root / "testbenches/block/tests"
    tests.joinpath("test_local.py").write_text('def test_independent():\n    assert int("1") == 1\n')
    dependency = tests / "test_dependency.py"
    dependency.write_text('VALUE = 1\n\ndef test_dependency():\n    assert VALUE > 0\n')
    tests.joinpath("test_consumer.py").write_text('''from test_dependency import VALUE
def test_consumer():
    assert VALUE > 0
''')
    full = run_tests(project, "Block")
    assert full["ok"] and full["tests"] == {"PASS": 4}, full
    dependency.write_text(dependency.read_text().replace("VALUE = 1", "VALUE = 2"))
    nodes = {node for _, rows in current_case_runs(project, "ut_project", "Block") for node in rows}
    assert {node.partition("::")[2] for node in nodes} == {"test_value", "test_independent"}
    changed = dependency.relative_to(root).as_posix() + "::test_dependency"
    attempt = run_tests(project, "Block", targets=[changed], cancelled=lambda: True)
    assert attempt["error_code"] == "CANCELLED", attempt
    with pytest.raises(ValueError, match="CANCELLED"):
        current_run(project, "ut_project", "Block", nodeid=changed)
    with (root / "conftest.py").open("a") as stream:
        stream.write("\n# Shared fixture definition changed\n")
    assert not list(current_case_runs(project, "ut_project", "Block"))


def test_run_seed_and_artifact_changes_are_rejected(project):
    """Requested seed and actual artifact contents remain bound to each run."""
    result = run_tests(project, "Block")
    assert result["ok"], result
    checked = current_run(project, "ut_project")
    receipt = checked["record"]
    with pytest.raises(ValueError, match="seed"):
        validate_run(project, "ut_project", {**receipt, "seed": 999})
    path = project / "ut_project" / result["run"] / "cases.json"
    path.write_text(path.read_text() + "\n")
    with pytest.raises(ValueError, match="工件"):
        current_run(project, "ut_project")


def test_hidden_pytest_options_do_not_narrow_or_replace_the_run(project, monkeypatch):
    """The tool owns selectors and plugin loading rather than inheriting hidden addopts."""
    monkeypatch.setenv("PYTEST_ADDOPTS", "--collect-only")
    monkeypatch.setenv("PYTEST_PLUGINS", "nonexistent_plugin")
    ini = project / "ut_project/pytest.ini"
    ini.write_text(ini.read_text() + "\naddopts = -k never_matches\n")
    result = run_tests(project, "Block")
    assert result["ok"] and result["tests"] == {"PASS": 1}


@pytest.mark.parametrize("selector", ["--collect-only", "../outside.py", "/abs.py", "conftest.py", "testbenches/missing.py"])
def test_run_selector_cannot_be_a_command_or_escape(project, selector):
    """Only real test files below testbenches may become command arguments."""
    with pytest.raises(ValueError):
        run_tests(project, "Block", targets=[selector])


def test_selftests_do_not_pollute_functional_coverage(project):
    """Shared groups pause during selftests, while capture=False groups keep sampling locally."""
    test = project / "ut_project/testbenches/block/tests/test_contract.py"
    test.write_text('''import pytest
from toffee import Bin, CoverGroupDef, CoverPointDef

definition = CoverGroupDef("observation", (CoverPointDef("x", {"one": Bin.values(1)}),))

@pytest.fixture(scope="session")
def shared_group():
    return definition.instantiate("functional")

def test_first(shared_group):
    shared_group.sample({"x": 1})
    assert shared_group.samples == 1

@pytest.mark.selftest
def test_helper(shared_group):
    shared_group.sample({"x": 1})
    assert shared_group.samples == 1
    helper = definition.instantiate("helper", capture=False)
    helper.sample({"x": 1})
    assert helper.covered

def test_last(shared_group):
    shared_group.sample({"x": 1})
    assert shared_group.samples == 2
''')
    result = run_tests(project, "Block")
    assert result["ok"] and result["tests"] == {"PASS": 3}, result
    checked = current_run(project, "ut_project")
    assert sum(row["selftest"] for row in checked["cases"]["cases"].values()) == 1
    assert checked["manifest"]["functional_groups"] == 1
    reports = result["coverage_reports"]
    assert set(reports) == {"functional", "html"}
    group, = json.loads((project / "ut_project" / reports["functional"]).read_text())["groups"]
    assert group["instance"] == "functional" and group["samples"] == 2
    assert (project / "ut_project" / reports["html"]).is_file()


def test_runtime_rejects_shadowed_toffee(tmp_path, monkeypatch):
    """The actual imported module must belong to the distribution reporting the version."""
    import toffee

    monkeypatch.setattr(toffee, "__file__", str(tmp_path / "toffee/__init__.py"))
    with pytest.raises(ValueError, match="冲突"):
        runtime_info()


@pytest.mark.parametrize('unsupported', ['2.3.0', '2.4.2', '2.4.99', '3.0.0'])
def test_runtime_rejects_unsupported_toffee_even_with_2x_exports(monkeypatch, unsupported):
    """Reject unsupported distributions before scheduling and bind xcomm to accepted evidence."""
    from importlib import metadata

    assert runtime_info()["xcomm_version"] == metadata.version("uc-xcomm")
    real_version = metadata.version
    monkeypatch.setattr(metadata, "version", lambda name: unsupported if name == "uc-toffee" else real_version(name))
    with pytest.raises(ValueError, match="不兼容"):
        runtime_info()


def test_independent_source_outside_project_is_fingerprinted(project):
    """Changing an independent oracle document invalidates a run even without a prior inventory."""
    assert run_tests(project, "Block")["ok"]
    (project / "inputs/interface.md").write_text("The independent contract changed.\n")
    with pytest.raises(ValueError, match="不适用"):
        current_run(project, "ut_project")


def test_sources_modified_during_execution_cannot_commit_current_evidence(project):
    """A test cannot edit its own source and leave that run selected for completion."""
    test = project / "ut_project/testbenches/block/tests/test_contract.py"
    test.write_text('from pathlib import Path\ndef test_changes():\n    p = Path(__file__)\n'
                    '    p.write_text(p.read_text() + "\\n# changed during execution\\n")\n    assert True\n')
    result = run_tests(project, "Block")
    assert not result["ok"] and "Sources changed during" in result["error"]
    assert read_run_state(project, "ut_project", "Block")["full"] is None


@pytest.mark.parametrize("workers", [1, 2])
def test_plugin_deselection_is_visible_even_without_explicit_filters(project, workers):
    """Worker-side deselection must not masquerade as a complete declared selection."""
    root = project / "ut_project"
    (root / "testbenches/block/tests/test_extra.py").write_text('def test_extra():\n    assert True\n')
    (root / "conftest.py").write_text('''def pytest_collection_modifyitems(config, items):
    removed = [item for item in items if "test_extra" in item.nodeid]
    items[:] = [item for item in items if item not in removed]
    config.hook.pytest_deselected(items=removed)
''')
    result = run_tests(project, "Block", workers=workers)
    assert not result["ok"] and result["error_code"] == "RUN_INCOMPLETE", result
    assert "deselected" in result["error"]
    assert read_run_state(project, "ut_project", "Block")["full"] is None
    assert (root / result["run"] / "stdout.log").is_file()
    assert len(json.loads((root / result["run"] / "cases.json").read_text())["deselected"]) == 1


def test_run_honors_a_mapped_testbench_in_existing_metadata(project):
    """Default selection uses workspace.json, not dut.lower() directory guesses."""
    from toffee_ut.workspace.paths import write_json
    root = project / "ut_project"
    data = json.loads((root / "workspace.json").read_text())
    row = data["duts"]["Block"]
    row.update(testbench="aliased", environment="testbenches/aliased/env.py", tests=["testbenches/aliased/tests"])
    (root / "testbenches/block").rename(root / "testbenches/aliased")
    write_json(root / "workspace.json", data)
    result = run_tests(project, "Block")
    assert result["ok"] and result["full_selection"], result
    assert all(node.startswith("testbenches/aliased/") for node in current_run(project, "ut_project")["cases"]["cases"])


def test_run_timeout_keeps_logs_but_no_current_receipt(project):
    """A bounded real pytest run that times out retains diagnostics and cannot reuse prior success."""
    test = project / "ut_project/testbenches/block/tests/test_contract.py"
    test.write_text('import time\ndef test_slow():\n    time.sleep(10)\n')
    result = run_tests(project, "Block", timeout=1)
    assert not result["ok"] and result["error_code"] == "TIMEOUT"
    assert (project / "ut_project" / result["run"] / "stdout.log").exists()
    assert not (project / "ut_project" / result["run"] / "_workers").exists()
    assert read_run_state(project, "ut_project", "Block")["full"] is None


def test_incremental_full_runs_keep_previous_artifacts(project):
    """A read-only investigation cannot retire an observation from an earlier phase."""
    first = run_tests(project, "Block", preserve_runs=True)
    path = project / "ut_project" / first["run"] / "receipt.json"
    before = path.read_bytes()
    for _ in range(2):
        new = run_tests(project, "Block", preserve_runs=True)
        assert new["ok"] and new["run"] != first["run"] and new["pruned_runs"] == 0
    assert path.read_bytes() == before
    with pytest.raises(ValueError, match="preserve_runs"):
        run_tests(project, "Block", preserve_runs=1)
