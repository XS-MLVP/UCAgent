"""Reject known failure-only templates using text fixtures, never DUT execution."""

import pytest

from toffee_ut.checkers.project_audit import audit_project
from toffee_ut.checkers import ToffeeUTExecutionBatchChecker
from toffee_ut.workspace.testbench_analysis import failure_only_tests, non_verifying_tests
from toffee_ut.workspace.paths import write_json


def test_failure_only_detection_is_narrow_and_does_not_execute_source(tmp_path):
    """Only collected placeholders are flagged in a module that also contains real tests."""
    path = tmp_path / "test_text_fixture.py"
    path.write_text('''import pytest
import pytest as p
from pytest import fail as stop

def helper(): pytest.fail("not collected")
def testValue(): pytest.fail("pending")
async def test_async(): p.fail("pending")
class TestQueue:
    def test_pending(self): return stop("pending")
    def test_real(self, env):
        if env.mismatch: pytest.fail("actual mismatch")
class TestDisabled:
    __test__ = False
    def test_helper(self): pytest.fail("not collected")
def test_argument(env): pytest.fail(env.exercise_and_describe())
def test_format_work(env): pytest.fail(str(env.exercise_and_describe()))
def test_format_fixture(env, str): pytest.fail(str(env))
def test_return_work(env): return str(env.exercise_and_describe())
def test_return_fixture(env, str): return str(env)
async def test_await(env): pytest.fail(await env.exercise())
def test_shadow(pytest): pytest.fail("fixture-owned API")
def test_exception(AssertionError): raise AssertionError("fixture-owned API")
def test_custom(NotImplementedError): raise NotImplementedError("fixture-owned API")
def test_diagnostic(env): raise RuntimeError(env.exercise_and_describe())
def test_cause(env): raise RuntimeError from env.explain_failure()
def test_prefix(env): pass; pytest.fail(env.exercise_and_describe())
def test_assertion(env): assert env.transaction_completed(); pytest.fail("mismatch")
def test_nested():
    def test_helper(): pytest.fail("not collected")
    assert test_helper is not None
''')
    result = failure_only_tests(path)
    assert set(result) == {"testValue", "test_async", "TestQueue::test_pending"}
    assert non_verifying_tests(path) == result
    assert all(type(line) is int and line > 0 for line in result.values())


@pytest.mark.parametrize('binding', ['pytest = other', 'import exercise as pytest', 'from helpers import exercise as pytest'])
def test_rebound_failure_names_are_not_placeholders(tmp_path, binding):
    """A later import or assignment shadows the module, function or built-in exception."""
    path = tmp_path / 'test_shadow.py'
    path.write_text(f'''import pytest
from pytest import fail
{binding}
from helpers import exercise as fail, exercise as AssertionError
def test_api(env): pytest.fail(env)
def test_alias(env): fail(env)
def test_exception(env): raise AssertionError(env)
''')
    assert not failure_only_tests(path)


@pytest.mark.parametrize("body", [
    'pytest.fail("blocked by another issue", pytrace=False)',
    '"""Scenario has not been implemented."""\n    pytest.fail(BLOCKER + " template")',
    'assert False, "blocked pending configuration"',
    'raise AssertionError("scenario not implemented")',
    'raise NotImplementedError',
    'raise NotImplementedError("implementation pending")',
    'raise RuntimeError("not started") from None',
    'raise',
    'pass; pytest.fail("pending")',
    'assert True; raise NotImplementedError',
    'assert False; pytest.fail("pending")',
    'pytest.fail("pending"); env.exercise()',
    'pytest.fail(str(env)); env.exercise()',
    'pytest.fail(str(env))',
    'raise RuntimeError("case: {}".format(repr(env)))',
    'assert False, env.message(); env.exercise()',
    'raise RuntimeError(env.message()); env.exercise()',
    'return None; env.exercise()',
    'return str(env)',
    'return f"result: {env!r}"; env.exercise()',
    '"result: {}".format(env); pass',
])
def test_fail_only_function_does_not_satisfy_implemented_test_gate(project, body):
    """Renaming a placeholder failure does not implement a functional scenario."""
    path = project / "ut_project/testbenches/block/tests/test_contract.py"
    path.write_text('import pytest\nBLOCKER = "unimplemented"\n'
                    '@pytest.mark.scenario("S1")\ndef test_value(env):\n    ' + body + "\n")
    result = audit_project(project, "Block", phase="tests")
    assert not result["ok"], "A failure-only template was accepted as implemented"
    assert "test_contract.py" in result["error"] and "test_value" in result["error"]


def test_fail_only_template_remains_allowed_in_template_creation_stage(project):
    """Template creation precedes implementation and must not require fabricated DUT work."""
    path = project / "ut_project/testbenches/block/tests/test_contract.py"
    path.write_text('import pytest\n@pytest.mark.scenario("S1")\n'
                    'def test_value(env):\n    pytest.fail("unimplemented")\n')
    assert audit_project(project, "Block", phase="templates")["ok"]


def test_real_stimulus_before_failure_is_not_rejected_as_a_template(project):
    """A real API call followed by a retained failure is not the known empty-body pattern."""
    path = project / "ut_project/testbenches/block/tests/test_contract.py"
    path.write_text('import pytest\n@pytest.mark.scenario("S1")\n'
                    'async def test_value(env):\n    await env.check_transaction()\n'
                    '    pytest.fail("observed contract mismatch")\n')
    assert audit_project(project, "Block", phase="tests")["ok"]


