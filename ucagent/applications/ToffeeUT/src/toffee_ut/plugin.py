"""Bind verification, review and authorized candidate work to one maintained project."""

import hashlib
import json
from pathlib import Path
from typing import get_args

from ucagent import Plugin, PluginWorkflow, resolve_agent_config
from .preparation import prepare_toffee_workspace

from . import __version__
from .adoption import ToffeeUTAdoptionChecker, stage_catalog, validate_task_selection
from .build import LINE_COVERAGE_SIMULATORS, Simulator, package_simulator
from .checkers import ToffeeUTBatchChecker, ToffeeUTChecker
from .bug_review import ToffeeUTReviewChecker, prepare_bug_review
from .case_followup import ToffeeUTFollowupChecker, case_bindings, check_case_start, publication_outputs
from .case_history import read_publication, select_history
from .coverage import configured_thresholds
from .handoff import ToffeeUTHandoff
from .layout import project_layout
from .paths import local_path
from .project import check_layout, has_layout, inspect_inputs
from .runner import MAX_RUN_SEED
from .tools import RunToffee, create_tools, registered_build, require_writable


CASE_READ_TOOLS = ('ReadTextFile', 'PathList', 'SearchText', 'FindFiles', 'GetFileInfo')
CASE_TOOLS = (*CASE_READ_TOOLS, 'ReviewUTCase', 'CurrentTips', 'RoleInfo', 'Status', 'Detail', 'Check',
              'Complete', 'SetCurrentStageJournal', 'StageJournal', 'Exit')


def _prepare_case_workflow(cfg, context, mode):
    """Apply the workflow's fixed authority and validate only the selected CASE prerequisites."""
    workspace, project, dut = Path(context['WORKSPACE']), context['OUT'], context['DUT']
    authorization = cfg.get_value('runtime_options.ut_authorize_fix', False)
    if type(authorization) is not bool or (mode == 'fix') != authorization:
        raise ValueError('试修需由操作者选 toffee-ut:fix 并设置 ut_authorize_fix=true；review 不接受试修授权。')
    if resolve_agent_config(cfg).get_value('agent.backend.key_name') not in {'langchain', 'blank', 'opencode'}:
        raise ValueError('此工作流需要只暴露 UCA 工具的后端：LangChain 或 UCA 配置的 OpenCode。')
    timeout = cfg.get_value('runtime_options.ut_timeout', 1200)
    if type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError('ut_timeout 必须是 1 到 3600 秒的整数。')
    selectors = cfg.get_value('runtime_options.ut_review_cases', None)
    check_layout(local_path(workspace, project, allow_root=True))
    cases = select_history(workspace, project, dut, selectors)
    accepted = []
    for node, (original, row) in cases.items():
        replay = read_publication(workspace, project, original, row, node, 'reproduce')
        try:
            state = check_case_start(workspace, project, dut, original, row, node, mode, replay)
            if state['availability'] == 'replayable':
                require_writable(workspace, cfg, publication_outputs(workspace, project, original, row, node, mode))
        except (ValueError, OSError) as error:
            raise ValueError(f'{row["path"]}：{error}') from error
        accepted.append(f'- {row["path"]} · `{node}` · `{original["run"]}` · {state["availability"]}')

    cfg.un_freeze()
    cfg.set_value('runtime_options.ut_case_followup', mode)
    cfg.set_value('runtime_options.ut_review_standalone', True)
    cfg.set_value('runtime_options.ut_case_bindings', case_bindings(cases))
    cfg.set_value('runtime_options.ut_review_session', False)
    cfg.set_value('runtime_options.required_mcp_tools', ['ReviewUTCase', 'Check'])
    cfg.set_value('tools.selected_tools', list(CASE_TOOLS))
    cfg.set_value('tools.mcp_only', True)
    cfg.set_value('manager_tools', [])
    cfg.set_value('skill.use_skill', False)
    scope = hashlib.sha256(json.dumps([project, dut, sorted(case_bindings(cases))]).encode()).hexdigest()[:24]
    cfg.set_value('vmanager.progress_file', f'toffee-ut-{mode}-{scope}.json')
    cfg.freeze()
    return {'UT_REVIEW_SELECTION': '\n'.join(accepted)}


def prepare_case_review(cfg, context):
    """Select historical CASEs without granting candidate authority."""
    return _prepare_case_workflow(cfg, context, 'reproduce')


def prepare_case_fix(cfg, context):
    """Require the operator opt-in and a checked replay for each selected CASE."""
    return _prepare_case_workflow(cfg, context, 'fix')


