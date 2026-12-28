"""Focused DesignWithPPA workflow tests: rtl backend."""

from __future__ import annotations

import helpers  # noqa: F401  (runs the plugin sys.path bootstrap first)

from helpers import (
    PLUGIN_SOURCE,
    _chisel_config,
    _config,
    _rtl_rows,
    _write_json,
    _write_workspace_python_dut,
    _write_yaml,
)

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import pytest
from design_with_ppa.checkers import (  # noqa: E402
    DesignAllPassBatchTestsChecker,
    DesignArchitectureChecker,
    DesignCoverageGroupBatchChecker,
    DesignCoverageStructureChecker,
    DesignDocumentationSyncChecker,
    DesignFinalDeliveryChecker,
    DesignFunctionalContractChecker,
    DesignInputContractChecker,
    DesignDutApiChecker,
    DesignLabelStructureChecker,
    DesignLineMapReferenceChecker,
    DesignMarkdownFileFormatChecker,
    DesignObservationContractChecker,
    DesignObservationInstrumentationChecker,
    DesignRandomTestCasesChecker,
    DesignRefineTestCasesChecker,
    DesignLabelStructureRefineChecker,
    DesignSpecLineMapBatchChecker,
    DesignTestTemplateChecker,
    DesignPythonAllPassChecker,
    PPABaseCharacterizationChecker,
    PPABestVersionChecker,
    PPACandidateOptimizationChecker,
    PPAIterationChecker,
    PPAResultArtifactsChecker,
    PerformanceArtifactChecker,
    PerformanceContractChecker,
    PerformanceTestContractChecker,
    PythonAdapterContractChecker,
    PythonEnvFixtureContractChecker,
    PythonExecutableSpecChecker,
    PythonReferenceContractChecker,
    PythonReferenceRegressionChecker,
    RTLAllPassRegressionChecker,
    RTLBackendBuildChecker,
    RTLLineCoverageChecker,
    RTLSourceEvidenceChecker,
    _api_assertion_quality_violations,
    _actionable_checker_failure,
    _bounded_checker_value,
    _cleanup_transient_coverage_data,
    _coverage_fixture_lifecycle_violations,
    _hash_rows,
    _ppa_selection_score,
    _public_pytest_failure,
    _pytest_evidence,
    _rtl_regression_failure_evidence,
    _run_pytest,
    _run_workflow_ppa,
    select_best_accepted_record,
)
from design_with_ppa.contracts import sha256_file
from design_with_ppa.rtl import (  # noqa: E402
    CHISEL_MILL_VERSION,
    CHISEL_SCALA_VERSION,
    CHISEL_VERSION,
    ChiselLanguageBackend,
    PreparedRTL,
    RTLLanguageBackend,
    RTLLanguageError,
    RTLPreparationRequest,
    RTLSourceTemplate,
    RTLSourceValidation,
    available_rtl_languages,
    build_rtl_template_context,
    discover_rtl_libraries,
    discover_rtl_sources,
    _workspace_python_dut_root,
    register_rtl_language,
    resolve_rtl_config,
    unregister_rtl_language,
)
from ucagent import (  # noqa: E402
    Config,
)
from ucagent.util.config import (  # noqa: E402
    build_runtime_config,
    get_config,
    load_yaml_with_env_vars,
    save_runtime_config,
)




def test_rtl_backend_checker_reports_synthesis_smoke_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The backend builder must not run when synthesis rejects RTL or hierarchy."""

    architecture = tmp_path / "output" / "dut_architecture.md"
    architecture.parent.mkdir(parents=True)
    architecture.write_text(
        "\n# Architecture\n\n```yaml\narchitecture:\n  rtl_language: verilog\n  top_module: dut\n```\n",
        encoding="utf-8",
    )
    rtl = tmp_path / "output" / "rtl" / "dut.v"
    rtl.parent.mkdir(parents=True)
    rtl.write_text("module broken;\n", encoding="ascii")
    monkeypatch.setattr("design_with_ppa.checkers.rtl_validation.shutil.which", lambda name: name)
    monkeypatch.setattr(
        "design_with_ppa.checkers.runtime.subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args=args[0], returncode=1, stdout="", stderr="syntax error"
        ),
    )
    checker = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=_config(),
    ).set_workspace(str(tmp_path))
    passed, result = checker.do_check()
    assert passed is False
    assert result["error_code"] == "rtl_synthesis_failed"
    assert "syntax error" in result["observed"]["stderr_tail"]




def test_rtl_backend_call_time_timeout_raises_subprocess_budgets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Check/Complete call-time timeout above the gate default must raise build budgets."""

    architecture = tmp_path / "output" / "dut_architecture.md"
    architecture.parent.mkdir(parents=True)
    architecture.write_text(
        "\n# Architecture\n\n```yaml\narchitecture:\n  rtl_language: verilog\n  top_module: dut\n```\n",
        encoding="utf-8",
    )
    rtl = tmp_path / "output" / "rtl" / "dut.v"
    rtl.parent.mkdir(parents=True)
    rtl.write_text(
        "module dut(input a, output y); assign y = a; endmodule\n",
        encoding="ascii",
    )
    monkeypatch.setattr("design_with_ppa.checkers.rtl_validation.shutil.which", lambda name: name)
    observed_timeouts: dict[str, int] = {}

    def fake_run(command, **kwargs):
        """Pass early steps, then time out at the managed export step."""

        if command[:2] == ["picker", "--version"]:
            return subprocess.CompletedProcess(command, 0, "picker 1.0", "")
        if command[:2] == ["picker", "export"]:
            observed_timeouts["picker_export"] = kwargs.get("timeout")
            raise subprocess.TimeoutExpired(command, kwargs.get("timeout") or 0)
        observed_timeouts["yosys_smoke"] = kwargs.get("timeout")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("design_with_ppa.checkers.runtime.subprocess.run", fake_run)
    checker = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=_config(),
    ).set_workspace(str(tmp_path))

    passed, result = checker.do_check(timeout=5000)

    assert passed is False
    assert result["error_code"] == "rtl_validation_prepare_timeout"
    assert observed_timeouts["yosys_smoke"] == 5000
    assert observed_timeouts["picker_export"] == 5000
    assert result["observed"]["timeout_seconds"] == 5000
    assert "exceeded 5000 seconds" in result["error"]


@pytest.mark.parametrize("call_timeout", [None, 5])
def test_rtl_backend_call_time_timeout_below_gate_keeps_configured_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, call_timeout: int | None
) -> None:
    """A missing or smaller call-time timeout never lowers the configured budget."""

    architecture = tmp_path / "output" / "dut_architecture.md"
    architecture.parent.mkdir(parents=True)
    architecture.write_text(
        "\n# Architecture\n\n```yaml\narchitecture:\n  rtl_language: verilog\n  top_module: dut\n```\n",
        encoding="utf-8",
    )
    rtl = tmp_path / "output" / "rtl" / "dut.v"
    rtl.parent.mkdir(parents=True)
    rtl.write_text(
        "module dut(input a, output y); assign y = a; endmodule\n",
        encoding="ascii",
    )
    monkeypatch.setattr("design_with_ppa.checkers.rtl_validation.shutil.which", lambda name: name)
    observed_timeouts: dict[str, int] = {}

    def fake_run(command, **kwargs):
        """Pass early steps, then time out at the managed export step."""

        if command[:2] == ["picker", "--version"]:
            return subprocess.CompletedProcess(command, 0, "picker 1.0", "")
        if command[:2] == ["picker", "export"]:
            observed_timeouts["picker_export"] = kwargs.get("timeout")
            raise subprocess.TimeoutExpired(command, kwargs.get("timeout") or 0)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("design_with_ppa.checkers.runtime.subprocess.run", fake_run)
    checker = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=_config(),
    ).set_workspace(str(tmp_path))

    if call_timeout is None:
        passed, result = checker.do_check()
    else:
        passed, result = checker.do_check(timeout=call_timeout)

    assert passed is False
    assert result["error_code"] == "rtl_validation_prepare_timeout"
    assert observed_timeouts["picker_export"] == 10
    assert result["observed"]["timeout_seconds"] == 10
    assert "exceeded 10 seconds" in result["error"]


