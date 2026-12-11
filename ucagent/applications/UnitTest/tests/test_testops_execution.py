#!/usr/bin/env python3
"""Execution-state and target-path tests for pytest tools."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from unit_test.testops import RunPyTest, classify_pytest_execution
from ucagent import Config
from ucagent.util.config import save_runtime_config
from unit_test.report_store import (
    TestProtocolRuntimeHook,
    load_current_test_report,
)
from unit_test.checkers.toffee_report import load_toffee_report
from unit_test.testops import RunUnityChipTest


@pytest.mark.skipif(not shutil.which("verilator_coverage"), reason="Requires the Verilator coverage CLI")
def test_line_report_excludes_toggle_hits(tmp_path):
    """A toggle hit cannot turn an uncovered and executable source line into a hit."""
    from unit_test.pytest_report import write_line_coverage

    native = tmp_path / "test.dat"
    native.write_bytes(
        b"# SystemC::Coverage-3\n"
        b"C '\x01f\x02DUT.v\x01l\x021\x01t\x02line\x01page\x02v_line/DUT\x01o\x02block' 0\n"
        b"C '\x01f\x02DUT.v\x01l\x021\x01t\x02toggle\x01page\x02v_toggle/DUT\x01o\x02signal' 9\n"
    )
    report = write_line_coverage(tmp_path / "line_dat", [{"path": str(native), "ignore": None}])
    assert report["total"] == 1 and report["hints"] == 0
    assert "DA:1,0" in (tmp_path / "line_dat/merged.info").read_text()


def test_vcs_report_requires_evidence_for_the_selected_cases(tmp_path, monkeypatch):
    """Accept Picker evidence only when it covers exactly the requested test names."""
    from unit_test.pytest_report import write_line_coverage
    from unit_test.report_utils import parse_un_coverage_json

    database = tmp_path / "DUT.vdb"
    helper = tmp_path / "DUT" / "coverage" / "coverage"
    source = tmp_path / "DUT.v"
    source.write_text("module DUT;\nendmodule\n")
    inputs = [
        {"path": str(tmp_path / f"case_{case}.vdb"), "ignore": None,
         "database": str(database), "helper": str(helper), "test": case}
        for case in ("b", "a")
    ]
    evidence = {
        "schema_version": 1, "success": True, "simulator": "vcs",
        "query": {"tests": ["a", "b"]}, "errors": [],
        "metrics": {"line": {"total": 2, "covered": 1, "uncovered": 1}},
        "items": [{"kind": "line", "file": str(source), "line": 2, "module": "DUT"}],
    }

    def query(command, **kwargs):
        assert command == [str(helper), "--database", str(database), "--kind", "line",
                           "--test", "a", "--test", "b"]
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(evidence))

    monkeypatch.setattr(subprocess, "run", query)
    report = write_line_coverage(tmp_path / "line_dat", inputs)
    assert report == {"total": 2, "hints": 1, "error": ""}
    coverage = parse_un_coverage_json("line_dat/code_coverage.json", str(tmp_path))
    assert coverage["uncoverage_detail"] == [{"module_name": "DUT", "lines_uncovered": "DUT.v:2-2"}]

    ignore_file = tmp_path / "DUT.ignore"
    for row in inputs:
        row["ignore"] = str(ignore_file)
    ignore_file.write_text("*/DUT/DUT_top.sv\n")
    assert write_line_coverage(tmp_path / "line_dat", inputs) == report
    ignore_file.write_text("*/DUT.v:1-2\n")
    with pytest.raises(ValueError, match="cannot apply custom exclusions"):
        write_line_coverage(tmp_path / "line_dat", inputs)

    ignore_file.write_text("")
    evidence["query"]["tests"] = ["a", "stale"]
    with pytest.raises(ValueError, match="selected VCS cases"):
        write_line_coverage(tmp_path / "line_dat", inputs)


@pytest.mark.parametrize("workers", ["", "-n 2"])
def test_toffee2_report_preserves_checkpoints_and_parameterized_failures(tmp_path, workers):
    """Run the current interpreter's real pytest and Toffee with serial and xdist execution."""
    test_dir = tmp_path / "tests"
    test_dir.mkdir()
    (test_dir / "test_signal.py").write_text(
        '''
import pytest
from unit_test.coverage import CovGroup
from unit_test.pytest_report import set_func_coverage

@pytest.fixture
def group(request):
    coverage = CovGroup("FG-SIGNAL")
    coverage.add_watch_point(1, {"CK-ONE": lambda value: value == 1}, name="FC-READ")
    yield coverage
    set_func_coverage(request, [coverage])

@pytest.mark.parametrize("value", [1, 2])
def test_signal(group, value):
    group.mark_function("FC-READ", test_signal, ["CK-ONE"])
    group.sample()
    assert value == 1
''',
        encoding="utf-8",
    )
    tool = RunUnityChipTest(workspace=str(tmp_path))
    report, _, _ = tool.do("tests", workers, timeout=30, return_all_checks=True, return_test_details=True)

    assert report["run_test_success"]
    assert report["tests"]["test_case_instances"] == {
        "tests/test_signal.py::test_signal": [
            {"node_id": "tests/test_signal.py::test_signal[2]", "status": "FAILED"}
        ]
    }
    source, = report["tests"]["test_cases"]
    assert report["tests"]["test_case_details"][source]["exception_type"] == "AssertionError"
    assert report["test_case_with_check_point_list"] == {source: ["FG-SIGNAL/FC-READ/CK-ONE"]}
    assert report["unhit_check_point"] == 0


