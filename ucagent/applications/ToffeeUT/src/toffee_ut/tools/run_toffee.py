"""The RunToffee manager tool and its bounded test-selection arguments."""
from contextlib import ExitStack
import fcntl
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
import yaml

from ucagent import ManagerTool, load_runtime_config

from ..simulation.build_receipts import native_build_records, selected_wrapper
from ..simulation.native_coverage import (
    COVERAGE_ARTIFACT_KINDS,
    collection_issues,
    configured_thresholds,
    coverage_artifact_revision,
    coverage_index,
)
from ..workspace.layout import project_layout
from ..workspace.paths import direct_path, local_path
from ..workspace.spec_sources import InputChanged, check_input_selection
from ..workspace.testbench_analysis import weak_assertion_cases
from ..simulation.run_state import read_run_state
from ..simulation.pytest_runner import (
    MAX_RUN_SEED,
    RunBuildMismatch,
    RunCoveragePreflight,
    RunNotApplicable,
    check_run_build,
    current_run,
    default_targets,
    is_full_selection,
    run_result,
    run_tests,
)
from ..simulation.waveform import waveform_revision
from ..workspace.write_permissions import require_writable
from .build_toffee_dut import registered_build_options
from .coverage_info import CoverageBatch



class RunArgs(BaseModel):
    """Use explicit test selectors rather than arbitrary shell or pytest options."""

    model_config = ConfigDict(extra="forbid")
    targets: list[str] = Field(default_factory=list, description="Paths or exact node IDs in the registered project-relative test selection. Empty runs the current DUT plus applicable shared tests.")
    keyword: str = Field(default="", description="Optional pytest -k selection expression; empty for final full regression.")
    markers: str = Field(default="", description="Optional pytest -m expression; empty for final full regression.")
    timeout: int = Field(default=0, ge=0, le=3600, description="Seconds; zero uses the configured test timeout.")
    seed: int | None = Field(default=None, ge=1, le=MAX_RUN_SEED, description="Requested native seed; null uses the task seed. The project fixture must pass this seed to the native constructor.")
    waveforms: bool = Field(default=True, description="Capture native DUT waveforms before test execution. Does not advance simulation or change pin writes; false explicitly omits waveform capture.")
    refresh: bool = Field(default=False, strict=True, description="Run a fresh full selection without reusing old evidence, including when prior artifacts are damaged. Requires no filters or coverage_batch.")
    coverage_batch: CoverageBatch | None = Field(default=None, description="Optional Verilator coverage claims to validate before a full run. Compare with CoverageInfo(view='delta', run=...). Remaining zeros and unmet targets are reported, not execution prerequisites. Omit to acquire independent full evidence.")