def test_rtl_backend_synthesis_diagnostic_locates_simulation_only_verilog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Verilog parser failure identifies the authored non-synthesizable construct."""

    architecture = tmp_path / "output" / "dut_architecture.md"
    architecture.parent.mkdir(parents=True)
    architecture.write_text(
        "\n# Architecture\n\n```yaml\narchitecture:\n  rtl_language: verilog\n  top_module: dut\n```\n",
        encoding="utf-8",
    )
    rtl = tmp_path / "output" / "rtl" / "dut.v"
    rtl.parent.mkdir(parents=True)
    rtl.write_text(
        "`default_nettype none\nmodule dut;\n  real value;\nendmodule\n",
        encoding="ascii",
    )
    monkeypatch.setattr("design_with_ppa.checkers.rtl_validation.shutil.which", lambda name: name)
    monkeypatch.setattr(
        "design_with_ppa.checkers.runtime.subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args=args[0], returncode=1, stdout="", stderr="unexpected TOK_REAL"
        ),
    )

    checker = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=_config(),
    ).set_workspace(str(tmp_path))
    passed, result = checker.do_check()

    assert passed is False
    assert result["error_code"] == "rtl_synthesis_failed"
    assert result["location"] == "output/rtl/dut.v:3"
    assert result["observed"]["tests_not_run"].startswith("RTL regression")
    assert result["observed"]["coverage_pipeline"][0]["step"] == "synthesis"
    assert result["observed"]["coverage_pipeline"][0]["status"] == "blocked"
    assert all(
        step["status"] == "not_run"
        for step in result["observed"]["coverage_pipeline"][1:]
    )
    assert result["observed"]["synthesis_hazards"] == [
        {
            "path": "output/rtl/dut.v",
            "line": 3,
            "construct": "real/realtime/time declaration",
            "guidance": (
                "Replace real-valued state or arithmetic with fixed-width integer datapaths, "
                "explicit scaling, and lookup/case thresholds derived from the architecture contract."
            ),
        }
    ]
    assert "fixed-width" in result["next_action"]




def test_rtl_backend_rejects_authored_literal_width_truncation_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deterministic constant truncation must be fixed before RTL regression."""

    architecture = tmp_path / "output" / "dut_architecture.md"
    architecture.parent.mkdir(parents=True)
    architecture.write_text(
        "\n# Architecture\n\n```yaml\narchitecture:\n  rtl_language: verilog\n  top_module: dut\n```\n",
        encoding="utf-8",
    )
    rtl = tmp_path / "output" / "rtl" / "dut.v"
    rtl.parent.mkdir(parents=True)
    rtl.write_text(
        "module dut;\n  wire [17:0] value = 18'd262144;\nendmodule\n",
        encoding="ascii",
    )
    monkeypatch.setattr("design_with_ppa.checkers.rtl_validation.shutil.which", lambda name: name)
    monkeypatch.setattr(
        "design_with_ppa.checkers.runtime.subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args=args[0],
            returncode=0,
            stdout="",
            stderr=(
                f"{rtl}:2: Warning: Literal has a width of 18 bit, but value requires 19 bit."
            ),
        ),
    )

    checker = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=_config(),
    ).set_workspace(str(tmp_path))
    passed, result = checker.do_check()

    assert passed is False
    assert result["error_code"] == "rtl_synthesis_width_warning"
    assert result["location"] == "output/rtl/dut.v:2"
    assert result["observed"]["width_warnings"][0]["literal_width"] == 18
    assert result["observed"]["width_warnings"][0]["required_width"] == 19
    assert "signedness" in result["next_action"]




def test_rtl_backend_checker_redacts_builder_name_from_fallback_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unexpected builder errors must preserve diagnostics without naming the tool."""

    architecture = tmp_path / "output" / "dut_architecture.md"
    architecture.parent.mkdir(parents=True)
    architecture.write_text(
        "\n# Architecture\n\n```yaml\narchitecture:\n  rtl_language: verilog\n  top_module: dut\n```\n",
        encoding="utf-8",
    )
    rtl = tmp_path / "output" / "rtl" / "dut.v"
    rtl.parent.mkdir(parents=True)
    rtl.write_text(
        "module dut(input a, output y); assign y = a; endmodule\n",
        encoding="ascii",
    )
    monkeypatch.setattr("design_with_ppa.checkers.rtl_validation.shutil.which", lambda name: name)
    calls = 0

    def fail_builder(command, **kwargs):
        """Pass synthesis, then raise an error containing the private executable name."""

        nonlocal calls
        calls += 1
        if calls == 1:
            return subprocess.CompletedProcess(command, 0, "", "")
        raise OSError("picker executable disappeared")

    monkeypatch.setattr("design_with_ppa.checkers.runtime.subprocess.run", fail_builder)
    checker = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=_config(),
    ).set_workspace(str(tmp_path))

    passed, result = checker.do_check()

    assert passed is False
    assert result["error_code"] == "rtl_validation_prepare_invalid"
    assert "picker" not in result["error"].lower()
    assert "RTL validation" in result["error"]




def test_rtl_backend_rejects_incomplete_export_without_leaking_private_layout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A zero exit status cannot turn an incomplete generated tree into success."""

    architecture = tmp_path / "output" / "dut_architecture.md"
    architecture.parent.mkdir(parents=True)
    architecture.write_text(
        "\n# Architecture\n\n```yaml\narchitecture:\n  top_module: dut\n```\n",
        encoding="utf-8",
    )
    rtl = tmp_path / "output" / "rtl" / "dut.v"
    rtl.parent.mkdir(parents=True)
    rtl.write_text(
        "module dut(input a, output y); assign y = a; endmodule\n",
        encoding="ascii",
    )
    monkeypatch.setattr("design_with_ppa.checkers.rtl_validation.shutil.which", lambda name: name)
    private_paths: list[Path] = []

    def incomplete_export(command, **kwargs):
        """Return success while creating only the builder's nested source tree."""

        del kwargs
        if command[0] == "yosys":
            return subprocess.CompletedProcess(command, 0, "", "")
        if command == ["picker", "--version"]:
            return subprocess.CompletedProcess(command, 0, "builder 1.0", "")
        assert command[:2] == ["picker", "export"]
        target = Path(command[-1])
        private_paths.append(target)
        nested = target / "python"
        nested.mkdir(parents=True)
        (nested / "dut.py").write_text(
            "class DUTdut:\n    pass\n", encoding="ascii"
        )
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(
        "design_with_ppa.checkers.runtime.subprocess.run", incomplete_export
    )
    checker = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=_config(),
    ).set_workspace(str(tmp_path))

    passed, result = checker.do_check()

    assert passed is False
    assert result["error_code"] == "rtl_validation_prepare_invalid"
    serialized = json.dumps(result)
    assert "python/dut.py" not in serialized
    assert "Python-DUT" not in serialized
    assert "picker" not in serialized.lower()
    assert all(str(path) not in serialized for path in private_paths)




@pytest.mark.parametrize("target_inside_workspace", [False, True])
def test_rtl_backend_rejects_runtime_symlink_ancestors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target_inside_workspace: bool,
) -> None:
    """Generated Python must never traverse a symlink, regardless of its target."""

    architecture = tmp_path / "output" / "dut_architecture.md"
    architecture.parent.mkdir(parents=True)
    architecture.write_text(
        "\n# Architecture\n\n```yaml\narchitecture:\n"
        "  rtl_language: verilog\n  top_module: dut\n```\n",
        encoding="utf-8",
    )
    rtl = tmp_path / "output" / "rtl" / "dut.v"
    rtl.parent.mkdir(parents=True)
    rtl.write_text(
        "module dut(input a, output y); assign y = a; endmodule\n",
        encoding="ascii",
    )
    real_target = (
        tmp_path / "inside-cache"
        if target_inside_workspace
        else tmp_path.parent / f"{tmp_path.name}-outside-cache"
    )
    real_target.mkdir()
    linked_root = tmp_path / "linked-runtime"
    linked_root.symlink_to(real_target, target_is_directory=True)
    monkeypatch.setattr(
        "design_with_ppa.checkers.runtime._workspace_python_dut_root",
        lambda workspace: linked_root / "python-dut",
    )
    checker = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=_config(),
    ).set_workspace(str(tmp_path))

    passed, result = checker.do_check()

    assert passed is False
    assert result["error_code"] == "rtl_validation_prepare_invalid"
    assert "symbolic links" in result["error"]




def test_chisel_backend_contract_template_and_advisory_guide() -> None:
    """Chisel must expose only its pinned authored-language source contract."""

    cfg = _chisel_config()
    resolved, backend = resolve_rtl_config(cfg)
    context = build_rtl_template_context(
        cfg, {"DUT": "dut", "OUT": "output", "WORKSPACE": "/workspace"}
    )
    guide = (
        PLUGIN_SOURCE
        / "design_with_ppa"
        / "guide_doc"
        / "coding_standard_chisel.md"
    ).read_text(encoding="utf-8")

    assert isinstance(backend, ChiselLanguageBackend)
    assert resolved.language_options == {
        "chisel_version": "7.15.0",
        "scala_version": "2.13.18",
        "mill_version": "0.4.2",
    }
    assert available_rtl_languages() == ("chisel", "verilog")
    assert context["RTL_SOURCE_FILE"] == "dut.scala"
    assert context["RTL_SOURCE_GLOB"] == "output/rtl/*.scala"
    assert context["RTL_SOURCE_TEMPLATE"] == "chisel-7"
    assert context["RTL_CODING_GUIDE"] == (
        "guide_doc/coding_standard_chisel.md"
    )
    assert context["RTL_SOURCE_VALIDATION_CHECKER"] == (
        "RTLSourceEvidenceChecker"
    )
    assert context["RTL_SOURCE_VALIDATION_REPORT"] == (
        "output/dut_chisel_source_validation.md"
    )
    assert context["RTL_SOURCE_VALIDATION_GUIDE"] == (
        "guide_doc/source_validation_chisel.md"
    )
    assert context["RTL_SOURCE_VALIDATION_GUIDE_FILE"] == (
        "source_validation_chisel.md"
    )
    assert "class dut extends RawModule" in context["RTL_SOURCE_TEMPLATE_BODY"]
    assert "module dut" not in context["RTL_SOURCE_TEMPLATE_BODY"]
    for required in (
        "Module: dut",
        "Purpose:",
        "Interface:",
        "Parameters:",
        "Timing/reset:",
        "Numeric behavior:",
        "Core datapath:",
        "input_i",
        "output_o",
    ):
        assert required in context["RTL_SOURCE_TEMPLATE_BODY"]
    for required in (
        "Chisel `7.15.0`",
        "Scala `2.13.18`",
        "MuxLookup(key, default)(Seq(...))",
        "RawModule",
        "RegInit",
        "Ready/Valid",
        "BlackBox",
        "RTL-GUIDE-DEVIATION",
        "完整规范 Chisel 示例",
        "## 注释结构（建议）",
        "Module: Example",
        "Interface: describe every IO",
        "Core datapath: explain",
    ):
        assert required in guide
    assert "建议规范" in guide
    assert "Picker" not in guide
    assert "生成后的 Verilog" not in guide
    assert "Module: StreamAdd" in guide
    assert "Core handshake datapath" in guide




