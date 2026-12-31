"""Prepare the main Toffee verification workflow and its optional stages."""

import hashlib
import json
from pathlib import Path

from ucagent import PluginWorkflow

from ..workspace.launch_inputs import check_main_source, configured_inputs, validate_launch_source
from ..lemmas import build_lemma_hint, screening_inputs
from ..workspace.layout import preserve_source_layout, project_layout
from ..workspace.paths import local_path
from ..workspace.project_setup import check_layout, has_layout, inspect_inputs
from ..simulation.dut_build import LINE_COVERAGE_SIMULATORS, package_entry, resolve_simulator
from ..simulation.native_coverage import configured_thresholds
from ..simulation.pytest_runner import MAX_RUN_SEED
from ..simulation.run_state import read_run_state
from ..waveforms.readers import configured_readers
from ._task_scope import stage_catalog, validate_task_selection
from ..workspace.source_staging import UTPreparation, prepare_toffee_workspace
from ..tools.build_toffee_dut import registered_build
from ._project_failure_review import CASE_TOOLS, supports_case_tools


def get_workflow(root):
    """Register the UT stages, optional skills and raw-input preparation hook."""
    return PluginWorkflow(
        source_categories={"main_verilog": "Main RTL", "rtl_extra": "Extra RTL",
                           "requirement": "Verification Needs", "spec": "Spec"},
        source_suffixes={"main_verilog": (".v", ".sv", ".fir"),
                         "rtl_extra": (".v", ".sv", ".fir", ".vh", ".svh", ".scala"),
                         "requirement": (".md", ".txt", ".rst", ".pdf"), "spec": (".md", ".txt", ".rst", ".pdf")},
        required_source_categories=("main_verilog", "requirement"),
        name="ut", config_file=root / "workflows/ut.yaml",
        purpose="Verify a digital DUT from RTL and specifications using Toffee and native simulation. "
                "Set preparation.export_cross_evidence=true to export protocol-agnostic "
                "ut_project/docs/cross-evidence.json at final delivery (guide_doc/ut_cross.md).",
        prepare_workspace=prepare_toffee_workspace, preparation_schema=UTPreparation,
        template_context_factory=prepare_context,
        validate_launch_source=validate_launch_source, preview_context_factory=preview_context,
        launch_source_help="Select the top RTL and one verification requirements document. Add RTL dependencies and supporting specifications as needed.",
        guide_doc_paths=(root / "guide_doc",), skill_paths=(root / "skills",),
        skill_packages={"uc-toffee": "toffee"},
        skill_entry_point_groups=("ucagent.skill_packages",),
    )


def preview_context(cfg, context, *, source, files, categories):
    """Bind task-relative destinations to the exact files visible after preparation."""
    source = source.resolve()
    dut = context["DUT"]
    if not files:
        raise ValueError("A source manifest is required for ToffeeUT preview")
    selected = [local_path(source, name) for name in files]
    included = {path for item in selected for path in (item, *item.parents)}
    prefix = source if preserve_source_layout(source, dut, included.__contains__) else source / dut
    projected = {prefix / item.relative_to(source): item for item in selected}
    selection = None
    if categories:
        selection = validate_launch_source(source=source, dut_name=dut, categories=categories,
                                           output=context["OUT"], cfg=cfg)
    return prepare_context(cfg, {**context, "WORKSPACE": str(source)}, projected=projected, selection=selection)