@pytest.mark.parametrize("filename,explicit_file", [("test_contract.py", False), ("contract_test.py", True)])
def test_file_and_directory_layouts_agree_on_default_collected_templates(project, checked_evidence, filename, explicit_file):
    """Both naming patterns allow templates but deny implementation and batch credit."""
    root = project / "ut_project"
    path = root / "testbenches/block/tests/test_contract.py"
    if filename != path.name:
        path = path.rename(path.with_name(filename))
    path.write_text('import pytest\n@pytest.mark.scenario("S1")\n'
                    'def testValue(env):\n    pytest.fail("pending implementation")\n')
    if explicit_file:
        write_json(root / "workspace.json", {"schema": 2, "fixtures": "conftest.py", "duts": {"Block": {
            "testbench": "block", "environment": "testbenches/block/env.py",
            "tests": [path.relative_to(root).as_posix()], "design_spec": "docs/spec/design/Block.md",
            "verification_spec": "docs/spec/verification/Block.md"}}})
    # A recorded S1 must not supply the membership we are testing statically.
    _, case = checked_evidence["cases"]["cases"].popitem()
    assert audit_project(project, "Block", phase="templates")["ok"]
    result = audit_project(project, "Block", phase="tests")
    assert not result["ok"] and filename in result["error"]
    case["status"] = "FAIL"
    case["phases"]["call"]["outcome"] = "failed"
    checked_evidence["cases"]["cases"] = {f"testbenches/block/tests/{filename}::testValue": case}
    checker = ToffeeUTExecutionBatchChecker(phase="case_batch", dut="Block")
    checker.set_workspace(str(project))
    assert checker._current_items() == (["S1"], [])


@pytest.mark.parametrize("suffix,class_method", [("", False), ("[plain]", True), ("[left::right]", True)])
@pytest.mark.parametrize("real_work", [False, True])
def test_batch_credits_only_real_work_before_a_failure(project, checked_evidence, suffix, class_method, real_work):
    """Batch credit depends on real work, including for class and parameterized node IDs."""
    path = project / "ut_project/testbenches/block/tests/test_contract.py"
    definition = 'async def test_value(env):\n'
    body = '    await env.check_transaction()\n' if real_work else '    pass\n    assert True\n'
    body += '    raise NotImplementedError("recorded failure")\n' if class_method else '    pytest.fail("recorded failure")\n'
    source = 'import pytest\n@pytest.mark.scenario("S1")\n' + definition + body
    if class_method:
        source = 'import pytest\nclass TestQueue:\n' + "\n".join(
            "    " + line for line in ('@pytest.mark.scenario("S1")\n' + definition + body).splitlines()) + "\n"
    path.write_text(source)
    node, case = next(iter(checked_evidence["cases"]["cases"].items()))
    case["status"] = "FAIL"
    case["phases"]["call"]["outcome"] = "failed"
    node = node.split("::", 1)[0] + "::" + ("TestQueue::" if class_method else "") + "test_value" + suffix
    checked_evidence["cases"]["cases"] = {node: case}
    checker = ToffeeUTExecutionBatchChecker(phase="case_batch", dut="Block")
    checker.set_workspace(str(project))
    assert checker._current_items() == (["S1"], ["S1"] if real_work else [])


def test_declared_pytest_patterns_are_used_without_executing_test_code(project):
    """Custom naming remains a declared collection choice, not a new metadata requirement."""
    root = project / "ut_project"
    (root / "pytest.ini").write_text("[pytest]\npython_files = checks_*.py\npython_classes = Verify\npython_functions = check\n")
    path = root / "testbenches/block/tests/checks_contract.py"
    path.write_text('import pytest\nclass VerifyQueue:\n'
                    '    def check_value(self):\n        pytest.fail("pending")\n')
    assert set(failure_only_tests(path, project=root)) == {"VerifyQueue::check_value"}
    result = audit_project(project, "Block", phase="tests")
    assert not result["ok"] and "checks_contract.py" in result["error"]


def test_uncollected_helper_classes_do_not_block_a_real_test(project):
    """Ordinary and explicitly disabled class helpers are not collected functional templates."""
    path = project / "ut_project/testbenches/block/tests/test_contract.py"
    path.write_text('import pytest\nclass Harness:\n'
                    '    def test_helper(self):\n        pytest.fail("helper")\n'
                    'class TestDisabled:\n    __test__ = False\n'
                    '    def test_helper(self):\n        pytest.fail("disabled helper")\n'
                    '@pytest.mark.scenario("S1")\nasync def test_real(env):\n'
                    '    await env.check_transaction()\n')
    assert audit_project(project, "Block", phase="tests")["ok"]


def test_malformed_collection_options_return_a_named_repair_diagnostic(project):
    """Invalid declared naming configuration does not leak a parser exception through the gate."""
    root = project / "ut_project"
    (root / "pytest.ini").write_text("not an ini section\npython_files = test_*.py\n")
    result = audit_project(project, "Block", phase="tests")
    assert not result["ok"] and "pytest.ini" in result["error"]