@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("chisel_version", "7.14.0"),
        ("scala_version", "2.13.16"),
        ("mill_version", "0.4.1"),
    ],
)
def test_chisel_backend_rejects_unpinned_versions(field: str, value: str) -> None:
    """Every Chisel dependency version must match the tested tuple exactly."""

    cfg = _chisel_config()
    cfg.un_freeze()
    options = cfg.get_value("design_with_ppa.rtl.language_options").as_dict()
    options[field] = value
    cfg.set_value("design_with_ppa.rtl.language_options", options)

    with pytest.raises(RTLLanguageError, match=field):
        resolve_rtl_config(cfg)




def test_chisel_dependency_is_checked_only_during_chisel_prepare(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Default Verilog remains usable when the Chisel-only toolchain is absent."""

    verilog, verilog_backend = resolve_rtl_config(_config())
    assert verilog.language == "verilog"
    assert verilog_backend.prepare(
        RTLPreparationRequest(
            workspace=tmp_path,
            language="verilog",
            top_module="dut",
            source_files=(),
            library_files=(),
            build_dir=tmp_path / "unused",
            language_options=verilog.language_options,
            python_dut_options={},
            timeout=10,
        )
    ).metadata["translation"] == "identity"

    monkeypatch.setattr(
        "design_with_ppa.rtl.shutil.which", lambda command: None
    )
    chisel_backend = ChiselLanguageBackend()
    build_dir = tmp_path / "private"
    build_dir.mkdir()
    with pytest.raises(RTLLanguageError, match="Mill 0.4.2"):
        chisel_backend.prepare(
            RTLPreparationRequest(
                workspace=tmp_path,
                language="chisel",
                top_module="dut",
                source_files=(),
                library_files=(),
                build_dir=build_dir,
                language_options=chisel_backend.normalize_options({}),
                python_dut_options={},
                timeout=10,
            )
        )




def test_chisel_prepare_builds_privately_and_redacts_source_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The adapter must keep project details private and map errors to authored Scala."""

    workspace = tmp_path / "workspace"
    source = workspace / "output" / "rtl" / "dut.scala"
    source.parent.mkdir(parents=True)
    source.write_text(
        "import chisel3._\nclass dut extends RawModule { val y = IO(Output(Bool())); y := false.B }\n",
        encoding="utf-8",
    )
    build_dir = tmp_path / "private"
    build_dir.mkdir()
    java_home = tmp_path / "jdk"
    (java_home / "bin").mkdir(parents=True)
    backend = ChiselLanguageBackend()
    monkeypatch.setattr(
        "design_with_ppa.rtl.shutil.which", lambda name: f"/tools/{name}"
    )
    monkeypatch.setattr(
        backend, "_resolve_java_home", lambda timeout: (java_home, 17)
    )
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        """Return the pinned version, then emulate one deterministic elaboration."""

        calls.append(command)
        if command[-1] == "version":
            return subprocess.CompletedProcess(command, 0, "0.4.2\n", "")
        assert (build_dir / "build.sc").is_file()
        build_text = (build_dir / "build.sc").read_text(encoding="utf-8")
        assert "org.chipsalliance::chisel:7.15.0" in build_text
        assert "org.chipsalliance:::chisel-plugin:7.15.0" in build_text
        assert (
            build_dir / "design" / "src" / "authored" / "00000-dut.scala"
        ).is_file()
        generated = Path(command[-1])
        generated.write_text(
            "module dut(output y); assign y = 1'b0; endmodule\n",
            encoding="ascii",
        )
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("design_with_ppa.rtl.subprocess.run", fake_run)
    request = RTLPreparationRequest(
        workspace=workspace,
        language="chisel",
        top_module="dut",
        source_files=(source.resolve(),),
        library_files=(),
        build_dir=build_dir,
        language_options=backend.normalize_options({}),
        python_dut_options={},
        timeout=30,
    )
    prepared = backend.prepare(request)

    assert prepared.analysis_verilog_files == (build_dir / "dut.v",)
    assert prepared.python_dut_files == prepared.analysis_verilog_files
    assert prepared.metadata["chisel_version"] == "7.15.0"
    assert calls[0][-2:] == ["-i", "version"]
    assert calls[1][2:5] == [
        "-i",
        "design.runMain",
        "ucagent.internal.UCAgentElaborate",
    ]
    assert not list(workspace.rglob("build.sc"))
    assert not list(workspace.rglob("*.v"))

    failing_dir = tmp_path / "private-failure"
    failing_dir.mkdir()
    private_source = (
        failing_dir / "design" / "src" / "authored" / "00000-dut.scala"
    )

    def fail_run(command, **kwargs):
        """Return a compiler error containing a private copied-source path."""

        if command[-1] == "version":
            return subprocess.CompletedProcess(command, 0, "0.4.2\n", "")
        return subprocess.CompletedProcess(
            command,
            1,
            "",
            f"{private_source}:7: error: not found: value broken\n",
        )

    monkeypatch.setattr("design_with_ppa.rtl.subprocess.run", fail_run)
    failed_request = RTLPreparationRequest(
        workspace=workspace,
        language="chisel",
        top_module="dut",
        source_files=(source.resolve(),),
        library_files=(),
        build_dir=failing_dir,
        language_options=backend.normalize_options({}),
        python_dut_options={},
        timeout=30,
    )
    with pytest.raises(RTLLanguageError) as caught:
        backend.prepare(failed_request)
    message = str(caught.value)
    assert "output/rtl/dut.scala:7: error" in message
    assert str(failing_dir) not in message
    assert "build.sc" not in message
    assert "generated.v" not in message
    assert "design.runMain" not in message




@pytest.mark.skipif(
    shutil.which("mill") is None or shutil.which("yosys") is None,
    reason="Mill and Yosys are required for real Chisel elaboration",
)
def test_real_chisel_7_elaboration_with_mill_0_4(tmp_path: Path) -> None:
    """The pinned real toolchain must elaborate the canonical guide example."""

    workspace = tmp_path / "workspace"
    source = workspace / "output" / "rtl" / "StreamAdd.scala"
    source.parent.mkdir(parents=True)
    guide = (
        PLUGIN_SOURCE
        / "design_with_ppa"
        / "guide_doc"
        / "coding_standard_chisel.md"
    ).read_text(encoding="utf-8")
    canonical = re.search(
        r"## 完整规范 Chisel 示例\n\n```scala\n(.*?)\n```", guide, re.DOTALL
    )
    assert canonical is not None
    source.write_text(
        "import shared.LibraryContract\n" + canonical.group(1) + "\n",
        encoding="utf-8",
    )
    library = tmp_path / "shared-library" / "LibraryContract.scala"
    library.parent.mkdir()
    library.write_text(
        "package shared\nobject LibraryContract { val revision = 1 }\n",
        encoding="utf-8",
    )
    build_dir = tmp_path / "private"
    build_dir.mkdir()
    backend = ChiselLanguageBackend()
    prepared = backend.prepare(
        RTLPreparationRequest(
            workspace=workspace,
            language="chisel",
            top_module="StreamAdd",
            source_files=(source.resolve(),),
            library_files=(library.resolve(),),
            build_dir=build_dir,
            language_options=backend.normalize_options({}),
            python_dut_options={},
            timeout=300,
        )
    )
    generated = prepared.analysis_verilog_files[0]
    completed = subprocess.run(
        [
            shutil.which("yosys"),
            "-q",
            "-p",
            f'read_verilog -sv "{generated}"; hierarchy -check -top StreamAdd; proc; check',
        ],
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert "module StreamAdd(" in generated.read_text(encoding="utf-8")
    metadata = dict(prepared.metadata)
    java_major_version = metadata.pop("java_major_version")
    assert metadata == {
        "translation": "chisel-elaboration",
        "chisel_version": "7.15.0",
        "scala_version": "2.13.18",
        "mill_version": "0.4.2",
        "library_source_count": 1,
    }
    assert java_major_version >= 17




@pytest.mark.skipif(
    shutil.which("mill") is None or shutil.which("yosys") is None,
    reason="Mill and Yosys are required for real Chisel elaboration",
)
def test_real_chisel_lut_elaboration_stays_yosys_readable(tmp_path: Path) -> None:
    """Lookup-table Chisel must elaborate to Verilog Yosys can still read.

    firtool otherwise emits SystemVerilog ``automatic`` local arrays for
    ``MuxLookup``/``VecInit`` tables; plain-Verilog or array-initializer
    parsing in Yosys rejects them, which used to fail the synthesis smoke
    for every table-driven RTL design.
    """

    workspace = tmp_path / "workspace"
    source = workspace / "output" / "rtl" / "LutEncode.scala"
    source.parent.mkdir(parents=True)
    source.write_text(
        "import chisel3._\n"
        "import chisel3.util.MuxLookup\n"
        "\n"
        "/** Encodes one 4-bit selector through a 16-entry signed table. */\n"
        "class LutEncode extends RawModule {\n"
        "  val sel_i = IO(Input(UInt(4.W)))\n"
        "  val y_o = IO(Output(SInt(27.W)))\n"
        "\n"
        "  private val table: Seq[(UInt, SInt)] =\n"
        "    (0 until 16).map(index => index.U(4.W) -> (index * 4096).S(27.W))\n"
        "  y_o := MuxLookup(sel_i, 0.S(27.W))(table)\n"
        "}\n",
        encoding="utf-8",
    )
    build_dir = tmp_path / "private"
    build_dir.mkdir()
    backend = ChiselLanguageBackend()
    prepared = backend.prepare(
        RTLPreparationRequest(
            workspace=workspace.resolve(),
            language="chisel",
            top_module="LutEncode",
            source_files=(source.resolve(),),
            library_files=(),
            build_dir=build_dir,
            language_options=backend.normalize_options({}),
            python_dut_options={},
            timeout=300,
        )
    )

    generated = prepared.analysis_verilog_files[0]
    verilog = generated.read_text(encoding="utf-8")
    assert backend.analysis_systemverilog is True
    assert "module LutEncode(" in verilog
    assert "automatic" not in verilog
    completed = subprocess.run(
        [
            shutil.which("yosys"),
            "-q",
            "-p",
            f'read_verilog -sv "{generated}"; '
            "hierarchy -check -top LutEncode; proc; check",
        ],
        text=True,
        capture_output=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr




@pytest.mark.skipif(
    any(shutil.which(command) is None for command in ("mill", "yosys", "picker")),
    reason="Mill, Yosys, and the RTL backend builder are required",
)
def test_real_chisel_rtl_backend_build_is_automatic_and_private(
    tmp_path: Path,
) -> None:
    """Check must turn current Chisel into a private runnable DUT without LLM work."""

    architecture = tmp_path / "output" / "dut_architecture.md"
    architecture.parent.mkdir(parents=True)
    architecture.write_text(
        "\n# Architecture\n\n```yaml\narchitecture:\n"
        "  rtl_language: chisel\n  top_module: dut\n```\n",
        encoding="utf-8",
    )
    source = tmp_path / "output" / "rtl" / "dut.scala"
    source.parent.mkdir(parents=True)
    source.write_text(
        """/** Private backend integration smoke DUT. */
import chisel3._

class dut extends RawModule {
  val a = IO(Input(Bool()))
  val b = IO(Input(Bool()))
  val y = IO(Output(Bool()))
  y := a ^ b
}
""",
        encoding="utf-8",
    )
    (tmp_path / "output" / "tests").mkdir(parents=True)
    manifest_relative = ".ucagent/design_with_ppa/rtl_backend_manifest.json"
    checker = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=manifest_relative,
        timeout=300,
        cfg=_chisel_config(),
    ).set_workspace(str(tmp_path))

    passed, result = checker.do_check()

    assert passed is True, result
    assert result == {
        "message": "RTL validation is ready for the current source hashes.",
        "top_module": "dut",
        "rtl_language": "chisel",
        "source_files": ["output/rtl/dut.scala"],
        "library_source_count": 0,
    }
    assert not list((tmp_path / "output").rglob("*.v"))
    assert not list((tmp_path / "output").rglob("build.sc"))
    manifest_text = (tmp_path / manifest_relative).read_text(encoding="utf-8")
    manifest = json.loads(manifest_text)
    assert manifest["rtl_sources"] == [
        {"path": "output/rtl/dut.scala", "sha256": sha256_file(source)}
    ]
    assert manifest["prepared_content"]["analysis"]["file_count"] == 1
    assert manifest["generated_content"]["file_count"] > 0
    assert "picker" not in manifest_text.lower()
    assert "generated.v" not in manifest_text
    assert (_workspace_python_dut_root(tmp_path) / "dut" / "__init__.py").is_file()

    passed, result = checker.do_check()
    assert passed is True, result
    assert "already matches" in result["message"]




def test_chisel_source_validation_uses_only_authored_and_regression_evidence(
    tmp_path: Path,
) -> None:
    """Chisel evidence must never expose private implementation line coverage."""

    cfg = _chisel_config()
    source = tmp_path / "output" / "rtl" / "dut.scala"
    source.parent.mkdir(parents=True)
    source.write_text(
        "import chisel3._\nclass dut extends RawModule { val y = IO(Output(Bool())); y := false.B }\n",
        encoding="utf-8",
    )
    test_file = tmp_path / "output" / "tests" / "test_dut_functional.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text("def test_contract():\n    assert True\n", encoding="utf-8")
    rtl_config, backend = resolve_rtl_config(cfg)
    rtl_rows = _hash_rows(tmp_path, [source.resolve()])
    generated_content = _write_workspace_python_dut(
        tmp_path, "class DUT:\n    pass\n"
    )
    manifest_path = (
        tmp_path / ".ucagent" / "design_with_ppa" / "rtl_backend_manifest.json"
    )
    _write_json(
        manifest_path,
        {
            "schema_version": "1.4",
            "rtl_language": "chisel",
            "top_module": "dut",
            "rtl_config": rtl_config.identity(),
            "rtl_sources": rtl_rows,
            "rtl_libraries": [],
            "synthesis_smoke": "pass",
            "python_dut_import": {"module": "dut", "class": "DUTdut"},
            "python_dut_builder": {
                "coverage": True,
                "waveform_format": "fst",
            },
            "generated_content": generated_content,
            "design_inputs": None,
            "contracts": None,
        },
    )
    regression_path = tmp_path / "output" / "reports" / "dut_rtl_regression.json"
    architecture_path = tmp_path / "output/dut_architecture.md"
    architecture_path.write_text("\n# Architecture\n\n```yaml\narchitecture:\n  rtl_language: chisel\n  top_module: dut\n```\n")
    _write_json(
        regression_path,
        {
            "schema_version": "1.0",
            "backend": "rtl",
            "status": "pass",
            "target_test_count": 1,
            "test_nodes": ["output/tests/test_dut_functional.py::test_contract"],
            "python_reference_regression": "pass",
            "rtl_manifest_sha256": sha256_file(manifest_path),
            "design_inputs": None,
            "contracts": None,
            "rtl_libraries": [],
            "sources": _hash_rows(
                tmp_path,
                sorted([source.resolve(), test_file.resolve()], key=lambda path: path.as_posix()),
            ),
        },
    )
    checker = RTLSourceEvidenceChecker(
        test_dir="output/tests",
        coverage_analysis="output/dut_chisel_source_validation.md",
        coverage_ignore="output/tests/dut.ignore",
        rtl_manifest_file=(
            ".ucagent/design_with_ppa/rtl_backend_manifest.json"
        ),
        rtl_regression_file="output/reports/dut_rtl_regression.json",
        rtl_architecture_file="output/dut_architecture.md",
        cfg=cfg,
    ).set_workspace(str(tmp_path))

    passed, result = checker.do_check()

    assert passed is True, result
    assert result["source_files"] == ["output/rtl/dut.scala"]
    report = (tmp_path / result["report"]).read_text(encoding="utf-8")
    assert "Authored language: `Chisel`" in report
    assert "Verilog" not in report
    assert "Picker" not in report
    assert (tmp_path / "output" / "tests" / "dut.ignore").read_text() == ""

    passed, result = checker.do_check()
    assert passed, result
    architecture_path.write_text(architecture_path.read_text().replace("top_module: dut", "top_module: changed"))
    passed, result = checker.do_check()
    assert passed is False and result["error_code"] == "rtl_source_evidence_invalid"
    assert "architecture" in result["observed"]["reason"]

    source.write_text(source.read_text() + "\n// current source changed\n", encoding="utf-8")
    passed, result = checker.do_check()
    assert passed is False
    assert result["error_code"] == "rtl_source_evidence_invalid"
    assert "build receipt" in result["error"]




def test_chisel_source_evidence_applies_regression_test_exclusions(
    tmp_path: Path,
) -> None:
    """Excluded test families must not break the receipt hash binding.

    The shared RTL regression receipt excludes performance and PPA test
    files, so the evidence gate must hash the same set; otherwise the
    binding can never match once the template renders those tests.
    """

    cfg = _chisel_config()
    source = tmp_path / "output" / "rtl" / "dut.scala"
    source.parent.mkdir(parents=True)
    source.write_text(
        "import chisel3._\nclass dut extends RawModule { val y = IO(Output(Bool())); y := false.B }\n",
        encoding="utf-8",
    )
    test_file = tmp_path / "output" / "tests" / "test_dut_functional.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text("def test_contract():\n    assert True\n", encoding="utf-8")
    performance_file = tmp_path / "output" / "tests" / "test_dut_performance.py"
    performance_file.write_text(
        "def test_latency():\n    assert True\n", encoding="utf-8"
    )
    rtl_config, backend = resolve_rtl_config(cfg)
    rtl_rows = _hash_rows(tmp_path, [source.resolve()])
    generated_content = _write_workspace_python_dut(
        tmp_path, "class DUT:\n    pass\n"
    )
    _write_json(
        tmp_path / ".ucagent" / "design_with_ppa" / "rtl_backend_manifest.json",
        {
            "schema_version": "1.4",
            "rtl_language": "chisel",
            "top_module": "dut",
            "rtl_config": rtl_config.identity(),
            "rtl_sources": rtl_rows,
            "rtl_libraries": [],
            "synthesis_smoke": "pass",
            "python_dut_import": {"module": "dut", "class": "DUTdut"},
            "python_dut_builder": {"coverage": True, "waveform_format": "fst"},
            "generated_content": generated_content,
            "design_inputs": None,
            "contracts": None,
        },
    )
    _write_json(
        tmp_path / "output" / "reports" / "dut_rtl_regression.json",
        {
            "schema_version": "1.0",
            "backend": "rtl",
            "status": "pass",
            "target_test_count": 1,
            "test_nodes": ["output/tests/test_dut_functional.py::test_contract"],
            "python_reference_regression": "pass",
            "rtl_manifest_sha256": sha256_file(
                tmp_path / ".ucagent/design_with_ppa/rtl_backend_manifest.json"),
            "design_inputs": None,
            "contracts": None,
            "rtl_libraries": [],
            "sources": _hash_rows(
                tmp_path,
                sorted(
                    [source.resolve(), test_file.resolve()],
                    key=lambda path: path.as_posix(),
                ),
            ),
        },
    )

    unfiltered = RTLSourceEvidenceChecker(
        test_dir="output/tests",
        coverage_analysis="output/dut_chisel_source_validation.md",
        coverage_ignore="output/tests/dut.ignore",
        rtl_manifest_file=".ucagent/design_with_ppa/rtl_backend_manifest.json",
        rtl_regression_file="output/reports/dut_rtl_regression.json",
        cfg=cfg,
    ).set_workspace(str(tmp_path))
    passed, result = unfiltered.do_check()
    assert passed is False
    assert result["error_code"] == "rtl_source_evidence_invalid"
    assert "changed after the all-pass regression" in result["observed"]["reason"]

    filtered = RTLSourceEvidenceChecker(
        test_dir="output/tests",
        coverage_analysis="output/dut_chisel_source_validation.md",
        coverage_ignore="output/tests/dut.ignore",
        rtl_manifest_file=".ucagent/design_with_ppa/rtl_backend_manifest.json",
        rtl_regression_file="output/reports/dut_rtl_regression.json",
        exclude_test_globs=("output/tests/test_dut_performance*.py",),
        rtl_architecture_file=None,
        cfg=cfg,
    ).set_workspace(str(tmp_path))
    passed, result = filtered.do_check()
    assert passed is True, result
    assert result["source_files"] == ["output/rtl/dut.scala"]




def test_rtl_library_paths_append_environment_and_bind_verilog_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Config and environment directories must form one ordered hashed source set."""

    local_library = tmp_path / "libraries" / "local"
    shared_a = tmp_path / "shared-a"
    shared_b = tmp_path / "shared-b"
    for directory in (local_library, shared_a, shared_b):
        directory.mkdir(parents=True)
    (local_library / "Helper.v").write_text(
        "module Helper(input a, output y); assign y = ~a; endmodule\n",
        encoding="ascii",
    )
    (local_library / "ignored.scala").write_text("object ignored\n", encoding="ascii")
    (shared_a / "SharedA.v").write_text("module SharedA; endmodule\n", encoding="ascii")
    (shared_b / "nested").mkdir()
    (shared_b / "nested" / "SharedB.v").write_text(
        "module SharedB; endmodule\n", encoding="ascii"
    )
    explicit = tmp_path / "config.yaml"
    _write_yaml(
        explicit,
        {"design_with_ppa": {"rtl": {"library_paths": ["libraries/local"]}}},
    )
    monkeypatch.setenv(
        "DESIGN_WITH_PPA_RTL_LIBRARY_PATHS",
        os.pathsep.join((str(shared_a), str(shared_b), str(shared_a))),
    )
    workflow = (
        PLUGIN_SOURCE / "design_with_ppa" / "workflows" / "unit_design_tdd.yaml"
    )
    cfg = get_config(
        str(explicit), [], str(tmp_path), workflow_config_file=str(workflow)
    )
    cfg.un_freeze()
    cfg._temp_cfg = {"DUT": "dut", "OUT": "output", "WORKSPACE": str(tmp_path)}
    cfg.update_template(cfg._temp_cfg)
    resolved, backend = resolve_rtl_config(cfg)
    assert resolved.python_dut_options == {
        "verilator_args": ["--output-split", "2000"],
        "ccache_enabled": True,
    }
    library_files, library_rows = discover_rtl_libraries(
        tmp_path, resolved, backend
    )

    assert resolved.library_paths == (
        "libraries/local",
        str(shared_a),
        str(shared_b),
    )
    assert [path.name for path in library_files] == [
        "Helper.v",
        "SharedA.v",
        "SharedB.v",
    ]
    assert [row["library_index"] for row in library_rows] == [0, 1, 2]
    assert [row["path"] for row in library_rows] == [
        "Helper.v",
        "SharedA.v",
        "nested/SharedB.v",
    ]
    assert all(re.fullmatch(r"[0-9a-f]{64}", row["sha256"]) for row in library_rows)
    context = build_rtl_template_context(
        cfg, {"DUT": "dut", "OUT": "output", "WORKSPACE": str(tmp_path)}
    )
    assert json.loads(context["RTL_LIBRARY_PATHS"]) == list(resolved.library_paths)

    top = tmp_path / "output" / "rtl" / "dut.v"
    top.parent.mkdir(parents=True)
    top.write_text(
        "module dut(input a, output y); Helper helper(.a(a), .y(y)); endmodule\n",
        encoding="ascii",
    )
    authored = discover_rtl_sources(tmp_path, resolved, backend)
    prepared = backend.prepare(
        RTLPreparationRequest(
            workspace=tmp_path,
            language="verilog",
            top_module="dut",
            source_files=authored,
            library_files=library_files,
            build_dir=tmp_path / "unused",
            language_options=resolved.language_options,
            python_dut_options={},
            timeout=30,
        )
    )
    assert prepared.library_files == library_files
    assert set(prepared.analysis_verilog_files) == {*library_files, *authored}
    helper_hash = library_rows[0]["sha256"]
    (local_library / "Helper.v").write_text(
        "module Helper(input a, output y); assign y = a; endmodule\n",
        encoding="ascii",
    )
    _, changed_rows = discover_rtl_libraries(tmp_path, resolved, backend)
    assert changed_rows[0]["sha256"] != helper_hash




def test_rtl_library_discovery_rejects_missing_empty_and_overlapping_directories(
    tmp_path: Path,
) -> None:
    """Invalid library roots must fail before a downstream tool sees partial input."""

    cfg = _config()
    cfg.un_freeze()
    cfg.set_value("design_with_ppa.rtl.library_paths", ["missing-library"])
    resolved, backend = resolve_rtl_config(cfg)
    with pytest.raises(RTLLanguageError, match="not a readable directory"):
        discover_rtl_libraries(tmp_path, resolved, backend)

    empty = tmp_path / "empty-library"
    empty.mkdir()
    cfg.set_value("design_with_ppa.rtl.library_paths", [str(empty)])
    resolved, backend = resolve_rtl_config(cfg)
    with pytest.raises(RTLLanguageError, match="contains no Verilog sources"):
        discover_rtl_libraries(tmp_path, resolved, backend)

    shared = tmp_path / "shared-library"
    nested = shared / "nested"
    nested.mkdir(parents=True)
    (nested / "Shared.v").write_text("module Shared; endmodule\n", encoding="ascii")
    cfg.set_value(
        "design_with_ppa.rtl.library_paths", [str(shared), str(nested)]
    )
    resolved, backend = resolve_rtl_config(cfg)
    with pytest.raises(RTLLanguageError, match="overlap"):
        discover_rtl_libraries(tmp_path, resolved, backend)




@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("language", "unknown", "not registered"),
        ("source_glob", "../private/*.v", "workspace-relative"),
        ("source_glob", "dut/*.v", "below the resolved OUT"),
        ("source_template", "systemverilog", "requires source_template"),
        ("library_paths", "libraries", "must be a list"),
        ("library_path_append", [], "path-separated string"),
        ("language_options", {"standard": "systemverilog"}, "verilog-2005"),
        ("python_dut.interface", "manual", "must be 'automatic'"),
        ("python_dut.options", {"unsafe": True}, "does not accept"),
        ("python_dut.options", {"verilator_args": "--output-split 2000"}, "must be a list"),
        ("python_dut.options", {"verilator_args": ["--output-split 2000"]}, "without whitespace"),
        ("python_dut.options", {"verilator_args": [""]}, "must be a list"),
        ("python_dut.options", {"ccache_enabled": "true"}, "must be a boolean"),
    ],
)
def test_rtl_language_config_rejects_invalid_current_contract(
    field: str, value: object, message: str
) -> None:
    """Language selection, templates, paths, and conversion options are strict."""

    cfg = _config()
    cfg.un_freeze()
    cfg.set_value(f"design_with_ppa.rtl.{field}", value)
    with pytest.raises(RTLLanguageError, match=re.escape(message)):
        resolve_rtl_config(cfg)




def test_rtl_python_dut_option_defaults_override_and_build_identity() -> None:
    """Picker verilator passthrough and ccache defaults, overrides, identity."""

    resolved, _ = resolve_rtl_config(_config())
    assert resolved.python_dut_options == {
        "verilator_args": ["--output-split", "2000"],
        "ccache_enabled": True,
    }
    assert (
        resolved.identity()["python_dut"]["options"]
        == resolved.python_dut_options
    )

    cfg = _config()
    cfg.un_freeze()
    cfg.set_value(
        "design_with_ppa.rtl.python_dut.options",
        {"verilator_args": ["-O3", "--output-split", "4000"]},
    )
    custom, _ = resolve_rtl_config(cfg)
    assert custom.python_dut_options == {
        "verilator_args": ["-O3", "--output-split", "4000"],
        "ccache_enabled": True,
    }
    assert custom.identity() != resolved.identity()

    cfg = _config()
    cfg.un_freeze()
    cfg.set_value(
        "design_with_ppa.rtl.python_dut.options",
        {"verilator_args": [], "ccache_enabled": False},
    )
    opted_out, _ = resolve_rtl_config(cfg)
    assert opted_out.python_dut_options == {
        "verilator_args": [],
        "ccache_enabled": False,
    }
    assert opted_out.identity() != resolved.identity()




@pytest.mark.parametrize("target_inside_workspace", [False, True])
def test_rtl_source_discovery_rejects_symlink_directory(
    tmp_path: Path, target_inside_workspace: bool
) -> None:
    """Authored source discovery must reject every symbolic-link directory."""

    output = tmp_path / "output"
    output.mkdir()
    real_source_dir = (
        output / "real-rtl"
        if target_inside_workspace
        else tmp_path.parent / f"{tmp_path.name}-rtl"
    )
    real_source_dir.mkdir()
    (real_source_dir / "dut.v").write_text(
        "module dut(input a, output y); assign y = a; endmodule\n",
        encoding="ascii",
    )
    (output / "rtl").symlink_to(real_source_dir, target_is_directory=True)
    config, backend = resolve_rtl_config(_config())

    with pytest.raises(RTLLanguageError, match="symbolic link"):
        discover_rtl_sources(tmp_path, config, backend)




def test_language_backend_keeps_generated_verilog_ephemeral(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A future source language may translate privately without leaking paths."""

    class FakeChiselBackend(RTLLanguageBackend):
        """Translate one Scala fixture into a private analysis-only Verilog file."""

        name = "test-chisel"
        display_name = "Test Chisel"
        source_extensions = (".scala",)
        source_template = "test-chisel-module"
        analysis_systemverilog = True

        def default_source_glob(self, output_dir: str) -> str:
            """Return the test language source pattern."""

            return f"{output_dir}/rtl/*.scala"

        def source_template_bundle(self, module_name: str) -> RTLSourceTemplate:
            """Return a Scala scaffold without any generated Verilog content."""

            return RTLSourceTemplate(
                filename=f"{module_name}.scala",
                content=(
                    "import chisel3._\n\n"
                    f"class {module_name} extends Module {{\n"
                    "  val io = IO(new Bundle {})\n"
                    "}\n"
                ),
                coding_guide="guide_doc/coding_standard_test_chisel.md",
            )

        def source_validation_bundle(
            self, module_name: str
        ) -> RTLSourceValidation:
            """Return the reusable generated-language source evidence gate."""

            return RTLSourceValidation(
                checker="RTLSourceEvidenceChecker",
                description="Test authored-source evidence",
                task="Call Check to validate the current authored sources.",
                guide="guide_doc/rtl_backend.md",
                report_filename=f"{module_name}_source_validation.md",
            )

        def normalize_options(self, options):
            """Accept only a deterministic test compiler version."""

            if options != {"compiler": "test-1"}:
                raise RTLLanguageError("test compiler option is invalid")
            return dict(options)

        def prepare(self, request: RTLPreparationRequest) -> PreparedRTL:
            """Write deterministic Verilog only inside the trusted build directory."""

            generated = request.build_dir / "private-generated.v"
            generated.parent.mkdir(parents=True, exist_ok=True)
            generated.write_text(
                "module dut(input a, output y); assign y = a; endmodule\n",
                encoding="ascii",
            )
            return PreparedRTL(
                language=self.name,
                source_files=request.source_files,
                library_files=request.library_files,
                analysis_verilog_files=(generated,),
                python_dut_files=(generated,),
                metadata={"compiler": request.language_options["compiler"]},
            )

    backend = FakeChiselBackend()
    register_rtl_language(backend)
    try:
        with pytest.raises(RTLLanguageError, match="already registered"):
            register_rtl_language(FakeChiselBackend())
        cfg = _config()
        cfg.un_freeze()
        cfg.set_value("design_with_ppa.rtl.language", backend.name)
        cfg.set_value("design_with_ppa.rtl.source_glob", "output/rtl/*.scala")
        cfg.set_value(
            "design_with_ppa.rtl.source_template", backend.source_template
        )
        cfg.set_value(
            "design_with_ppa.rtl.language_options", {"compiler": "test-1"}
        )
        template_context = build_rtl_template_context(
            cfg,
            {"DUT": "dut", "OUT": "output", "WORKSPACE": str(tmp_path)},
        )
        assert template_context["RTL_SOURCE_FILE"] == "dut.scala"
        assert "import chisel3._" in template_context["RTL_SOURCE_TEMPLATE_BODY"]
        assert "module dut(" not in template_context["RTL_SOURCE_TEMPLATE_BODY"]
        assert template_context["RTL_CODING_GUIDE"].endswith(
            "coding_standard_test_chisel.md"
        )
        source = tmp_path / "output" / "rtl" / "dut.scala"
        source.parent.mkdir(parents=True)
        source.write_text("object dut extends Module\n", encoding="ascii")
        architecture = tmp_path / "output" / "dut_architecture.md"
        architecture.write_text(
            "\n# Architecture\n\n```yaml\narchitecture:\n"
            "  rtl_language: test-chisel\n  top_module: dut\n```\n",
            encoding="utf-8",
        )
        private_paths: list[Path] = []
        reject_private_analysis = False
        monkeypatch.setattr("design_with_ppa.checkers.rtl_validation.shutil.which", lambda name: name)

        def fake_run(command, **kwargs):
            """Accept synthesis/build and record only the transient generated input."""

            if command[0] == sys.executable:
                return subprocess.CompletedProcess(command, 0, "", "")
            if command[0] == "yosys":
                match = re.search(r'read_verilog(?: -sv)? "([^"]+)"', command[-1])
                assert match is not None
                assert "read_verilog -sv " in command[-1]
                private_paths.append(Path(match.group(1)))
                assert private_paths[-1].is_file()
                if reject_private_analysis:
                    return subprocess.CompletedProcess(
                        command,
                        1,
                        "",
                        f"SystemVerilog parse failed in {private_paths[-1]}",
                    )
                return subprocess.CompletedProcess(command, 0, "", "")
            if command == ["picker", "--version"]:
                return subprocess.CompletedProcess(command, 0, "builder 1.0", "")
            assert command[:2] == ["picker", "export"]
            assert "--coverage" in command
            filelist = Path(command[command.index("--fs") + 1])
            assert filelist.is_file()
            private_paths.append(filelist)
            generated = Path(command[-1])
            generated.mkdir(parents=True)
            (generated / "__init__.py").write_text(
                "class DUTdut:\n    pass\n", encoding="ascii"
            )
            (generated / "_UT_dut.so").write_bytes(b"fixture-native-extension")
            return subprocess.CompletedProcess(command, 0, "", "")

        monkeypatch.setattr("design_with_ppa.checkers.runtime.subprocess.run", fake_run)
        checker = RTLBackendBuildChecker(
            architecture_file="output/dut_architecture.md",
            manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
            timeout=10,
            cfg=cfg,
        ).set_workspace(str(tmp_path))

        passed, result = checker.do_check()

        assert passed is True, result
        assert result["source_files"] == ["output/rtl/dut.scala"]
        manifest_path = (
            tmp_path / ".ucagent" / "design_with_ppa" / "rtl_backend.json"
        )
        manifest_text = manifest_path.read_text(encoding="utf-8")
        manifest = json.loads(manifest_text)
        assert manifest["rtl_sources"][0]["path"] == "output/rtl/dut.scala"
        assert set(manifest["prepared_content"]) == {"analysis", "python_dut"}
        assert "private-generated.v" not in manifest_text
        assert "read_verilog" not in manifest_text
        assert "picker" not in manifest_text.lower()
        assert private_paths
        assert all(not path.exists() for path in private_paths)

        ppa_private_paths: list[Path] = []

        def fail_private_ppa(self, arguments, **kwargs):
            """Capture trusted analysis files and fail before report publication."""

            del self, arguments
            ppa_private_paths.extend(kwargs["trusted_rtl_files"])
            assert kwargs["rtl_provenance"] == manifest["rtl_sources"]
            assert all(path.is_file() for path in ppa_private_paths)
            assert all(not path.is_relative_to(tmp_path) for path in ppa_private_paths)
            raise RuntimeError("controlled PPA failure")

        monkeypatch.setattr(
            "design_with_ppa.checkers.ppa_iteration.AnalyzePPA.analyze", fail_private_ppa
        )
        with pytest.raises(RuntimeError, match="controlled PPA failure"):
            _run_workflow_ppa(
                workspace=tmp_path,
                cfg=cfg,
                architecture={"top_module": "dut"},
                rtl_config=resolve_rtl_config(cfg)[0],
                rtl_language_backend=backend,
                rtl_files=[source.resolve()],
                rtl_rows=manifest["rtl_sources"],
                rtl_library_files=(),
                rtl_library_rows=[],
                prepared_content=manifest["prepared_content"],
                performance_manifest={
                    "tests": [{"waveform": {"path": "output/waves/tc.vcd"}}]
                },
                report_file="output/reports/ppa/current.json",
                baseline_report_id=None,
                timeout=10,
            )
        assert ppa_private_paths
        assert all(not path.exists() for path in ppa_private_paths)
        assert backend.name in available_rtl_languages()

        reject_private_analysis = True
        source.write_text("object dutChanged extends Module\n", encoding="ascii")
        passed, result = checker.do_check()
        assert passed is False
        assert result["error_code"] == "rtl_synthesis_failed"
        assert result["artifact"] == "output/rtl/*.scala"
        observed = result["observed"]
        assert observed["returncode"] == 1
        assert "SystemVerilog parse failed" in observed["tool_output"]
        assert "<rtl-validation-input>" in observed["tool_output"]
        assert all(str(path) not in json.dumps(result) for path in private_paths)
        assert all(path.name not in json.dumps(result) for path in private_paths)
    finally:
        unregister_rtl_language(backend.name)
    assert backend.name not in available_rtl_languages()




def test_rtl_backend_guide_requires_refresh_after_immediate_writes() -> None:
    """The shared adapter contract must separate port writes from evaluation."""

    guide = (
        PLUGIN_SOURCE / "design_with_ppa" / "guide_doc" / "rtl_backend.md"
    ).read_text(encoding="utf-8")

    assert "GetXPort().AsImmWrite()" in guide
    assert "但不会执行组合逻辑" in guide
    assert "必须先写完所有输入，再统一刷新" in guide
    assert "首次刷新前 `Step(1)`" in guide
    assert "纯组合设计" in guide
    assert "不能代替 `Step(1)`" in guide
    assert "每个时钟调用一次 `InitClock" in guide
    assert "last_event" in guide
    assert "api_validation_error" in guide
    assert "transaction_accepted" in guide
    assert "测试不得直接调用该方法、transaction helper" in guide
    example = guide[guide.index("class AdderAdapter:") :]
    assert example.index('self._dut.GetXPort().AsImmWrite()') < example.index(
        'self._dut.InitClock("clk_i")'
    )
    assert example.index('self._dut.InitClock("clk_i")') < example.index(
        "def configure_test_artifacts"
    )
    drive = example[example.index("    def _drive") : example.index("    def _step")]
    refresh_index = drive.index("self._dut.RefreshComb()")
    assert max(
        drive.index("self._dut.valid_i.value = valid_i"),
        drive.index("self._dut.a_i.value = a_i"),
        drive.index("self._dut.b_i.value = b_i"),
        drive.index("self._dut.rst_ni.value = rst_ni"),
    ) < refresh_index
    transact = example[
        example.index("    def add") : example.index("    def run_until_observation_end")
    ]
    assert transact.index("self.last_transaction_timing = None") < transact.index(
        "self._drive("
    )
    assert transact.index("self._drive(") < transact.index("self._step()")
    assert "accepted_at = self.sim_time_ns" in transact
    assert transact.index("self._step()") < transact.index(
        "self._record_transaction_accepted("
    )
    validation = transact[: transact.index("self.last_transaction_timing = None")]
    assert validation.index('self._record_event(\n                "api_validation_error"') < validation.index(
        'raise ValueError("max_cycles must be a positive integer")'
    )
    wait_loop = transact[transact.index("        for _ in range(max_cycles):") :]
    assert wait_loop.index("self._step()") < wait_loop.index(
        "if self._dut.valid_o.value"
    )
    assert "self.last_transaction_timing = (accepted_at, self.sim_time_ns)" in transact
    assert '"transaction_id": transaction_id' in example
    assert 'self._record_event("response_observed", **evidence)' in example
    assert "latency_cycles=self.sim_time_ns - accepted_at" in transact
    assert example.index("def _step") < example.index("self._dut.Step(1)")
    assert example.index("self._dut.Step(1)") < example.rindex(
        "self._dut.RefreshComb()"
    )




def test_rtl_backend_build_replaces_old_tree_without_loading_generated_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A successful build atomically replaces files without importing workspace code."""

    architecture = tmp_path / "output" / "dut_architecture.md"
    architecture.parent.mkdir(parents=True)
    architecture.write_text(
        "\n# Architecture\n\n```yaml\narchitecture:\n  rtl_language: verilog\n  top_module: dut\n```\n",
        encoding="utf-8",
    )
    rtl = tmp_path / "output" / "rtl" / "dut.v"
    rtl.parent.mkdir(parents=True)
    rtl.write_text(
        "module dut(input a, output y); assign y = a; endmodule\n",
        encoding="ascii",
    )
    target = _workspace_python_dut_root(tmp_path) / "dut"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    (target / "old.py").write_text("OLD = True\n", encoding="utf-8")
    import_marker = tmp_path / "generated_backend_was_imported"
    monkeypatch.setattr("design_with_ppa.checkers.rtl_validation.shutil.which", lambda name: name)

    def fake_subprocess_run(command, **kwargs):
        """Model synthesis, version, and generated-source creation."""

        if command[0] == sys.executable:
            return subprocess.CompletedProcess(command, 0, "", "")
        if command[0] == "yosys":
            return subprocess.CompletedProcess(command, 0, "", "")
        if command == ["picker", "--version"]:
            return subprocess.CompletedProcess(command, 0, "picker 1.0", "")
        assert command[:2] == ["picker", "export"]
        assert command[command.index("--wave_file_name") + 1] == "ucagent.fst"
        assert (
            command[command.index("--vflag") + 1] == "--output-split 2000"
        )
        generated = Path(command[-1])
        generated.mkdir(parents=True)
        (generated / "__init__.py").write_text(
            f"open({str(import_marker)!r}, 'w').write('imported')\n"
            "class DUTdut:\n    pass\n",
            encoding="utf-8",
        )
        (generated / "_UT_dut.so").write_bytes(b"fixture-native-extension")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(
        "design_with_ppa.checkers.runtime.subprocess.run", fake_subprocess_run
    )
    checker = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=_config(),
    ).set_workspace(str(tmp_path))
    passed, _ = checker.do_check()
    assert passed is True
    assert not (target / "old.py").exists()
    assert (target / "__init__.py").is_file()
    assert not import_marker.exists()
    assert not list(target.parent.glob(".build-*"))
    manifest = json.loads(
        (tmp_path / ".ucagent" / "design_with_ppa" / "rtl_backend.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["rtl_sources"] == _rtl_rows(tmp_path)
    assert manifest["schema_version"] == "1.4"
    assert manifest["python_dut_import"] == {
        "module": "dut",
        "class": "DUTdut",
    }
    assert manifest["python_dut_builder"]["coverage"] is True
    assert manifest["python_dut_builder"]["waveform_format"] == "fst"
    assert manifest["generated_content"]["file_count"] == 2
    assert "generated_files" not in manifest
    assert str(target) not in json.dumps(manifest)
    passed, _ = checker.do_check()
    assert passed is True
    assert not import_marker.exists()




def test_rtl_backend_forwards_configured_verilator_args_and_rebuilds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Configured verilator passthrough reaches picker and invalidates caches."""

    architecture = tmp_path / "output" / "dut_architecture.md"
    architecture.parent.mkdir(parents=True)
    architecture.write_text(
        "\n# Architecture\n\n```yaml\narchitecture:\n"
        "  rtl_language: verilog\n  top_module: dut\n```\n",
        encoding="utf-8",
    )
    rtl = tmp_path / "output" / "rtl" / "dut.v"
    rtl.parent.mkdir(parents=True)
    rtl.write_text(
        "module dut(input a, output y); assign y = a; endmodule\n",
        encoding="ascii",
    )
    observed_vflags: list[str | None] = []
    monkeypatch.setattr("design_with_ppa.checkers.rtl_validation.shutil.which", lambda name: name)

    def fake_subprocess_run(command, **kwargs):
        """Model synthesis, version, and export while recording vflag use."""

        if command[0] == sys.executable:
            return subprocess.CompletedProcess(command, 0, "", "")
        if command[0] == "yosys":
            return subprocess.CompletedProcess(command, 0, "", "")
        if command[1:] == ["--version"]:
            return subprocess.CompletedProcess(command, 0, "picker 1.0", "")
        assert command[1] == "export"
        assert command[-2] == "--tdir"
        if "--vflag" in command:
            observed_vflags.append(command[command.index("--vflag") + 1])
        else:
            observed_vflags.append(None)
        generated = Path(command[-1])
        generated.mkdir(parents=True)
        (generated / "__init__.py").write_text(
            "class DUTdut:\n    pass\n", encoding="utf-8"
        )
        (generated / "_UT_dut.so").write_bytes(b"fixture-native-extension")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(
        "design_with_ppa.checkers.runtime.subprocess.run", fake_subprocess_run
    )
    cfg = _config()
    cfg.un_freeze()
    cfg.set_value(
        "design_with_ppa.rtl.python_dut.options",
        {"verilator_args": ["-O3", "--output-split", "4000"]},
    )
    checker = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=cfg,
    ).set_workspace(str(tmp_path))
    passed, _ = checker.do_check()
    assert passed is True
    assert observed_vflags == ["-O3 --output-split 4000"]
    passed, _ = checker.do_check()
    assert passed is True
    assert observed_vflags == ["-O3 --output-split 4000"]

    cfg.set_value("design_with_ppa.rtl.python_dut.options", {"verilator_args": []})
    rebuilt = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=cfg,
    ).set_workspace(str(tmp_path))
    passed, _ = rebuilt.do_check()
    assert passed is True
    assert observed_vflags == ["-O3 --output-split 4000", None]

    # Script launchers preserve argv too; their shebang cannot justify quotes
    # inside the --vflag value passed to the generated build.
    script_launcher = tmp_path / "picker-launcher"
    script_launcher.write_text("#!/bin/sh\nexec picker \"$@\"\n", encoding="ascii")
    monkeypatch.setattr(
        "design_with_ppa.checkers.rtl_validation.shutil.which",
        lambda name: str(script_launcher) if name == "picker" else name,
    )
    scripted = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=_config(),
    ).set_workspace(str(tmp_path))
    passed, _ = scripted.do_check()
    assert passed is True
    assert observed_vflags[-1] == "--output-split 2000"




