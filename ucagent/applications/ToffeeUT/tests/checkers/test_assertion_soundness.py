"""Cover universal weak-assertion detection across AST, stage gates and pytest runtime."""

import json
import subprocess
import sys

import pytest

from toffee_ut.checkers.project_audit import audit_project
from toffee_ut.verification_report.summary import delivery_data
from toffee_ut.workspace.specifications import read_spec
from toffee_ut.workspace.testbench_analysis import weak_assertion_cases, weak_assertion_issues


@pytest.mark.parametrize(
    ("body", "expected_kind"),
    [
        ('assert (env.read() == 1, "bad")', "tuple_assert"),
        ("assert (s.x == 1 for s in env.history)", "generator_assert"),
        ("assert True", "always_truthy_constant"),
        ("assert 1 == 1", "always_truthy_constant"),
        ('assert "ok"', "always_truthy_constant"),
        ("assert not False", "always_truthy_constant"),
        ("assert env.read() == 1 or True", "bool_or_tautology"),
        ("x = env.read()\n    assert x or not x", "bool_or_tautology"),
        ("assert len(env.history) >= 0", "trivial_len_assert"),
        ("assert 0 <= len(env.history)", "trivial_len_assert"),
        ("assert len(env.history) > -1", "trivial_len_assert"),
        ("assert env.result == env.result", "self_comparison_assert"),
        ('obs = env.read()\n    assert obs["txd"] == obs["txd"]', "self_comparison_assert"),
        ("x = env.read()\n    assert x is x", "self_comparison_assert"),
        ("x = env.read()\n    assert x <= x", "self_comparison_assert"),
        ('ut_check("M1", expected=env.data, actual=env.data)', "ut_check_self_compare"),
        ('ut_check("M1", expected=1, actual=2)', "ut_check_literal_pair"),
        ('ut_check("M1", expected=1, actual=1)', "ut_check_literal_pair"),
        ('ut_contract_check("CH:guarantee", condition=True)', "ut_contract_check_constant_condition"),
        ('ut_contract_check("CH:guarantee", condition="False")', "ut_contract_check_truthy_non_bool"),
        ('ut_contract_check("CH:guarantee", condition=[False])', "ut_contract_check_truthy_non_bool"),
        ('ut_contract_check("CH:guarantee", condition=(False, "msg"))', "ut_contract_check_truthy_non_bool"),
        ('ut_contract_check("CH:guarantee", condition=(x == 1 for x in xs))', "ut_contract_check_truthy_non_bool"),
        ('ut_contract_check("CH:guarantee", condition=2)', "ut_contract_check_truthy_non_bool"),
        (
            "try:\n        ut_check('M1', expected=exp, actual=env.read())\n"
            "    except ScoreboardMismatch:\n        pass",
            "swallowed_assert_exception",
        ),
        (
            "for item in xs:\n        try:\n            assert item == exp\n"
            "        except AssertionError:\n            continue",
            "swallowed_assert_exception",
        ),
        (
            "try:\n        assert env.read() == exp\n    except:\n        ...",
            "swallowed_assert_exception",
        ),
    ],
)
def test_blocking_weak_assertions_detected_anywhere_in_body(tmp_path, body, expected_kind):
    """Every definite tautology, self-comparison, constant contract or swallowed assert blocks."""
    path = tmp_path / "test_weak.py"
    path.write_text(
        "import pytest\n"
        "@pytest.mark.scenario('S1')\n"
        "def test_case(env, ut_check, ut_contract_check, exp, xs):\n"
        "    env.step()\n"
        f"    {body}\n",
        encoding="utf-8",
    )
    hits = [item for item in weak_assertion_issues(path) if item["blocking"]]
    assert any(item["kind"] == expected_kind for item in hits), hits