def prepare_context(cfg, context, *, projected=None, selection=None):
    """Resolve input routing before stage construction without writing any project files."""
    configured_readers(cfg)
    mode = cfg.get_value("runtime_options.ut_document_mode", "auto")
    documents, rtl_dirs = configured_inputs(cfg)
    lemma_packs = cfg.get_value("runtime_options.ut_lemma_packs", None)
    if lemma_packs is not None and (not isinstance(lemma_packs, list) or any(not isinstance(item, str) for item in lemma_packs)):
        raise ValueError("runtime_options.ut_lemma_packs must be null or a list of pack IDs")
    lemma_pack_paths = cfg.get_value("runtime_options.ut_lemma_pack_paths", None)
    if lemma_pack_paths is not None and (not isinstance(lemma_pack_paths, list) or any(not isinstance(item, str) for item in lemma_pack_paths)):
        raise ValueError("runtime_options.ut_lemma_pack_paths must be null or a list of pack directory paths")
    lemma_auto_hint = cfg.get_value("runtime_options.ut_lemma_auto_hint", True)
    if type(lemma_auto_hint) is not bool:
        raise ValueError("runtime_options.ut_lemma_auto_hint must be true or false")
    valid_layers = {"ut", "formal", "it", "system", "static"}
    lemma_layers = cfg.get_value("runtime_options.ut_lemma_layers", None)
    if lemma_layers is not None and (
        not isinstance(lemma_layers, list) or not lemma_layers
        or any(not isinstance(item, str) or item not in valid_layers for item in lemma_layers)
    ):
        raise ValueError(f"runtime_options.ut_lemma_layers must be null or a non-empty list from {sorted(valid_layers)}")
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
    if recipe and projected is None:
        check_main_source(context["WORKSPACE"], context["DUT"], recipe.source_file)
    included = None
    if projected is not None:
        visible = {path for item in projected for path in (item, *item.parents)}
        included = visible.__contains__
    layout = project_layout(context["WORKSPACE"], context["DUT"], context["OUT"], included=included)
    package = package_entry(context["WORKSPACE"], layout, native, projected=projected)
    # A default for a new build cannot identify an existing package.
    simulator = resolve_simulator(package, layout['export_name'],
                                  configured=cfg.get_value('runtime_options.ut_simulator', None),
                                  declared=cfg.get_value('runtime_options.ut_native_build_recipe.simulator', None))
    line_coverage = cfg.get_value("runtime_options.ut_line_coverage", None)
    if line_coverage is None:
        line_coverage = simulator in LINE_COVERAGE_SIMULATORS
    if type(line_coverage) is not bool or line_coverage and simulator not in LINE_COVERAGE_SIMULATORS:
        raise ValueError(f"ut_line_coverage must be a boolean or null; {simulator} has no physical-line gate")
    optional["ut_line_coverage"] = line_coverage
    task = cfg.get_value("runtime_options.ut_task", "")
    selected = validate_task_selection(task, cfg.get_value("runtime_options.ut_task_stages", None),
                                       stage_catalog([stage.as_dict() for stage in cfg.stage]))
    inventory = inspect_inputs(context["WORKSPACE"], context["DUT"], context["OUT"], documents, rtl_dirs, mode, layout=layout,
                               projected=projected, selection=selection)
    root = local_path(context['WORKSPACE'], context['OUT'], allow_root=True)
    if projected is None and has_layout(root):
        check_layout(root)
    cfg.un_freeze()
    if "main_verilog" in inventory:
        cfg.set_value("runtime_options.ut_rtl_dirs", inventory["rtl_paths"])
        cfg.set_value("runtime_options.ut_documents", inventory["document_paths"])
    cfg.set_value("runtime_options.ut_simulator", simulator)
    cfg.set_value("runtime_options.ut_line_coverage", line_coverage)
    configured_thresholds(cfg)
    followup = cfg.get_value("runtime_options.ut_case_followup", "none")
    nodes = cfg.get_value("runtime_options.ut_followup_cases", None)
    if followup not in ("none", "reproduce", "fix"):
        raise ValueError("ut_case_followup must be none, reproduce or fix")
    if nodes is not None and (followup == "none" or not isinstance(nodes, list) or not nodes
            or any(not isinstance(n, str) or "::" not in n for n in nodes) or len(set(nodes)) != len(nodes)):
        raise ValueError("ut_followup_cases must list distinct exact nodeids with case follow-up enabled")
    if followup != 'none':
        if not supports_case_tools(cfg):
            raise ValueError('UT case follow-up requires LangChain or the UCA OpenCode backend')
        cfg.set_value('tools.mcp_only', True)
        # UT retains its authoring tools; neither those tools nor the case tail
        # may write the inventoried RTL. Candidate edits have a separate path.
        from glob import escape
        protected = list(cfg.get_value('un_write_dirs', []))
        protected.extend(escape(path) for path in inventory['rtl'])
        protected.append(escape((Path(context['OUT']) / 'rtl').as_posix()))
        cfg.set_value('un_write_dirs', list(dict.fromkeys(protected)))
    cfg.set_value('runtime_options.ut_review_standalone', False)
    cfg.set_value('runtime_options.ut_review_session', False)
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
    # Inspection will supply page-traceable text for selected PDFs before mapping.
    if inventory["documents"]:
        line_map = Path(context["OUT"]) / "docs/spec/verification" / f"{context['DUT']}-line-map.md"
        review.reference_files = [*review.reference_files, line_map.as_posix()]
    else:
        # Keep the stage visible but never claim to have mapped non-existent input lines.
        mapping.skip = True
    if selected is not None:
        unavailable = set()
        enabled_stages = []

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
                if enabled:
                    enabled_stages.append(stage.name)
                active = active or enabled
            return active

        scope_stages(cfg.stage)
        if not review.skip and mapping.skip and inventory['documents']:
            raise ValueError(f'{review.name} requires current line mapping for text inputs. '
                             f'Include {mapping.name} in runtime_options.ut_task_stages or select {source_review.name}.')
        # Restoring the full task's index or skip flags would override the operator's scope.
        scope = [context['DUT'], Path(context['OUT']).as_posix(), task, sorted(selected), enabled_stages]
        if 'follow_up_failed_cases' in selected:
            scope.extend([followup, sorted(nodes or [])])
        if selected == ['follow_up_failed_cases']:
            cfg.set_value('tools.selected_tools', list(CASE_TOOLS))
            # A follow-up-only task consumes a fixed full run. Other scopes may produce it.
            baseline = (read_run_state(context['WORKSPACE'], context['OUT'], context['DUT'])['full']
                        if projected is None else None)
            scope.append(baseline['run'] if baseline else None)
        identity = hashlib.sha256(json.dumps(scope).encode()).hexdigest()[:24]
        cfg.set_value('vmanager.progress_file', f'toffee-ut-task-{identity}.json')
    # Both document modes traverse the full verification lifecycle. Inferred
    # behavior stays unconfirmed; neither path silently skips a review stage.
    if Path(context["OUT"]).as_posix() == "." and cfg.get_value("write_dirs") in (["."], [".", "README.md"]):
        cfg.set_value("write_dirs", ["testbenches", "env", "env.py", "tests", "agent", "agent.py",
                                     "driver", "driver.py", "monitor", "monitor.py", "transactions", "transactions.py",
                                     "model", "model.py", "checker", "checker.py", "scoreboard", "scoreboard.py",
                                     "bundle", "bundle.py", "ports", "ports.py", "coverage", "coverage.py",
                                     "tools", "docs", "dut", "results", "__init__.py", "toffee.toml",
                                     "conftest.py", "pytest.ini", "README.md", "workspace.json", "ucv.json", "requirements.txt"])
    cfg.freeze()
    profile_hint = "未在设计规格中声明 profile；按模块实际特征在阶段 1 补充并在必要时启用 ut_reference_model / ut_mock_components。"
    signal_text, design = screening_inputs(context['WORKSPACE'], context['DUT'], inventory)
    if design:
        from ..workspace.specifications import profile_recommendations

        if recs := profile_recommendations(design):
            profile_hint = ' '.join(recs)
    lemma_hint, _loaded_packs, _suggestions = build_lemma_hint(
        lemma_packs,
        extra_paths=lemma_pack_paths,
        auto_hint=lemma_auto_hint,
        signal_text=signal_text,
        profile=design.get('profile'),
        layers=lemma_layers,
    )
    return {"TB": inventory["testbench"], "DOCUMENT_MODE": inventory["document_mode"],
            "UT_NATIVE_BUILD_GUIDANCE": (
                "已登记构建配方。调用不带参数的 BuildToffeeDUT()，由工具构建或核验复用。" if recipe else
                "已提供预编译 DUT 包。使用 UTProject 初始化或核验工程，复用该包，无需重新构建。" if package is not None else
                "无登记的构建配方。已有工程沿用原配方；新工程可用操作者明确给出的 RTL、顶层和构建参数调用 BuildToffeeDUT。输入不完整时先询问。"),
             "UT_BENCH": (Path(context['OUT']) / inventory['bench']).as_posix(),
             "UT_TESTS": ', '.join((Path(context['OUT']) / name).as_posix() for name in inventory['tests']),
            "UT_TASK": task or "完成本次配置中已启用的验证工作",
            "UT_TASK_SCOPE": "本次启用的全部阶段" if selected is None else "、".join(selected),
            "UT_PROFILE_HINT": profile_hint,
            "UT_LEMMA_HINT": lemma_hint,
            "DESIGN_SPEC": (Path(context["OUT"]) / inventory["design_spec"]).as_posix(),
            "VERIFICATION_SPEC": (Path(context["OUT"]) / inventory["verification_spec"]).as_posix()}