def test_rtl_backend_ccache_autouse_warns_and_wraps_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """ccache is used automatically, warns when missing, and can be disabled."""

    architecture = tmp_path / "output" / "dut_architecture.md"
    architecture.parent.mkdir(parents=True)
    architecture.write_text(
        "\n# Architecture\n\n```yaml\narchitecture:\n"
        "  rtl_language: verilog\n  top_module: dut\n```\n",
        encoding="utf-8",
    )
    rtl = tmp_path / "output" / "rtl" / "dut.v"
    rtl.parent.mkdir(parents=True)
    rtl.write_text(
        "module dut(input a, output y); assign y = a; endmodule\n",
        encoding="ascii",
    )
    observed_environments: list[dict[str, str] | None] = []
    observed_commands: list[list[str]] = []
    fake_ccache = tmp_path / "bin" / "ccache"
    fake_ccache.parent.mkdir()
    fake_ccache.write_text("#!/bin/sh\nexit 0\n", encoding="ascii")

    def fake_subprocess_run(command, **kwargs):
        """Model the build while capturing the export environment."""

        if command[0] == sys.executable:
            return subprocess.CompletedProcess(command, 0, "", "")
        if command[0] == "yosys":
            return subprocess.CompletedProcess(command, 0, "", "")
        if command[1:] == ["--version"]:
            return subprocess.CompletedProcess(command, 0, "picker 1.0", "")
        assert command[1] == "export"
        observed_environments.append(kwargs.get("env"))
        observed_commands.append(command)
        export_environment = kwargs.get("env")
        if export_environment is not None:
            # The masquerade directory is removed with the transient build
            # root, so its contents must be validated during the export.
            masquerade = Path(export_environment["PATH"].split(os.pathsep)[0])
            resolved_ccache = str(fake_ccache.resolve())
            for compiler_name in (
                "cc",
                "c++",
                "gcc",
                "g++",
                "clang",
                "clang++",
            ):
                compiler_link = masquerade / compiler_name
                assert compiler_link.is_symlink(), compiler_name
                assert os.readlink(compiler_link) == resolved_ccache
        generated = Path(command[-1])
        generated.mkdir(parents=True)
        (generated / "__init__.py").write_text(
            "class DUTdut:\n    pass\n", encoding="utf-8"
        )
        (generated / "_UT_dut.so").write_bytes(b"fixture-native-extension")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(
        "design_with_ppa.checkers.runtime.subprocess.run", fake_subprocess_run
    )

    # Without ccache installed the default build proceeds uncached and
    # recommends installation instead of failing.
    monkeypatch.setattr(
        "design_with_ppa.checkers.rtl_validation.shutil.which",
        lambda name: None if name == "ccache" else name,
    )
    uncached = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=_config(),
    ).set_workspace(str(tmp_path))
    passed, _ = uncached.do_check()
    assert passed is True
    assert observed_environments[-1] is None
    console = capsys.readouterr().out
    assert "ccache is not installed" in console
    assert "apt-get install ccache" in console

    # With ccache installed the default build wraps compilation itself.
    # A distinct verilator_args identity forces a real rebuild instead of
    # the manifest short-circuit from the previous phase.
    monkeypatch.setattr(
        "design_with_ppa.checkers.rtl_validation.shutil.which",
        lambda name: str(fake_ccache) if name == "ccache" else name,
    )
    cached_cfg = _config()
    cached_cfg.un_freeze()
    cached_cfg.set_value(
        "design_with_ppa.rtl.python_dut.options",
        {"verilator_args": ["-O3", "--output-split", "2000"]},
    )
    cached = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=cached_cfg,
    ).set_workspace(str(tmp_path))
    passed, _ = cached.do_check()
    assert passed is True
    environment = observed_environments[-1]
    assert environment is not None
    assert environment["CCACHE_BASEDIR"] == observed_commands[-1][-1]
    assert environment["CCACHE_NOHASHDIR"] == "1"
    assert environment["CCACHE_IGNOREOPTIONS"] == "-march=native"
    assert "ccache is not installed" not in capsys.readouterr().out

    # An explicit opt-out never wraps the build and stays silent.
    cfg = _config()
    cfg.un_freeze()
    cfg.set_value(
        "design_with_ppa.rtl.python_dut.options", {"ccache_enabled": False}
    )
    disabled = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=".ucagent/design_with_ppa/rtl_backend.json",
        timeout=10,
        cfg=cfg,
    ).set_workspace(str(tmp_path))
    passed, _ = disabled.do_check()
    assert passed is True
    assert observed_environments[-1] is None
    assert "ccache" not in capsys.readouterr().out