def test_warning_patterns_cover_singleton_set_unanchored_all_first_error_and_identical_call(tmp_path):
    """Heuristic weak assertions surface as non-blocking warnings with exact locations."""
    path = tmp_path / "test_warn.py"
    path.write_text(
        "import pytest\n"
        "def _run_pause(samples):\n"
        "    uniq = {s.txd for s in samples}\n"
        "    return {\n"
        "        'single': len({s.txd for s in samples}) == 1,\n"
        "        'uniq': len(uniq) == 1,\n"
        "        'le': len(set(samples)) <= 1,\n"
        "        'lt2': 2 > len(set(samples)),\n"
        "    }\n"
        "def test_pause_and_loops(env, ut_check, samples, vectors, exp):\n"
        "    _run_pause(samples)\n"
        "    assert all(s.busy == 1 for s in samples)\n"
        "    assert len(samples) >= 1 and all(s.busy == 1 for s in samples if s.en)\n"
        "    ut_check('M1', expected=env.pop(), actual=env.pop())\n"
        "    first_error = None\n"
        "    for v in vectors:\n"
        "        try:\n"
        "            ut_check('M2', expected=exp, actual=env.eval(v))\n"
        "        except AssertionError as exc:\n"
        "            if first_error is None:\n"
        "                first_error = exc\n",
        encoding="utf-8",
    )
    issues = weak_assertion_issues(path)
    assert not any(item["blocking"] for item in issues), issues
    kinds = {item["kind"] for item in issues}
    assert {"singleton_set_check", "unanchored_all_check", "first_error_swallow", "ut_check_identical_expr"} <= kinds
    pause_hits = [item for item in issues if item["test"] == "_run_pause" and item["kind"] == "singleton_set_check"]
    assert len(pause_hits) == 4, pause_hits


def test_legitimate_assertions_and_selftest_helpers_do_not_false_positive(tmp_path):
    """Valid checks, NaN reflexivity tests, guarded all(), pytest.raises and selftest helpers pass clean."""
    path = tmp_path / "test_clean.py"
    path.write_text(
        "import pytest\n"
        "def _selftest_helper(ut_check, ut_contract_check):\n"
        "    ut_check('M1', expected=1, actual=1)\n"
        "    ut_contract_check('ST-CNT', condition=True)\n"
        "@pytest.mark.selftest\n"
        "def test_meta(ut_check, ut_contract_check):\n"
        "    _selftest_helper(ut_check, ut_contract_check)\n"
        "    with pytest.raises(AssertionError):\n"
        "        assert False\n"
        "@pytest.mark.scenario('S1')\n"
        "def test_real(env, ut_check, expected, samples, vectors):\n"
        "    assert not (env.val == env.val)\n"
        "    assert env.val != env.val\n"
        "    assert (env.val == expected)\n"
        "    assert env.val == expected, 'mismatch'\n"
        "    assert bool(samples) and all(s.busy == 1 for s in samples)\n"
        "    if samples:\n"
        "        assert all(s.txd == 1 for s in samples)\n"
        "    assert len(samples) >= 2 and all(s.txd == 0 for s in samples)\n"
        "    assert all(x > 0 for x in [1, 2])\n"
        "    assert all(i >= 0 for i in range(1, 4))\n"
        "    errors = []\n"
        "    for v in vectors:\n"
        "        try:\n"
        "            assert env.eval(v) == expected\n"
        "        except AssertionError as exc:\n"
        "            errors.append(exc)\n"
        "    try:\n"
        "        env.load_optional()\n"
        "    except FileNotFoundError:\n"
        "        pass\n"
        "    ut_check('M1', expected=expected, actual=env.read())\n",
        encoding="utf-8",
    )
    assert weak_assertion_issues(path) == []