class RunToffee(ManagerTool):
    """Run real tests with the selected interpreter and expose verifiable outcomes."""

    name: str = "RunToffee"
    budget_category: str = Field(default="execution", exclude=True)
    description: str = "Execute registered DUT tests and collect exact outcomes and coverage. Empty targets acquire current full evidence or reuse an applicable complete run. Exact targets execute selected cases. refresh=true forces an unfiltered full run. Optional coverage_batch validates comparison claims; coverage gaps and FAIL outcomes do not block a full. Final acceptance still requires Check."
    args_schema: type[BaseModel] = RunArgs
    manager: Any = None
    workspace: str = ""
    project: str = ""
    dut: str = ""

    _TRIAL_ERROR_MARKERS = (
        "SyntaxError",
        "IndentationError",
        "ImportError",
        "ModuleNotFoundError",
        "ERROR collecting",
        "no tests ran",
        "Test execution failed:",
    )

    def classify_budget_outcome(
        self, raw_args, result=None, *, error: BaseException | None = None, force_exit: bool = False
    ) -> str:
        """Charge preflight, collection errors, and crashes as trial_error."""
        outcome = super().classify_budget_outcome(raw_args, result, error=error, force_exit=force_exit)
        if outcome != "effective":
            return outcome
        payload, _ = self.unwrap_tool_payload(result)
        if isinstance(payload, str) and any(m in payload for m in self._TRIAL_ERROR_MARKERS):
            return "trial_error"
        return "effective"

    def bind(self, manager):
        """Bind once to resolved task configuration and stage cancellation ownership."""
        self.manager = manager
        self.workspace = manager.workspace
        values = manager.cfg.get_value("_temp_cfg")
        self.project = values["OUT"]
        self.dut = values["DUT"]
        return self

    def _run(self, targets=None, keyword="", markers="", timeout=0, seed=None, waveforms=True, run_manager=None,
             coverage_batch=None, refresh=False):
        """Run a bounded selection; force-exit also terminates pytest workers."""
        try:
            args = RunArgs(targets=targets or [], keyword=keyword, markers=markers, timeout=timeout, seed=seed,
                           waveforms=waveforms, coverage_batch=coverage_batch, refresh=refresh)
            if args.refresh and (args.targets or args.keyword or args.markers or args.coverage_batch is not None):
                raise ValueError("RunToffee(refresh=true) requires an unfiltered full run without coverage_batch")
            root = local_path(self.workspace, self.project, allow_root=True)
            require_writable(self.workspace, self.manager.cfg, [root / "results"], tree=True)
            cfg = self.manager.cfg
            configured_seed = cfg.get_value("runtime_options.ut_run_seed", None)
            if configured_seed is not None and args.seed not in (None, configured_seed):
                raise ValueError(f"This task requires the registered seed {configured_seed}")
            requested_seed = configured_seed if configured_seed is not None else args.seed
            if requested_seed is None:
                requested_seed = cfg.seed
            line_required = cfg.get_value("runtime_options.ut_line_coverage", True)
            simulator = cfg.get_value("runtime_options.ut_simulator", None)
            thresholds = configured_thresholds(cfg)
            layout = project_layout(self.workspace, self.dut, self.project)
            build_options = registered_build_options(cfg)
            defaults = default_targets(root, layout)
            full = is_full_selection(args.targets, defaults, keyword=args.keyword, markers=args.markers)
            if args.coverage_batch is not None and (not full or not line_required):
                raise RunCoveragePreflight("coverage_batch requires a full selection with native coverage enabled")
            if args.coverage_batch is not None and simulator not in (None, "verilator"):
                raise RunCoveragePreflight("coverage_batch requires Verilator point counters. Call RunToffee() for a new full run.")
            try:
                check_input_selection(self.workspace, self.dut, self.project,
                                      cfg.get_value("runtime_options.ut_documents", None),
                                      cfg.get_value("runtime_options.ut_rtl_dirs", None),
                                      cfg.get_value("runtime_options.ut_document_mode", None), layout=layout)
            except InputChanged as error:
                return {"ok": False, "error_code": "UT_INPUT_CHANGED", "error": str(error)[:2000],
                        "next_action": error.next_action}
            except (ValueError, KeyError, TypeError, OSError) as error:
                return {"ok": False, "error_code": "UT_INPUT_SELECTION_CHANGED", "error": str(error)[:2000],
                        "next_action": "核对输入，调用 UTProject(action='inspect') 重新盘点并复审受影响的内容。"}
            runtime = load_runtime_config(self.workspace)
            from ..lemmas import lemma_catalog

            catalog = None
            selected = cfg.get_value('runtime_options.ut_lemma_packs', None)
            if selected:
                catalog = lemma_catalog(selected, cfg.get_value('runtime_options.ut_lemma_pack_paths', None))
            with ExitStack() as stack:
                if full:
                    lock = direct_path(local_path(root, f"results/{self.dut}-coverage.lock"))
                    lock.parent.mkdir(parents=True, exist_ok=True)
                    stream = stack.enter_context(lock.open("a"))
                    try:
                        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError as error:
                        raise RunCoveragePreflight("A full run is already in progress; retry after it finishes") from error
                if full and not args.refresh and args.coverage_batch is None:
                    # Missing or inapplicable evidence can be regenerated; changed inputs remain explicit failures.
                    try:
                        checked = current_run(self.workspace, self.project, self.dut, full=True, seed=requested_seed)
                        record = checked["record"]
                        if rules := record.get('lemma_cards'):
                            catalog = catalog or lemma_catalog()
                            if any(catalog.get(key) != card for key, card in rules.items()):
                                raise RunNotApplicable('The selected lemma rules changed')
                        missing = []
                        if simulator is not None:
                            wrapper = selected_wrapper(layout)
                            if any(build['name'] == wrapper['class'] and wrapper['source'] in build['files']
                                   and build.get('simulator', 'verilator') != simulator
                                   for build in native_build_records(checked['manifest'])):
                                raise RunNotApplicable('The selected DUT simulator changed')
                        if line_required:
                            index = coverage_index(self.workspace, self.project, self.dut, checked)
                            missing.extend(collection_issues(index[0], thresholds))
                            if not record["line_coverage_required"]:
                                missing.append("native coverage request")
                        for artifact in checked["manifest"].get("artifacts", ()):
                            if artifact["kind"] in COVERAGE_ARTIFACT_KINDS:
                                coverage_artifact_revision(root / record["run"], artifact, record)
                        if args.waveforms:
                            for case in checked["cases"]["cases"].values():
                                captured = [wave["native_dut"] for wave in case.get("waveforms", ())]
                                if (not case["selftest"] and any(
                                        dut not in captured and dut.get("waveform_supported") is not False
                                        for dut in case["native_duts"])):
                                    missing.append("waveforms")
                                for wave in case.get("waveforms", ()):
                                    waveform_revision(root, record, wave["path"])
                        state = read_run_state(self.workspace, self.project, self.dut)
                        newer = any(row["seed"] == requested_seed and row["published"] > state["full"]["order"]
                                    for row in (*state["delta"].values(), *state.get("case_attempts", {}).values()))
                        interrupted = state["latest"] and state["latest"]["status"] != "complete"
                        if (not missing and not newer and not interrupted
                                and state["full"]["run"] == record["run"]):
                            # Matching source hashes alone cannot prove the recorded PASS met the
                            # current assertion rules. Re-execute rather than relabel a sealed run.
                            passed = {node: case for node, case in checked['cases']['cases'].items()
                                      if not case['selftest'] and case['status'] == 'PASS'}
                            if (weak_assertion_cases(self.workspace, self.project, passed)
                                    or any('FAIL' in case['phases']['call'].get(field, {}).values() for case in passed.values()
                                           for field in ('comparisons', 'contract_checks'))):
                                raise RunNotApplicable('An invalid functional PASS requires a fresh run')
                            # Artifact reads may overlap edits; recheck current inputs before reuse.
                            checked = current_run(self.workspace, self.project, self.dut, full=True, seed=requested_seed)
                            if checked["record"]["run"] != record["run"]:
                                raise RunNotApplicable("The published full changed during reuse validation")
                            check_run_build(self.workspace, layout, build_options)
                            result = run_result(root, checked, {"full_run": record["run"], "delta_count": len(state["delta"])}, reused=True)
                            if result.get("vendor_coverage_error"):
                                result["next_action"] += " After repairing optional coverage reporting, call RunToffee(refresh=true)."
                            return result
                    except (RunNotApplicable, FileNotFoundError):
                        pass
                result = run_tests(self.workspace, self.dut, self.project, args.targets,
                                   keyword=args.keyword, markers=args.markers,
                                   workers=cfg.get_value("runtime_options.ut_workers", 1),
                                   timeout=args.timeout or cfg.get_value("runtime_options.ut_timeout", 1200),
                                   seed=requested_seed, waveforms=args.waveforms, line_coverage_required=line_required,
                                   simulator=simulator, build_options=build_options, lemma_catalog=catalog,
                                   coverage_batch=args.coverage_batch,
                                   thresholds=thresholds,
                                   python_paths=[runtime["ucagent_python_path"], *runtime.get("plugin_python_paths", [])],
                                   cancelled=lambda: self.is_force_exit() or self.manager.agent.is_break(),
                                   progress=lambda message: self.stream_queue.put(message))
                if result.get("vendor_coverage_error"):
                    result["next_action"] += " After repairing optional coverage reporting, call RunToffee(refresh=true)."
                if not full and result["ok"] and line_required:
                    if simulator == "vcs":
                        result["next_action"] = ("Check the targeted outcomes, then use RunToffee() for new full coverage. "
                                                 "Review the cumulative metrics and located misses with CoverageInfo.")
                    elif simulator in (None, "verilator"):
                        result["next_action"] = (f"With a published full, use CoverageInfo(view='delta', run={result['run']!r}) "
                                                 "with the affected source filters. Continue with exact targets for any actionable zeros.")
                return result
        except RunBuildMismatch as error:
            return {"ok": False, "error_code": "UT_WRAPPER_BUILD_EVIDENCE", "error": str(error)[:2000],
                    "next_action": "保留构建回执，请操作者核对当前输入和配方，按需归档旧包并重新构建，再检查 wrapper。"}
        except RunCoveragePreflight as error:
            return {"ok": False, "error_code": "UT_COVERAGE_PREFLIGHT", "error": str(error)[:1800],
                    "next_action": "Correct the named coverage_batch claim or selection. If the baseline cannot be compared, call RunToffee() without coverage_batch to acquire independent full evidence. For a concurrent full, wait for it to finish."}
        except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as error:
            return {"ok": False, "error_code": "UT_RUN_ERROR", "error": str(error)[:2000],
                    "next_action": "Check project configuration and test target; ask the operator if the runtime is unavailable."}