@pytest.mark.skipif(
    shutil.which("yosys") is None or shutil.which("picker") is None,
    reason="Yosys and the RTL backend builder are required for the real build test",
)
def test_real_rtl_backend_build_without_parent_import(tmp_path: Path) -> None:
    """The real internal builder must produce a source-bound backend package."""

    architecture = tmp_path / "output" / "dut_architecture.md"
    architecture.parent.mkdir(parents=True)
    architecture.write_text(
        "\n# Architecture\n\n```yaml\narchitecture:\n  rtl_language: verilog\n  top_module: dut\n```\n",
        encoding="utf-8",
    )
    rtl = tmp_path / "output" / "rtl" / "dut.v"
    rtl.parent.mkdir(parents=True)
    rtl.write_text(
        "module dut(input a, input b, output y); assign y = a ^ b; endmodule\n",
        encoding="ascii",
    )
    (tmp_path / "output" / "tests").mkdir(parents=True)
    manifest_path = ".ucagent/design_with_ppa/rtl_backend.json"
    checker = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=manifest_path,
        timeout=120,
        cfg=_config(),
    ).set_workspace(str(tmp_path))

    passed, result = checker.do_check()

    assert passed is True, result
    manifest = json.loads((tmp_path / manifest_path).read_text(encoding="utf-8"))
    assert manifest["top_module"] == "dut"
    assert manifest["rtl_sources"] == _rtl_rows(tmp_path)
    assert manifest["generated_content"]["file_count"] > 0
    assert (_workspace_python_dut_root(tmp_path) / "dut" / "__init__.py").is_file()
    passed, result = checker.do_check()
    assert passed is True, result
    assert "already matches" in result["message"]