def prepare_workflow(cfg, context):
    """Resolve input routing before stage construction without writing any project files."""
    mode = cfg.get_value("runtime_options.ut_document_mode", "auto")
    documents = cfg.get_value("runtime_options.ut_documents", None)
    rtl_dirs = cfg.get_value("runtime_options.ut_rtl_dirs", None)
    for key, value in (("ut_documents", documents), ("ut_rtl_dirs", rtl_dirs)):
        if value is not None and (not isinstance(value, list) or any(not isinstance(item, str) for item in value)):
            raise ValueError(f"runtime_options.{key} must be null or a list of workspace-relative paths")
    for key, default in (("ut_workers", 1), ("ut_timeout", 1200)):
        value = cfg.get_value(f"runtime_options.{key}", default)
        if type(value) is not int or value < 1:
            raise ValueError(f"runtime_options.{key} must be a positive integer")
        if key == "ut_timeout" and value > 3600:
            raise ValueError("runtime_options.ut_timeout must not exceed 3600 seconds")
    optional = {}
    for key in ("ut_reference_model", "ut_mock_components",
                "ut_human_env_spec_review", "ut_human_env_review"):
        value = cfg.get_value(f"runtime_options.{key}", False)
        if type(value) is not bool:
            raise ValueError(f"runtime_options.{key} must be true or false")
        optional[key] = value
    native = cfg.get_value("runtime_options.ut_dut_package", None)
    if native is not None and not isinstance(native, str):
        raise ValueError("runtime_options.ut_dut_package must be null or a relative path")
    run_seed = cfg.get_value("runtime_options.ut_run_seed", None)
    if run_seed is not None and (type(run_seed) is not int or not 1 <= run_seed <= MAX_RUN_SEED):
        raise ValueError(f"runtime_options.ut_run_seed must be null or an integer in [1, {MAX_RUN_SEED}]")
    recipe = registered_build(cfg)
    layout = project_layout(context["WORKSPACE"], context["DUT"], context["OUT"])
    compiled = package_simulator(context["WORKSPACE"], layout, native)
    configured = cfg.get_value("runtime_options.ut_simulator", None)
    if configured is not None and configured not in get_args(Simulator):
        raise ValueError("ut_simulator must be verilator, vcs, gsim, uvs or null")
    choices = {item for item in (configured, compiled, recipe.simulator if recipe else None) if item is not None}
    if len(choices) > 1:
        raise ValueError("The selected simulator, build recipe and compiled DUT package disagree")
    simulator = next(iter(choices), "verilator")
    line_coverage = cfg.get_value("runtime_options.ut_line_coverage", None)
    if line_coverage is None:
        line_coverage = simulator in LINE_COVERAGE_SIMULATORS
    if type(line_coverage) is not bool or line_coverage and simulator not in LINE_COVERAGE_SIMULATORS:
        raise ValueError(f"ut_line_coverage must be a boolean or null; {simulator} has no physical-line gate")
    optional["ut_line_coverage"] = line_coverage
    task = cfg.get_value("runtime_options.ut_task", "")
    selected = validate_task_selection(task, cfg.get_value("runtime_options.ut_task_stages", None),
                                       stage_catalog([stage.as_dict() for stage in cfg.stage]))
    inventory = inspect_inputs(context["WORKSPACE"], context["DUT"], context["OUT"], documents, rtl_dirs, mode)
    root = local_path(context['WORKSPACE'], context['OUT'], allow_root=True)
    if has_layout(root):
        check_layout(root)
    cfg.un_freeze()
    cfg.set_value("runtime_options.ut_simulator", simulator)
    cfg.set_value("runtime_options.ut_line_coverage", line_coverage)
    configured_thresholds(cfg)
    cfg.set_value('runtime_options.ut_review_standalone', False)
    cfg.set_value('runtime_options.ut_review_session', False)
    followup = cfg.get_value("runtime_options.ut_case_followup", "none")
    nodes = cfg.get_value("runtime_options.ut_followup_cases", None)
    if followup not in ("none", "reproduce", "fix"):
        raise ValueError("ut_case_followup must be none, reproduce or fix")
    if nodes is not None and (followup == "none" or not isinstance(nodes, list) or not nodes
            or any(not isinstance(n, str) or "::" not in n for n in nodes) or len(set(nodes)) != len(nodes)):
        raise ValueError("ut_followup_cases must list distinct exact nodeids with case follow-up enabled")
    if followup != 'none':
        if resolve_agent_config(cfg).get_value('agent.backend.key_name') not in {'langchain', 'blank', 'opencode'}:
            raise ValueError('UT case follow-up requires LangChain or the UCA OpenCode backend')
        cfg.set_value('tools.mcp_only', True)
        # UT retains its authoring tools; neither those tools nor the case tail
        # may write the inventoried RTL. Candidate edits have a separate path.
        from glob import escape
        protected = list(cfg.get_value('un_write_dirs', []))
        protected.extend(escape(path) for path in inventory['rtl'])
        protected.append(escape((Path(context['OUT']) / 'rtl').as_posix()))
        cfg.set_value('un_write_dirs', list(dict.fromkeys(protected)))
    next(stage for stage in cfg.stage if stage.name == "follow_up_failed_cases").skip = followup == "none"
    cfg.set_value("runtime_options.ut_document_mode", inventory["document_mode"])
    optional_stages = {
        "reference_model_implementation": "ut_reference_model",
        "reference_model_fixture_imp": "ut_reference_model",
        "line_coverage_analysis_and_improvement": "ut_line_coverage",
        "mock_design_and_implementation": "ut_mock_components",
        "mock_fixture_implementation": "ut_mock_components",
        "mock_functional_test": "ut_mock_components",
        "test_mock_components_in_batch": "ut_mock_components",
        "human_check_env_specification": "ut_human_env_spec_review",
        "human_check_env_implementation": "ut_human_env_review",
    }
    def configure_optional_stages(stages):
        """Set only explicitly optional original stages without changing their order."""
        for stage in stages:
            if stage.name in optional_stages:
                stage.skip = not optional[optional_stages[stage.name]]
            if stage.has_attr("stage"):
                configure_optional_stages(stage.stage)
    configure_optional_stages(cfg.stage)
    specification = next(stage for stage in cfg.stage if stage.name == "functional_specification_analysis")
    source_review = next(stage for stage in specification.stage if stage.name == "functional_source_review")
    mapping, review = source_review.stage
    if inventory["documents"]:
        line_map = Path(context["OUT"]) / "docs/spec/verification" / f"{context['DUT']}-line-map.md"
        review.reference_files = [*review.reference_files, line_map.as_posix()]
    else:
        # Keep the stage visible but never claim to have mapped non-existent input lines.
        mapping.skip = True
        review.checker[0].args.phase = "checkpoints"
    if selected is not None:
        unavailable = set()

        def find_unavailable(stages, parent_skipped=False):
            """Respect optional configuration rather than enabling hidden dependencies."""
            for stage in stages:
                skipped = parent_skipped or stage.get_value("skip", False) or stage.get_value("ignore", False)
                if skipped:
                    unavailable.add(stage.name)
                find_unavailable(stage.get_value("stage", []), skipped)

        find_unavailable(cfg.stage)
        disabled = sorted(set(selected) & unavailable)
        if disabled:
            raise ValueError(f"Selected task stages are disabled or inapplicable: {disabled}; confirm their configuration first")

        def scope_stages(stages, include_children=False):
            """Select any requested node; keep unselected ancestors as containers only."""
            active = False
            for stage in stages:
                include = include_children or stage.name in selected
                children = scope_stages(stage.get_value("stage", []), include)
                enabled = stage.name not in unavailable and (include or children)
                if enabled and not include:
                    # A selected child does not authorize its parent's aggregate
                    # acceptance work or unrelated siblings.
                    stage.checker, stage.output_files, stage.reference_files, stage.skill_list = [], [], [], []
                    stage.task = ["Execute only the explicitly selected child stages; this container does not authorize aggregate acceptance or unrelated work."]
                stage.skip = not enabled
                active = active or enabled
            return active

        scope_stages(cfg.stage)
        if set(selected) == {'follow_up_failed_cases'}:
            cfg.set_value('tools.selected_tools', list(CASE_TOOLS))
    # Both document modes traverse the full verification lifecycle. Inferred
    # behavior stays unconfirmed; neither path silently skips a review stage.
    if Path(context["OUT"]).as_posix() == "." and cfg.get_value("write_dirs") == ["."]:
        cfg.set_value("write_dirs", ["testbenches", "env", "env.py", "tests", "agent", "agent.py",
                                     "driver", "driver.py", "monitor", "monitor.py", "transactions", "transactions.py",
                                     "model", "model.py", "checker", "checker.py", "scoreboard", "scoreboard.py",
                                     "bundle", "bundle.py", "ports", "ports.py", "coverage", "coverage.py",
                                     "tools", "docs", "dut", "results", "__init__.py", "toffee.toml",
                                     "conftest.py", "pytest.ini", "README.md", "workspace.json", "ucv.json", "requirements.txt"])
    cfg.freeze()
    return {"TB": inventory["testbench"], "DOCUMENT_MODE": inventory["document_mode"],
            "UT_NATIVE_BUILD_GUIDANCE": (
                "已登记构建配方。调用不带参数的 BuildToffeeDUT()，由工具构建或核验复用。" if recipe else
                "无登记的构建配方。已有工程沿用原配方；新工程可用操作者明确给出的 RTL、顶层和构建参数调用 BuildToffeeDUT。输入不完整时先询问。"),
             "UT_BENCH": (Path(context['OUT']) / inventory['bench']).as_posix(),
             "UT_TESTS": ', '.join((Path(context['OUT']) / name).as_posix() for name in inventory['tests']),
            "UT_TASK": task or "Complete the configured verification workflow",
            "UT_TASK_SCOPE": "full configured scope" if selected is None else ", ".join(selected),
            "DESIGN_SPEC": (Path(context["OUT"]) / inventory["design_spec"]).as_posix(),
            "VERIFICATION_SPEC": (Path(context["OUT"]) / inventory["verification_spec"]).as_posix()}