def test_collection_failure_invalidates_previous_direct_pytest_report(tmp_path):
    """A failed rerun must leave no successful test or line-coverage evidence."""
    from unit_test import pytest_report

    report = tmp_path / "report"
    report.mkdir()
    (report / "line_dat").mkdir()
    artifacts = ["toffee_report.json", "index.html", "coverage.html",
                 "line_dat/code_coverage.json", "line_dat/merged.info"]
    for artifact in artifacts:
        (report / artifact).write_text("stale")
    (report / "README.txt").write_text("keep")
    (tmp_path / "test_broken.py").write_text("def test_broken(:\n    pass\n")
    result = subprocess.run(
        [sys.executable, "-P", "-m", "pytest", "-p", "unit_test.pytest_report",
         f"--ucagent-report-dir={report}", "-q"],
        cwd=tmp_path,
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
             "PYTHONPATH": str(Path(pytest_report.__file__).resolve().parents[1])},
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 2, result.stdout + result.stderr
    assert not any((report / artifact).exists() for artifact in artifacts)
    assert (report / "README.txt").is_file()


def test_run_pytest_rejects_repeated_test_directory_prefix(tmp_path):
    test_dir = tmp_path / "unit_test" / "tests"
    test_dir.mkdir(parents=True)
    (test_dir / "test_demo.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    tool = RunPyTest()

    passed, _stdout, stderr = tool.do(
        str(test_dir),
        pytest_ex_args="unit_test/tests/test_demo.py::test_ok",
        return_stderr=True,
    )

    assert passed is False
    assert tool.last_execution["diagnostic_code"] == (
        "PYTEST_TARGET_DIRECTORY_PREFIX"
    )
    diagnostic = json.loads(stderr)
    assert diagnostic["provided_target"] == (
        "unit_test/tests/test_demo.py::test_ok"
    )
    assert diagnostic["correct_target"] == "test_demo.py::test_ok"
    assert diagnostic["pytest_working_directory"] == str(test_dir)


def test_run_pytest_relative_target_executes_without_identity_rewrite(tmp_path):
    test_dir = tmp_path / "tests"
    test_dir.mkdir()
    (test_dir / "test_demo.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    tool = RunPyTest()

    passed, stdout, stderr = tool.do(
        str(test_dir),
        pytest_ex_args="test_demo.py::test_ok",
        return_stdout=True,
        return_stderr=True,
    )

    assert passed is True
    assert tool.last_execution["diagnostic_code"] == "OK"
    assert "1 passed" in stdout
    assert stderr == ""


def test_run_pytest_trusted_import_root_precedes_workspace(tmp_path, monkeypatch):
    """Internal generated packages must win over same-named input directories."""

    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "pytest.py").write_text("raise AssertionError('shadowed pytest')\n")
    workspace_package = tmp_path / "dut"
    workspace_package.mkdir()
    (workspace_package / "__init__.py").write_text(
        "SOURCE = 'workspace'\n", encoding="utf-8"
    )
    private_root = tmp_path / "private"
    private_package = private_root / "dut"
    private_package.mkdir(parents=True)
    (private_package / "__init__.py").write_text(
        "SOURCE = 'private'\n", encoding="utf-8"
    )
    (tests / "test_import.py").write_text(
        "import dut\n\ndef test_import_priority():\n"
        "    assert dut.SOURCE == 'private'\n",
        encoding="utf-8",
    )
    tool = RunPyTest().set_extra_python_paths([str(private_root)])
    monkeypatch.chdir(tmp_path)

    passed, stdout, stderr = tool.do(
        str(tests),
        pytest_ex_args="test_import.py",
        return_stdout=True,
        return_stderr=True,
        python_paths=[str(tmp_path)],
    )

    assert passed is True
    assert "1 passed" in stdout
    assert stderr == ""


def test_run_pytest_missing_target_preserves_pytest_diagnostic(tmp_path):
    tool = RunPyTest()

    passed, _stdout, stderr = tool.do(
        str(tmp_path),
        pytest_ex_args="missing.py::test_missing",
        return_stderr=True,
    )

    assert passed is False
    assert tool.last_execution["diagnostic_code"] == "PYTEST_TARGET_NOT_FOUND"
    assert "file or directory not found" in stderr


def test_run_pytest_collection_error_is_not_reported_as_a_test_run(tmp_path):
    test_file = tmp_path / "test_broken.py"
    test_file.write_text("def test_broken(:\n    pass\n", encoding="utf-8")
    tool = RunPyTest()

    passed, stdout, stderr = tool.do(
        str(tmp_path),
        pytest_ex_args="test_broken.py",
        return_stdout=True,
        return_stderr=True,
    )

    assert passed is False
    assert tool.last_execution["invocation_success"] is False
    assert tool.last_execution["diagnostic_code"] == "PYTEST_COLLECTION_ERROR"
    assert "SyntaxError" in stdout + stderr


def test_assertion_failure_requires_a_nonempty_report_to_be_usable():
    without_report = classify_pytest_execution(
        1, "1 failed", "", report_exists=False, report_has_tests=False
    )
    with_report = classify_pytest_execution(
        1, "1 failed", "", report_exists=True, report_has_tests=True
    )

    assert without_report["diagnostic_code"] == "PYTEST_ASSERTION_FAILURE"
    assert without_report["invocation_success"] is False
    assert with_report["diagnostic_code"] == "PYTEST_ASSERTION_FAILURE"
    assert with_report["invocation_success"] is True


def test_runtime_file_error_is_not_mislabeled_as_a_missing_pytest_target():
    execution = classify_pytest_execution(
        1,
        "FileNotFoundError: [Errno 2] No such file or directory: 'vectors.json'",
        "",
        report_exists=True,
        report_has_tests=True,
    )

    assert execution["diagnostic_code"] == "PYTEST_ASSERTION_FAILURE"
    assert execution["invocation_success"] is True


@pytest.mark.parametrize(
    ("report_content", "expected_code"),
    [
        (None, "TOFFEE_REPORT_MISSING"),
        ("{invalid json", "TOFFEE_REPORT_INVALID"),
    ],
)
def test_unit_test_reports_missing_or_invalid_toffee_output(
    tmp_path, monkeypatch, report_content, expected_code
):
    test_dir = tmp_path / "tests"
    test_dir.mkdir()
    tool = RunUnityChipTest(workspace=str(tmp_path), report_dir="report")

    def fake_run_pytest(self, *_args, **_kwargs):
        self.last_execution = {
            "pytest_returncode": 0,
            "invocation_success": True,
            "diagnostic_code": "OK",
            "report_exists": False,
            "report_has_tests": False,
        }
        self._last_process_stdout = "1 passed"
        self._last_process_stderr = ""
        if report_content is not None:
            report_dir = Path(self.result_dir)
            report_dir.mkdir(parents=True, exist_ok=True)
            (report_dir / self.result_json_path).write_text(
                report_content, encoding="utf-8"
            )
        return True, "1 passed", ""

    monkeypatch.setattr(RunPyTest, "do", fake_run_pytest)

    report, _stdout, _stderr = tool.do("tests")

    assert report["run_test_success"] is False
    assert report["execution"]["diagnostic_code"] == expected_code
    assert report["execution"]["pytest_diagnostic_code"] == "OK"
    assert report["execution"]["invocation_success"] is False


def test_unit_test_publishes_current_report_with_invocation_context(
    tmp_path, monkeypatch
):
    cfg = Config(
        {
            "runtime_options": {
                "need_ref_model": False,
                "mock_components_enabled": False,
            },
            "tools": {"RunTestCases": {"test_dir": "tests"}},
        }
    )
    cfg._temp_cfg = {"DUT": "Demo", "OUT": "unit_test"}
    save_runtime_config(
        str(tmp_path), cfg, snapshot_hooks=[TestProtocolRuntimeHook()]
    )
    test_dir = tmp_path / "tests"
    test_dir.mkdir()
    test_file = test_dir / "test_demo.py"
    test_file.write_text("def test_failure():\n    assert False\n", encoding="utf-8")
    tool = RunUnityChipTest(workspace=str(tmp_path), report_dir="report")
    tool.set_report_context(
        {
            "source": "checker",
            "stage_index": 22,
            "stage_name": "basic_api_functional_test",
        }
    )

    def fake_run_pytest(self, *_args, **_kwargs):
        self.last_execution = {
            "pytest_returncode": 1,
            "invocation_success": False,
            "diagnostic_code": "PYTEST_ASSERTION_FAILURE",
            "report_exists": False,
            "report_has_tests": False,
        }
        self._last_process_stdout = "1 failed"
        self._last_process_stderr = ""
        report_dir = Path(self.result_dir)
        report_dir.mkdir(parents=True, exist_ok=True)
        abstract_key = f"{test_file}:1-2::test_failure"
        (report_dir / self.result_json_path).write_text(
            json.dumps(
                {
                    "test_abstract_info": {abstract_key: "FAILED"},
                    "coverages": {"functional": {}},
                }
            ),
            encoding="utf-8",
        )
        return False, "1 failed", ""

    monkeypatch.setattr(RunPyTest, "do", fake_run_pytest)

    report, _stdout, _stderr = tool.do("tests", pytest_ex_args="test_demo.py")
    published = load_current_test_report(str(tmp_path))

    assert published["schema_version"] == 1
    assert published["report"] == report
    assert published["report"]["tests"]["fails"] == 1
    assert published["context"] == {
        "source": "checker",
        "stage_index": 22,
        "stage_name": "basic_api_functional_test",
        "test_dir_or_file": "tests",
        "pytest_ex_args": "test_demo.py",
        "result_path": str(tmp_path / "report/toffee_report.json"),
    }


def test_toffee_report_lists_only_failed_parameterized_instances(tmp_path):
    test_file = tmp_path / "unit_test" / "tests" / "test_demo.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text(
        "def test_value(value):\n    assert value == 0\n", encoding="utf-8"
    )
    abstract_key = f"{test_file}:1-2::test_value"

    def raw_test(node: str, status: str) -> dict:
        return {
            "nodeid": f"{test_file}::{node}",
            "source": abstract_key,
            "phases": [
                {
                    "phase": "call",
                    "status": {"word": status},
                }
            ],
            "status": {"word": status},
        }

    report_path = tmp_path / "toffee_report.json"
    report_path.write_text(
        json.dumps(
            {
                "test_abstract_info": {abstract_key: "FAILED"},
                "tests": [
                    raw_test("test_value[0]", "PASSED"),
                    raw_test("test_value[1]", "FAILED"),
                ],
                "coverages": {"functional": {}},
            }
        ),
        encoding="utf-8",
    )

    report = load_toffee_report(
        str(report_path), str(tmp_path), True, return_all_checks=False
    )

    assert report["tests"]["test_case_instances"] == {
        "unit_test/tests/test_demo.py::test_value": [
            {
                "node_id": "unit_test/tests/test_demo.py::test_value[1]",
                "status": "FAILED",
            }
        ]
    }