@pytest.mark.skipif(
    any(
        shutil.which(command) is None
        for command in ("yosys", "picker", "ccache")
    ),
    reason="Yosys, the RTL backend builder, and ccache are required",
)
def test_real_rtl_backend_build_with_ccache(tmp_path: Path) -> None:
    """A ccache-enabled managed build yields the same source-bound runtime."""

    architecture = tmp_path / "output" / "dut_architecture.md"
    architecture.parent.mkdir(parents=True)
    architecture.write_text(
        "\n# Architecture\n\n```yaml\narchitecture:\n"
        "  rtl_language: verilog\n  top_module: dut\n```\n",
        encoding="utf-8",
    )
    rtl = tmp_path / "output" / "rtl" / "dut.v"
    rtl.parent.mkdir(parents=True)
    rtl.write_text(
        "module dut(input a, input b, output y); assign y = a ^ b; endmodule\n",
        encoding="ascii",
    )
    (tmp_path / "output" / "tests").mkdir(parents=True)
    manifest_path = ".ucagent/design_with_ppa/rtl_backend.json"
    checker = RTLBackendBuildChecker(
        architecture_file="output/dut_architecture.md",
        manifest_file=manifest_path,
        timeout=120,
        cfg=_config(),
    ).set_workspace(str(tmp_path))

    passed, result = checker.do_check()

    assert passed is True, result
    manifest = json.loads((tmp_path / manifest_path).read_text(encoding="utf-8"))
    assert manifest["rtl_config"]["python_dut"]["options"]["ccache_enabled"] is True
    assert (_workspace_python_dut_root(tmp_path) / "dut" / "__init__.py").is_file()


