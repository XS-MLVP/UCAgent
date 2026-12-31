import sys
from shutil import which
from pathlib import Path

from ucagent import Plugin, PluginLaunchHooks, PluginWorkflow

from ._distribution import REQUIRES_UCAGENT, __version__
from .checkers.coverage import CoverageImplementationChecker
from .checkers.plan import CovergroupsChecker, DutBehaviorsChecker, TestpointsChecker
from .checkers.project_syntax import ProjectSyntaxChecker
from .checkers.run_repair import RunRepairChecker
from .checkers.run_workflow import UvmRunChecker
from .checkers.supplement_tests import SupplementTestcasesChecker, TestcaseEnvironmentChecker
from .checkers.sync_compile import UvmSyncCompileChecker
from .checkers.targeted_workflow import TargetedCoverageChecker
from .checkers.testbench import (
    DutPortMappingChecker,
    ReferencedAgentChecker,
    ScoreboardChecksChecker,
    TestbenchStructureChecker,
    TestcaseImplementationChecker,
)
from .checkers.verification_report import UvmVerificationReportChecker
from .preparation import prepare_uvm_workspace
from .simulators import get_backend
from .utils.runner import selected_simulator
from .tools.run_repair import RepairUvmRun
from .tools.run_workflow import InspectUvmWaveform, RunUvmPhase, UpdateUvmBugs
from .tools.sync_agent import AddUvmAgentSequence, InitUvmAgent
from .tools.sync_compile import CompileUvmSync
from .tools.sync_env import GenerateUvmTestbench, GenerateUvmTestbenchDraft
from .tools.testbench_config import InitUvmTestbench, SetUvmTestbenchAgent, SyncUvmCoverage, SyncUvmTests
from .tools.targeted_workflow import (
    CheckTargetedBins, QueryUvmCoverageGaps, RunUvmFinalRegression, RunUvmTargetedRound,
)
from .tools.verification_report import GenerateUvmVerificationReport


def _guide_simulator(stages, backend):
    """Include the selected simulator's constraints only in implementation tasks."""
    notice = f"当前仿真器为 {backend.name}。{backend.guidance}"
    for stage in stages:
        if stage.has_attr("stage"):
            _guide_simulator(stage.stage, backend)
        elif stage.name in {
            "sync_agent_definitions", "sync_agent_transactors", "sync_dut_ports",
            "sync_scoreboard", "sync_functional_coverage", "sync_case_implementations",
            "prepare_uvm_run", "repair_uvm_run", "supplement_testcases", "targeted_rounds", "targeted_final_regression",
        }:
            hint = notice
            if stage.name in {"sync_case_implementations", "prepare_uvm_run", "supplement_testcases"}:
                tools = (backend.name, backend.coverage_executable)
                paths = "、".join(f"{tool}={which(tool) or '未找到'}" for tool in tools)
                hint += f" 启动时 PATH 中的默认工具（未加载项目 setup）：{paths}。"
            if hint in stage.task:
                continue
            # UCAgent freezes the resolved workflow before calling before_launch.
            stage.un_freeze()
            try:
                stage.task = [hint, *stage.task]
            finally:
                stage.freeze()


def check_workflow_inputs(context):
    if context.workflow != "uniuvm:verify":
        return None
    try:
        simulator = selected_simulator(context.workspace / context.output_dir)
        _guide_simulator(context.cfg.stage, get_backend(simulator))
    except (OSError, ValueError) as error:
        print(f"无法选择仿真器。{error}", file=sys.stderr)
        return 2
    return None


def get_plugin():
    root = Path(__file__).resolve().parent
    return Plugin(
        name="uniuvm",
        version=__version__,
        description="UniUVM: plan, build and run SystemVerilog UVM verification",
        root=root,
        requires_ucagent=REQUIRES_UCAGENT,
        python_requirements=("ucuvmgen==0.1.0", "PyYAML>=6,<7", "pyslang>=9.1,<11", "wavekit>=0.7.0,<0.8"),
        checkers=(
            CovergroupsChecker, DutBehaviorsChecker, TestpointsChecker,
            TestbenchStructureChecker, ReferencedAgentChecker, DutPortMappingChecker,
            ScoreboardChecksChecker, CoverageImplementationChecker, TestcaseImplementationChecker,
            ProjectSyntaxChecker, UvmRunChecker, RunRepairChecker, UvmSyncCompileChecker, TargetedCoverageChecker, SupplementTestcasesChecker, TestcaseEnvironmentChecker,
            UvmVerificationReportChecker,
        ),
        manager_tools=(
            InitUvmAgent, InitUvmTestbench, SetUvmTestbenchAgent, AddUvmAgentSequence, SyncUvmCoverage, SyncUvmTests,
            GenerateUvmTestbenchDraft, GenerateUvmTestbench,
            CompileUvmSync, RunUvmPhase, RepairUvmRun, InspectUvmWaveform, UpdateUvmBugs,
            CheckTargetedBins, QueryUvmCoverageGaps, RunUvmTargetedRound, RunUvmFinalRegression,
            GenerateUvmVerificationReport,
        ),
        launch_hooks=PluginLaunchHooks(before_launch=check_workflow_inputs),
        default_workflow="verify",
        config_sections=("uvm_targeted", "uvm_targeted_max_rounds"),
        workflows=(
            PluginWorkflow(
                name="verify",
                source_categories={"main_verilog": "Main RTL", "rtl_extra": "RTL dependencies and file lists",
                                   "requirement": "Verification requirements"},
                source_suffixes={"main_verilog": (".v", ".sv"), "rtl_extra": (".v", ".sv", ".vh", ".svh", ".f"),
                                 "requirement": (".md",)},
                launch_source_help="Select the DUT RTL, dependencies, file list and README.md specification.",
                purpose=(
                    "Verify a digital DUT from RTL and specifications using UVM. "
                    "Plan tests, build the testbench, run regressions, target coverage gaps, "
                    "and generate a verification report."
                ),
                config_file=root / "workflows" / "verify.yaml",
                prepare_workspace=prepare_uvm_workspace,
                guide_doc_paths=(root / "guide_doc",),
                runtime_config_keys=("uvm_targeted", "uvm_targeted_max_rounds"),
            ),
        ),
    )