def test_classifier_ignores_failure_phrases_in_passing_runs():
    """A returncode-0 run stays OK even when its output mentions failures."""

    passing = classify_pytest_execution(
        0,
        "test_transaction ... assert raised TimeoutError('transaction timed out')\n"
        "1 passed in 0.02s",
        "file or directory not found: fixture hint printed by a test",
        report_exists=True,
        report_has_tests=True,
    )
    assert passing["diagnostic_code"] == "OK"
    assert passing["invocation_success"] is True

    timed_out = classify_pytest_execution(
        1, "!!! KeyboardInterrupt !!!", "test timed out", report_exists=False
    )
    assert timed_out["diagnostic_code"] == "PYTEST_TIMEOUT"
    assert timed_out["invocation_success"] is False

    collection = classify_pytest_execution(
        2, "ERROR: error collecting tests", "", report_exists=False
    )
    assert collection["diagnostic_code"] == "PYTEST_COLLECTION_ERROR"


def test_run_pytest_does_not_inject_simulator_log_level(tmp_path, monkeypatch):
    """The framework pytest executor adds no domain-specific child env."""

    monkeypatch.delenv("XSPCOMM_LOG_LEVEL", raising=False)
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_env_probe.py").write_text(
        "import os\n"
        "from pathlib import Path\n\n"
        "def test_env_probe():\n"
        "    Path('env_probe.txt').write_text(\n"
        "        os.environ.get('XSPCOMM_LOG_LEVEL', '<unset>'),\n"
        "        encoding='utf-8',\n"
        "    )\n",
        encoding="utf-8",
    )
    tool = RunPyTest()

    passed, _stdout, _stderr = tool.do(
        str(tests),
        pytest_ex_args="test_env_probe.py",
    )

    assert passed is True
    assert (tests / "env_probe.txt").read_text(encoding="utf-8") == "<unset>"