def test_python_dut_probe_failure_carries_child_output(tmp_path: Path) -> None:
    """The generated-runtime probe must surface the child's root cause."""

    import design_with_ppa.checkers.runtime as runtime_module

    def fake_run(command, **kwargs):
        """Simulate a generated runtime that crashes on import."""

        del command, kwargs
        return subprocess.CompletedProcess(
            [],
            1,
            "",
            "Traceback (most recent call last):\n"
            "ModuleNotFoundError: No module named 'dut_shim'\n",
        )

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(runtime_module.subprocess, "run", fake_run)
    try:
        with pytest.raises(ValueError, match="dut_shim"):
            runtime_module._probe_python_dut_subprocess(
                tmp_path, "dut", "DUTdut", timeout=10
            )
    finally:
        monkeypatch.undo()


def test_tool_error_lines_extract_midstream_errors() -> None:
    """Decisive tool lines survive even when a long tail would cut them."""

    from design_with_ppa.checkers.evidence import tool_error_lines

    output = (
        "Info: elaborating\n"
        "%Error: dut.v:12: syntax error\n"
        + "Info: filler\n" * 2000
        + "Warning: tail warning\n"
    )
    lines = tool_error_lines(output)
    assert "%Error: dut.v:12: syntax error" in lines
    assert "Warning: tail warning" in lines
    assert tool_error_lines("clean run\n") == []
