import sys
from pathlib import Path

from ucagent import Plugin, PluginLaunchHooks, PluginWorkflow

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
    ReferencedVipChecker,
    ScoreboardChecksChecker,
    TestbenchStructureChecker,
    TestcaseImplementationChecker,
)
from .checkers.verification_report import UvmVerificationReportChecker
from .utils.plan_schema import load_sync_testplan, load_testpoint_inputs
from .tools.run_repair import RepairUvmRun
from .tools.run_workflow import InspectUvmWaveform, RunUvmPhase, UpdateUvmBugs
from .tools.sync_agent import AddUvmVipSequence, InitUvmVip
from .tools.sync_compile import CompileUvmSync
from .tools.sync_env import GenerateUvmTestbench, GenerateUvmTestbenchDraft
from .tools.testbench_config import InitUvmTestbench, SetUvmTestbenchAgent, SyncUvmCoverage, SyncUvmTests
from .tools.targeted_workflow import (
    CheckTargetedBins, QueryUvmCoverageGaps, RunUvmFinalRegression, RunUvmTargetedRound,
)
from .tools.verification_report import GenerateUvmVerificationReport
from ucuvmgen.testbench import check_testbench


def check_workflow_inputs(context):
    checks = {
        "uvm:plan-testpoints": load_testpoint_inputs,
        "uvm:sync": load_sync_testplan,
        "uvm:run": load_sync_testplan,
        "uvm:targeted": load_sync_testplan,
        "uvm:sync-testbench": load_sync_testplan,
        "uvm:sync-implement": load_sync_testplan,
        "uvm:targeted-supplement-tests": load_sync_testplan,
    }
    check = checks.get(context.workflow)
    if check is None or context.cfg.get_value("agent_run.result_path", None):
        return None
    project = context.workspace / context.output_dir
    try:
        check(project / "testplan.yaml")
        if context.workflow == "uvm:sync-implement":
            check_testbench(project / "testbench.yaml").skeleton.raise_for_errors()
    except (OSError, ValueError) as error:
        print(f"无法启动 {context.workflow}。{error}", file=sys.stderr)
        return 2
    return None


def get_plugin():
    root = Path(__file__).resolve().parent
    guide_paths = (root / "Guide_Doc",)
    plan_guide_paths = (root / "Guide_Doc" / "uvm-testplan.md",)
    implementation_guide_paths = (
        root / "Guide_Doc" / "uvm-principles.md",
        root / "Guide_Doc" / "sv-verification.md",
    )
    return Plugin(
        name="uvm",
        version="0.1.0",
        description="SystemVerilog UVM application for UCAgent",
        root=root,
        requires_ucagent="==2.0.2",
        python_requirements=("ucuvmgen==0.1.0", "PyYAML>=6,<7", "pyslang==10.0.0"),
        checkers=(
            CovergroupsChecker, DutBehaviorsChecker, TestpointsChecker,
            TestbenchStructureChecker, ReferencedVipChecker, DutPortMappingChecker,
            ScoreboardChecksChecker, CoverageImplementationChecker, TestcaseImplementationChecker,
            ProjectSyntaxChecker, UvmRunChecker, RunRepairChecker, UvmSyncCompileChecker, TargetedCoverageChecker, SupplementTestcasesChecker, TestcaseEnvironmentChecker,
            UvmVerificationReportChecker,
        ),
        manager_tools=(
            InitUvmVip, InitUvmTestbench, SetUvmTestbenchAgent, AddUvmVipSequence, SyncUvmCoverage, SyncUvmTests,
            GenerateUvmTestbenchDraft, GenerateUvmTestbench,
            CompileUvmSync, RunUvmPhase, RepairUvmRun, InspectUvmWaveform, UpdateUvmBugs,
            CheckTargetedBins, QueryUvmCoverageGaps, RunUvmTargetedRound, RunUvmFinalRegression,
            GenerateUvmVerificationReport,
        ),
        launch_hooks=PluginLaunchHooks(before_launch=check_workflow_inputs),
        default_workflow="plan-covergroups",
        workflows=(
            PluginWorkflow(
                name="run",
                config_file=root / "workflows" / "run.yaml",
                guide_doc_paths=implementation_guide_paths,
            ),
            PluginWorkflow(
                name="targeted",
                config_file=root / "workflows" / "targeted.yaml",
                guide_doc_paths=(*implementation_guide_paths, root / "Guide_Doc" / "uvm-testcases.md"),
                runtime_config_keys=("uvm_targeted", "uvm_targeted_max_rounds"),
            ),
            PluginWorkflow(
                name="verify",
                config_file=root / "workflows" / "verify.yaml",
                guide_doc_paths=guide_paths,
                runtime_config_keys=("uvm_targeted", "uvm_targeted_max_rounds"),
            ),
            PluginWorkflow(
                name="plan-covergroups",
                config_file=root / "workflows" / "plan-covergroups.yaml",
                guide_doc_paths=plan_guide_paths,
            ),
            PluginWorkflow(
                name="plan-dut-behaviors",
                config_file=root / "workflows" / "plan-dut-behaviors.yaml",
                guide_doc_paths=plan_guide_paths,
            ),
            PluginWorkflow(
                name="plan-testpoints",
                config_file=root / "workflows" / "plan-testpoints.yaml",
                guide_doc_paths=plan_guide_paths,
            ),
            PluginWorkflow(
                name="plan",
                config_file=root / "workflows" / "plan.yaml",
                guide_doc_paths=plan_guide_paths,
            ),
            PluginWorkflow(
                name="sync",
                config_file=root / "workflows" / "sync.yaml",
                guide_doc_paths=guide_paths,
            ),
            PluginWorkflow(
                name="sync-testbench",
                config_file=root / "workflows" / "sync-testbench.yaml",
                guide_doc_paths=guide_paths,
            ),
            PluginWorkflow(
                name="sync-implement",
                config_file=root / "workflows" / "sync-implement.yaml",
                guide_doc_paths=guide_paths,
            ),
            PluginWorkflow(
                name="targeted-supplement-tests",
                config_file=root / "workflows" / "targeted-supplement-tests.yaml",
                guide_doc_paths=implementation_guide_paths,
            ),
        ),
    )