def test_run_unity_chip_test_defaults_simulator_log_level(tmp_path, monkeypatch):
    """The plugin runner forwards XSPCOMM_LOG_LEVEL into the child pytest env."""

    captured = {}

    def fake_run_pytest(
        tool,
        test_dir_or_file,
        pytest_ex_args,
        return_stdout,
        return_stderr,
        timeout,
        pytest_ex_env,
        run_manager=None,
        **kwargs,
    ):
        captured.update(pytest_ex_env)
        return True, "", ""

    monkeypatch.delenv("XSPCOMM_LOG_LEVEL", raising=False)
    monkeypatch.setattr(RunPyTest, "do", fake_run_pytest)
    tool = RunUnityChipTest(
        workspace=str(tmp_path),
        result_dir=str(tmp_path / "uc_test_report"),
    )

    tool.do("tests", pytest_ex_env={"UC_IS_IMP_TEMPLATE": "true"})

    assert captured == {"UC_IS_IMP_TEMPLATE": "true", "XSPCOMM_LOG_LEVEL": "4",
                        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}

@pytest.mark.parametrize("raw_output", ["non-ASCII output: café".encode("utf-8"), b"native log: \xff"])
@pytest.mark.parametrize("exit_code", [0, 1])
def test_run_pytest_decodes_native_output_independently_of_parent_locale(tmp_path, monkeypatch, raw_output, exit_code):
    """A simulator changing the parent locale must not discard valid pytest results."""
    binary = tmp_path / "pytest"
    binary.write_text("#!" + sys.executable + "\nimport os\nos.write(1, " + repr(raw_output) +
                      ")\nos.write(2, " + repr(raw_output) + ")\nraise SystemExit(" + str(exit_code) + ")\n", encoding="utf-8")
    binary.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(binary))
    monkeypatch.setattr(subprocess, "_text_encoding", lambda: "ascii")
    tool = RunPyTest()

    passed, stdout, stderr = tool.do(str(tmp_path), return_stdout=True, return_stderr=True)

    assert passed is (exit_code == 0)
    assert stdout == raw_output.decode("utf-8", errors="replace")
    assert stderr == stdout
    assert tool.last_execution["pytest_returncode"] == exit_code
    assert tool.last_execution["diagnostic_code"] == ("OK" if exit_code == 0 else "PYTEST_ASSERTION_FAILURE")