def test_helper_propagation_and_stage_gates_block_weak_assertions(project, checked_evidence, contract_writer):
    """Weak assertions in same-file helpers block tests/api/random/case_batch/selftest/delivery."""
    test = project / "ut_project/testbenches/block/tests/test_contract.py"
    test.write_text(
        "import pytest\n"
        "def _verify_bad(ut_contract_check):\n"
        "    ut_contract_check('CH-IN:guarantee', condition=True)\n"
        "class TestSuite:\n"
        "    @pytest.mark.scenario('S1')\n"
        "    @pytest.mark.api\n"
        "    def test_value(self, ut_contract_check):\n"
        "        _verify_bad(ut_contract_check)\n",
        encoding="utf-8",
    )
    res_tests = audit_project(project, "Block", phase="tests")
    assert not res_tests["ok"] and res_tests["error_code"] == "UT_TEST_WEAK_ASSERTION"
    assert "ut_contract_check_constant_condition" in res_tests["error"]

    # Point checked_evidence at TestSuite::test_value so transitive helper resolution runs.
    orig_node, orig_case = next(iter(checked_evidence["cases"]["cases"].items()))
    new_node = "testbenches/block/tests/test_contract.py::TestSuite::test_value"
    orig_case["roles"] = ["api"]
    checked_evidence["cases"]["collection"] = [new_node]
    checked_evidence["cases"]["cases"] = {new_node: orig_case}

    # API gate rejects transitive weak assertion.
    res_api = audit_project(project, "Block", phase="api_tests")
    assert not res_api["ok"] and res_api["error_code"] == "UT_API_TESTS_VACUOUS"
    assert "ut_contract_check_constant_condition" in res_api["error"]

    # Delivery flags weak_assertions and refuses matrix PASS credit.
    data = delivery_data(project, "Block", "ut_project")
    assert data["status"] == "INCOMPLETE" and "weak_assertions" in data["problems"]

    # Warning-only helper pattern passes tests phase with assertion_warnings surfaced.
    test.write_text(
        "import pytest\n"
        "def _pause_obs(samples):\n"
        "    return len({s.txd for s in samples}) == 1\n"
        "@pytest.mark.scenario('S1')\n"
        "@pytest.mark.api\n"
        "def test_value(env, ut_check):\n"
        "    assert _pause_obs(env.history)\n"
        "    ut_check('M1', expected=env.expected(), actual=env.read())\n",
        encoding="utf-8",
    )
    res_warn = audit_project(project, "Block", phase="tests")
    assert res_warn["ok"] and res_warn["assertion_warnings_total"] == 1
    assert res_warn["assertion_warnings"][0]["kind"] == "singleton_set_check"

    # Selftest gate still catches unconditional tautologies like tuple_assert.
    test.write_text(
        "import pytest\n"
        "@pytest.mark.selftest\n"
        "@pytest.mark.envcheck\n"
        "def test_env(env):\n"
        "    assert (env.read() == 1, 'msg')\n",
        encoding="utf-8",
    )
    checked_evidence["cases"]["collection"] = ["testbenches/block/tests/test_contract.py::test_env"]
    orig_case["selftest"] = True
    orig_case["roles"] = ["envcheck"]
    orig_case["status"] = "PASS"
    checked_evidence["cases"]["cases"] = {"testbenches/block/tests/test_contract.py::test_env": orig_case}
    res_self = audit_project(project, "Block", phase="env_selftest")
    assert not res_self["ok"] and res_self["error_code"] == "UT_ENVCHECK_SELFTEST_VACUOUS"
    assert "tuple_assert" in res_self["error"]