def prepare_adoption(cfg, context):
    """Prepare a read-only project handoff without scaffolding or changing verification inputs."""
    root = local_path(context["WORKSPACE"], context["OUT"], allow_root=True)
    if not root.is_dir():
        raise ValueError("Task adoption needs an existing project; select its path with --output")
    check_layout(root)
    catalog = stage_catalog()
    task = cfg.get_value("runtime_options.ut_task", "")
    validate_task_selection(task, cfg.get_value("runtime_options.ut_task_stages", None), catalog)
    report = local_path(context["WORKSPACE"],
                        (Path(context["OUT"]) / f"docs/reviews/{context['DUT']}-adoption.md").as_posix())
    return {"UT_TASK": task or "Clarify the current user request; do not assume full-DUT acceptance",
            "ADOPTION_REPORT": report.relative_to(Path(context["WORKSPACE"]).resolve()).as_posix(),
            "UT_STAGE_CATALOG": "\n".join(f"{name}: {row['description']}" for name, row in catalog.items())}


def get_plugin():
    """Expose tools, method resources and phase checkers without importing UnitTest."""
    root = Path(__file__).resolve().parent
    return Plugin(
        name="toffee-ut", version=__version__, root=root,
        requires_ucagent=">=2.0.0,<3.0.0",
        python_requirements=("uc-toffee[runner]>=2.4,<3", "pywellen>=0.25.7,<0.26", "wavekit>=0.7.0,<0.8", "PyYAML>=6,<7", "Jinja2>=3.1.6,<4", "markdown-it-py>=3,<5"),
        description="Toffee 2 UT projects with document-aware preparation and deterministic automation",
        tool_factories=(create_tools,), manager_tools=(RunToffee,),
        runtime_hooks=(ToffeeUTHandoff,),
        checkers=(ToffeeUTChecker, ToffeeUTBatchChecker, ToffeeUTAdoptionChecker,
                  ToffeeUTReviewChecker, ToffeeUTFollowupChecker),
        workflows=(PluginWorkflow(
            name="ut", config_file=root / "workflows/ut.yaml",
            purpose="Verify a digital DUT from RTL and specifications using Toffee and native simulation.",
            prepare_workspace=prepare_toffee_workspace,
            guide_doc_paths=(root / "guide_doc",), skill_paths=(root / "skills",),
            template_context_factory=prepare_workflow,
         ), PluginWorkflow(
            name="review", config_file=root / "workflows/review.yaml",
            guide_doc_paths=(root / "guide_doc",), template_context_factory=prepare_case_review,
        ), PluginWorkflow(
            name="fix", config_file=root / "workflows/fix.yaml",
            guide_doc_paths=(root / "guide_doc",), template_context_factory=prepare_case_fix,
        ), PluginWorkflow(
            name="adopt", config_file=root / "workflows/adopt.yaml",
            guide_doc_paths=(root / "guide_doc",), skill_paths=(root / "skills",),
            template_context_factory=prepare_adoption,
        ), PluginWorkflow(
            name="bug_review", config_file=root / "workflows/bug_review.yaml",
            guide_doc_paths=(root / "guide_doc",), template_context_factory=prepare_bug_review,
        )),
    )