def test_pytest_large_logs_keep_full_diagnostics_outside_returned_tail(tmp_path, monkeypatch):
    """Logs are complete on disk and an early collection error still gates the result."""
    script = tmp_path / "fake-pytest"
    script.write_text("#!" + sys.executable + "\nimport os\n"
                      "os.write(1, b'ERROR collecting tests\\n')\n"
                      "for _ in range(128): os.write(1, b'x' * 65536)\n"
                      "os.write(1, b'LATEST\\n')\nraise SystemExit(2)\n")
    script.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(script))
    tool = RunPyTest()
    passed, stdout, _ = tool.do(str(tmp_path), return_stdout=True)
    assert not passed
    assert len(stdout) < 66000 and stdout.endswith("LATEST\n") and "omitted" in stdout
    assert "ERROR collecting" not in stdout
    assert tool.last_execution["diagnostic_code"] == "PYTEST_COLLECTION_ERROR"
    path = Path(tool.last_execution["stdout_log"])
    assert path.stat().st_size > 8 * 1024 * 1024
    with path.open() as stream:
        assert stream.readline() == "ERROR collecting tests\n"
    assert len(tool._last_process_stdout) < 66000


def test_pytest_timeout_retains_logs_and_is_never_an_accepted_run(tmp_path, monkeypatch):
    """A timed-out process leaves readable logs and an explicit invocation failure."""
    script = tmp_path / "fake-pytest"
    script.write_text("#!" + sys.executable + "\nimport os, time\nos.write(1,b'before timeout\\n')\ntime.sleep(10)\n")
    script.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(script))
    tool = RunPyTest()
    passed, stdout, stderr = tool.do(str(tmp_path), timeout=.1, return_stdout=True, return_stderr=True)
    assert not passed and not tool.last_execution["invocation_success"]
    assert tool.last_execution["diagnostic_code"] == "PYTEST_TIMEOUT"
    assert stdout == "before timeout\n" and "timed out" in stderr
    assert Path(tool.last_execution["stderr_log"]).read_text() == stderr