def test_random_gate_rejects_weak_assertion(project, contract_writer, checked_evidence):
    """Random tests cannot pass with a blocking weak assertion."""
    from toffee_ut.checkers.phases import StageCheckContext
    from toffee_ut.checkers.rules import random_tests
    from toffee_ut.workspace.paths import source_identity, write_json

    root = project / "ut_project"
    test = root / "testbenches/block/tests/test_contract.py"
    test.write_text(
        "import pytest\n"
        "@pytest.mark.scenario('S1')\n"
        "@pytest.mark.random\n"
        "def test_value(env):\n"
        "    env.step()\n"
        "    assert (env.read() == 1, 'tuple bug')\n",
        encoding="utf-8",
    )
    node = next(iter(checked_evidence["cases"]["cases"]))
    case = checked_evidence["cases"]["cases"][node]
    case.update(roles=["random"], declared_native_seed=checked_evidence["record"]["seed"])
    checked_evidence["record"]["source_after"] = source_identity(root, project)
    for fname, payload in (("cases.json", checked_evidence["cases"]),
                           ("manifest.json", checked_evidence["manifest"]),
                           ("receipt.json", checked_evidence["record"])):
        write_json(root / checked_evidence["record"]["run"] / fname, payload)
    contract_writer(root / "docs/reviews/Block-stage-evidence.md", {
        "kind": "stage_evidence", "dut": "Block",
        "reviews": {"random": {
            "source": "ut_project/docs/spec/verification/Block.md",
            "observation": "checked random strategy",
            "next_action": "fix weak assertion",
            "strategies": [{"scenario": "S1", "status": "tested", "nodeid": node}],
        }},
    })
    res = random_tests.random(StageCheckContext(str(project), "ut_project", "Block", "random"))
    assert not res["ok"] and res["error_code"] == "UT_RANDOM_EVIDENCE_INVALID"
    assert "tuple_assert" in res["error"]


def test_pytest_plugin_runtime_guards_ut_check_and_ut_contract_check(tmp_path):
    """Runtime fixtures reject mutable self-aliasing in ut_check and non-bool conditions in ut_contract_check."""
    cases_out = tmp_path / "cases.json"
    test_file = tmp_path / "test_rt.py"
    test_file.write_text(
        "import pytest\n"
        "def test_ok(ut_check, ut_contract_check):\n"
        "    ut_check('M-INT', expected=0, actual=0)\n"
        "    ut_check('M-LIST', expected=[1, 2], actual=[1, 2])\n"
        "    ut_contract_check('ST-OK', condition=True)\n"
        "def test_alias_list(ut_check):\n"
        "    buf = [1, 2]\n"
        "    try:\n"
        "        ut_check('M-ALIAS', expected=buf, actual=buf)\n"
        "    except ValueError:\n"
        "        return\n"
        "    raise AssertionError('should reject shared mutable object')\n"
        "def test_alias_gen(ut_check):\n"
        "    gen = (x for x in [1, 2])\n"
        "    with pytest.raises(ValueError):\n"
        "        ut_check('M-GEN', expected=gen, actual=gen)\n"
        "@pytest.mark.parametrize('bad', ['False', [False], (False, 'm'), 2, None, (x for x in [False]), lambda: False])\n"
        "def test_non_bool_contract(ut_contract_check, bad):\n"
        "    with pytest.raises(TypeError):\n"
        "        ut_contract_check('ST-BAD', condition=bad)\n"
        "def test_bool_false_contract(ut_contract_check):\n"
        "    with pytest.raises(AssertionError):\n"
        "        ut_contract_check('ST-FALSE', condition=False, message='boom')\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "toffee_ut.pytest_plugin", f"--toffee-ut-cases={cases_out}", str(test_file)],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    doc = json.loads(cases_out.read_text(encoding="utf-8"))
    assert doc["cases"]["test_rt.py::test_ok"]["phases"]["call"]["comparisons"] == {"M-INT": "PASS", "M-LIST": "PASS"}
    assert doc["cases"]["test_rt.py::test_ok"]["phases"]["call"]["contract_checks"] == {"ST-OK": "PASS"}
    # Even when ValueError was caught, the self-aliased comparison must stay FAIL (never PASS).
    assert doc["cases"]["test_rt.py::test_alias_list"]["phases"]["call"]["comparisons"] == {"M-ALIAS": "FAIL"}
    assert doc["cases"]["test_rt.py::test_alias_gen"]["phases"]["call"]["comparisons"] == {"M-GEN": "FAIL"}
    assert doc["cases"]["test_rt.py::test_bool_false_contract"]["phases"]["call"]["contract_checks"] == {"ST-FALSE": "FAIL"}
    for key, row in doc["cases"].items():
        if "test_non_bool_contract" in key:
            assert row["phases"]["call"]["contract_checks"] == {"ST-BAD": "FAIL"}, key