def test_log_scan_preserves_diagnostics_across_chunk_boundaries(tmp_path):
    """Diagnostic extraction survives split tokens and arbitrarily long whitespace."""
    from unit_test.testops import _read_pytest_log

    path = tmp_path / "stdout.log"
    path.write_text("x" * (65536 - 5) + "timed out\ncollected" + " " * 200000 + "0\titems\n")
    tail, diagnostic = _read_pytest_log(path)
    assert "timed out" in diagnostic and "collected 0 items" in diagnostic
    assert len(tail) < 66000


@pytest.mark.parametrize(
    ("report_dir", "message"),
    [
        ("/absolute/report", "relative to the workspace"),
        ("", "non-empty"),
        (".", "inside the workspace"),
        ("../escape", "inside the workspace"),
    ],
)
def test_unity_test_rejects_report_dir_outside_workspace(
    tmp_path, report_dir, message
):
    """A result directory outside the workspace must be refused, not deleted."""

    with pytest.raises(ValueError, match=message):
        RunUnityChipTest(workspace=str(tmp_path), report_dir=report_dir)


def test_unity_test_workspace_reset_keeps_report_dir_inside_workspace(tmp_path):
    """Repeated workspace binding must not re-append the result directory."""

    tool = RunUnityChipTest(workspace=str(tmp_path), report_dir="report")
    nested = tmp_path / "nested"

    tool.set_workspace(str(nested))

    assert Path(tool.result_dir).parent == nested.resolve()
    assert Path(tool.result_dir).name == "report"


def test_unity_test_removes_only_its_result_dir_before_running(tmp_path, monkeypatch):
    """Clearing stale results must not touch files next to the result directory."""

    workspace = tmp_path / "workspace"
    result_dir = workspace / "uc_test_report"
    result_dir.mkdir(parents=True)
    (result_dir / "stale.json").write_text("{}", encoding="utf-8")
    protected = workspace / "keep.txt"
    protected.write_text("keep", encoding="utf-8")
    tool = RunUnityChipTest(workspace=str(workspace))

    def fake_run_pytest(self, *_args, **_kwargs):
        self.last_execution = {
            "pytest_returncode": 0,
            "invocation_success": True,
            "diagnostic_code": "OK",
            "report_exists": False,
            "report_has_tests": False,
        }
        self._last_process_stdout = "1 passed"
        self._last_process_stderr = ""
        return True, "1 passed", ""

    monkeypatch.setattr(RunPyTest, "do", fake_run_pytest)

    tool.do("tests")

    assert not result_dir.exists()
    assert protected.read_text(encoding="utf-8") == "keep"
