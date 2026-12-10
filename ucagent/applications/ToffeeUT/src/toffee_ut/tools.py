"""Thin UCAgent adapters around deterministic project and test automation."""

from contextlib import ExitStack
import fcntl
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, WithJsonSchema, model_validator
import yaml

from ucagent import UCTool
from ucagent import ManagerTool
from ucagent import load_runtime_config
from ucagent.util.file_policy import deepest_matching_write_entry, is_file_writeable, wildcard_entry_overlaps

from .artifact_batch import BatchWriteArgs, write_batch
from .audit import audit_project, summarize
from .build import Simulator, build_dut
from .build_receipts import validate_package_receipts
from .case_pack import export_case
from .coverage import collection_issues, coverage_artifact_revision, configured_thresholds, coverage_data, coverage_index, native_artifacts, native_revisions
from .coverage_preflight import compare_native_counts, point_selector, unhit_dispositions
from .layout import project_layout
from .paths import direct_path, file_revision, local_path, write_json
from .project import check_layout, has_layout, inspect_inputs, scaffold
from .reports import SUMMARY_JSON
from .run_state import read_run_state
from .runner import MAX_RUN_SEED, RunCoveragePreflight, RunNotApplicable, archived_run, configured_seed, current_run, default_targets, run_result, run_tests
from .sources import capture_source_documents, record_source_documents
from .stage_audit import requires_random_review
from .waveform import WaveInfo, waveform_revision


def require_writable(workspace, cfg, paths, *, tree=False):
    """Check both link names and resolved targets, including protected output descendants."""
    root = Path(workspace).resolve()
    protected = list(cfg.get_value("un_write_dirs", []))
    writable = list(cfg.get_value("write_dirs", []))
    for path in paths:
        relative = path.relative_to(root).as_posix()
        local_path(root, relative)
        for name in {relative, path.resolve().relative_to(root).as_posix()}:
            allowed, reason = is_file_writeable(name, protected, writable)
            if not allowed:
                raise ValueError(reason)
            if tree:
                write_depth, _ = deepest_matching_write_entry(name, writable)
                for entry in protected:
                    if len(Path(entry).parts) > write_depth and wildcard_entry_overlaps(entry, name):
                        if not is_file_writeable(entry, protected, writable)[0]:
                            raise ValueError(f"Output directory {name} overlaps protected path {entry}")


class UTBatchWrite(UCTool):
    """Author one maintained contract through the same batch engine used by the Skill."""

    name: str = "UTBatchWrite"
    description: str = ("Preview or atomically apply structured document batches. Upsert requirements, scenarios, "
                        "source reviews and review fields; expand current native zeros without copying them manually. "
                        "Uses existing artifact formats. No tests run and no stage acceptance is granted. "
                        "Read guide_doc/ut_batch_writing.md for supported sections and coverage rules.")
    args_schema: type[BaseModel] = BatchWriteArgs
    workspace: str
    project: str
    dut: str
    cfg: Any

    def _run(self, **request):
        """Keep the batch within configured file authority and return bounded repair diagnostics."""
        try:
            return write_batch(self.workspace, self.project, self.dut, request, self.cfg,
                               authorize=lambda paths: require_writable(self.workspace, self.cfg, paths))
        except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as error:
            return {"ok": False, "error_code": "UT_BATCH_WRITE_INVALID", "error": str(error)[:1800],
                    "next_action": "Read the named artifact and guide_doc/ut_batch_writing.md. Correct the batch or "
                                   "preview the current document again; keep existing evidence and rerun Check after applying."}


class ProjectArgs(BaseModel):
    """Select a deterministic operation on the active UT project."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["inspect", "scaffold", "audit", "summary", "runs", "export_case"] = Field(description="Inspect inputs, initialize a project, audit a phase, derive the summary, view full/delta runs, or publish one CASE.")
    report: str | None = Field(default=None, description="For export_case only: project-relative docs/bugs/open/BUG-…-CASE-…-description/report.md.")
    markdown: str | None = Field(default=None, min_length=1, max_length=80000,
                                 description="For a new export_case: complete KMH report with its kind: issue block. Omit to recheck an already published CASE in place.")
    phase: Literal["inputs", "design", "plan", "environment", "tests", "triage", "final",
                   "requirements", "dut", "groups", "points", "checkpoints", "line_map",
                   "refine", "static", "wrapper", "fixture", "coverage_groups",
                   "coverage_points", "coverage_checks", "env_spec_review", "bundle", "mock",
                   "mock_fixture", "mock_tests", "mock_batch", "environment_impl",
                   "env_selftest", "env_review", "api", "model", "model_fixture",
                   "api_tests", "templates", "case_batch", "refine_tests",
                   "static_validation", "line_coverage", "random", "review", "comprehensive"] = Field(
                       default="tests", description="Named phase or original UT audit phase to validate.")


class UTProject(UCTool):
    """Create and inspect project artifacts without requiring a generation Skill."""

    name: str = "UTProject"
    description: str = "Inspect inputs, initialize a Toffee project, audit and summarize full evidence, view pending delta results, or publish one self-contained CASE."
    args_schema: type[BaseModel] = ProjectArgs
    workspace: str
    project: str
    dut: str
    cfg: Any
    _source_documents: dict = PrivateAttr(default_factory=dict)

    def __init__(self, **data):
        """Capture configured sources before the model can write task artifacts."""
        super().__init__(**data)
        action = ("Publish CASE originals with UTProject(action='export_case', report=..., markdown=...). "
                  "Use ReviewUTCase for review and follow-up changes; preserve accepted originals.")
        self.managed_artifacts = {(Path(self.project) / "docs/bugs" / state).as_posix(): action for state in ("open", "closed")}
        self._source_documents = capture_source_documents(
            self.workspace, self.dut, self.project, self.cfg.get_value("runtime_options.ut_documents", None))

    def _run(self, action, phase="tests", run_manager=None, report=None, markdown=None):
        """Dispatch a fixed operation under the configured workspace write policy."""
        try:
            args = ProjectArgs(action=action, phase=phase, report=report, markdown=markdown)
            if (args.report is not None) != (action == "export_case") or (args.markdown is not None and action != "export_case"):
                raise ValueError("Provide report and optional markdown only for action=export_case")
            if args.action == "audit":
                return audit_project(self.workspace, self.dut, self.project, args.phase,
                                      line_coverage_required=self.cfg.get_value("runtime_options.ut_line_coverage", True),
                                      thresholds=configured_thresholds(self.cfg),
                                      seed=configured_seed(self.cfg),
                                      random_required=args.phase in {"review", "final"} and requires_random_review(self.cfg),
                                      build_options=registered_build_options(self.cfg)
                                      if args.phase in {"wrapper", "final"} else None)
            if args.action == "runs":
                state = read_run_state(self.workspace, self.project, self.dut)
                rows = sorted(state["delta"].items(), key=lambda item: (-item[1]["order"], item[0]))
                attempts = sorted(state.get("case_attempts", {}).items(), key=lambda item: (-item[1]["order"], item[0]))
                return {"ok": True, "full_run": state["full"]["run"] if state["full"] else None,
                         "comparison_run": state["previous_full"]["run"] if state.get("previous_full") else None,
                         "latest_attempt": state["latest"], "delta_count": len(rows),
                         "delta": [{"nodeid": node, **{key: row[key] for key in ("run", "status", "result", "seed")}}
                                   for node, row in rows[:30]],
                         "case_attempts": [{"nodeid": node, **{key: row[key] for key in ("run", "status", "seed")}}
                                           for node, row in attempts[:30]]}
            if action == "export_case":
                return export_case(self.workspace, self.project, self.dut, args.report, args.markdown,
                                   authorize=lambda paths, **flags: require_writable(self.workspace, self.cfg, paths, **flags))
            if action == "scaffold":
                return {"ok": True, **scaffold(self.workspace, self.dut, self.project,
                                               self.cfg.get_value("runtime_options.ut_dut_package", None),
                                               authorize=lambda paths: require_writable(self.workspace, self.cfg, paths))}
            root = local_path(self.workspace, self.project, allow_root=True)
            candidates = ([root / "results/input_inventory.json"] if action == "inspect"
                          else [root / "docs/README.md", root / SUMMARY_JSON])
            require_writable(self.workspace, self.cfg, candidates)
            if action == "inspect":
                if has_layout(root):
                    check_layout(root)
                data = inspect_inputs(self.workspace, self.dut, self.project,
                                      self.cfg.get_value("runtime_options.ut_documents", None),
                                      self.cfg.get_value("runtime_options.ut_rtl_dirs", None),
                                      self.cfg.get_value("runtime_options.ut_document_mode", "auto"))
                record_source_documents(self.workspace, self.dut, self.project, self._source_documents)
                write_json(root / "results/input_inventory.json", data)
                return {"ok": True, **data}
            data = summarize(self.workspace, self.dut, self.project,
                              line_coverage_required=self.cfg.get_value("runtime_options.ut_line_coverage", True),
                              thresholds=configured_thresholds(self.cfg),
                              seed=configured_seed(self.cfg))
            return {"ok": True, "status": data["status"], "run": data["run"], "tests": data["tests"],
                    "report": f"{self.project}/docs/README.md", "machine_report": f"{self.project}/{SUMMARY_JSON}",
                    "problems": data["problems"],
                    "issue_problems": data["issue_problems"][:12],
                    "unclassified_failures": data["unclassified_failures"][:12],
                    "missing_scenarios": data["missing_scenarios"][:12],
                    "unconfirmed_requirements": data["unconfirmed_requirements"][:12],
                    "scope_exclusions": data["scope_exclusions"][:12], "issues_total": len(data["issues"])}
        except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as error:
            return {"ok": False, "error_code": "UT_PROJECT_ERROR", "error": str(error)[:2000],
                    "next_action": "Check the named path or project setting, then retry this operation."}


class NativeBatchPoint(BaseModel):
    """An exact CoverageInfo point; source-line groups are not point evidence."""

    model_config = ConfigDict(extra="forbid")
    metric: Literal["line", "branch", "toggle"]
    build: str = Field(min_length=1)
    source: str = Field(min_length=1)
    line: int = Field(ge=0, strict=True)
    point: str | None = Field(default=None, description="Exact native point from CoverageInfo; omit for a physical line.")

    @model_validator(mode="after")
    def exact_point(self):
        """Require the simulator's exact slot identity when a physical line has multiple counters."""
        if self.metric == "line" and self.point is not None or self.metric != "line" and not self.point:
            raise ValueError("Use one physical line or one exact branch/toggle point")
        return self


class DeferredCoveragePoint(NativeBatchPoint):
    """Record a remaining zero that belongs to separate work or needs external input."""

    reason: str = Field(min_length=1, description="Why this exact zero is outside the current batch or cannot be tested yet. It remains open.")
    evidence: str = Field(min_length=1, description="Existing workspace-relative source that supports the boundary, optionally with #section.")


class NativeCoverageRange(BaseModel):
    """A physical source range that applies to all collected coverage metrics."""

    model_config = ConfigDict(extra="forbid")
    build: str = Field(min_length=1, description="Exact native build ID from CoverageInfo.")
    source: str = Field(min_length=1, description="Exact source path from CoverageInfo.")
    line: int = Field(ge=0, strict=True, description="First source line, inclusive.")
    end_line: int = Field(ge=0, strict=True, description="Last source line, inclusive.")

    @model_validator(mode="after")
    def validate_range(self):
        """Reject a scope with reversed source bounds."""
        if self.end_line < self.line:
            raise ValueError("end_line must be at or after line")
        return self


class CoverageBatch(BaseModel):
    """The evidence for promoting one native coverage batch to a full selection."""

    model_config = ConfigDict(extra="forbid")
    baseline: str = Field(min_length=1, description="Currently published signed full run before the coverage edits, results/<run-id>.")
    targeted: str = Field(min_length=1, description="Current signed targeted run of impacted exact nodeids, results/<run-id>.")
    # Inline this finite inner type so CLI MCP clients get no nested $ref.
    expect_hits: list[Annotated[NativeBatchPoint, WithJsonSchema(NativeBatchPoint.model_json_schema())]] = Field(
        description="Exact baseline zeros this batch must hit. Use [] when making no new-hit claim; baseline review completion is not required.")
    retain_hits: list[Annotated[NativeBatchPoint, WithJsonSchema(NativeBatchPoint.model_json_schema())]] = Field(
        description="Affected existing hits that must stay nonzero in the targeted run; supply [] only if none are affected.")
    scope: list[Annotated[NativeCoverageRange, WithJsonSchema(NativeCoverageRange.model_json_schema())]] = Field(
        default_factory=list, description="Affected RTL ranges decided before probing. Includes all metrics and must contain all expect_hits. Omit to check the entire source files and builds of expect_hits.")
    deferred: list[Annotated[DeferredCoveragePoint, WithJsonSchema(DeferredCoveragePoint.model_json_schema())]] = Field(
        default_factory=list, description="Still-open zeros in the scope that require separate work or external evidence. Keep actionable zeros in this batch.")


class RunArgs(BaseModel):
    """Use explicit test selectors rather than arbitrary shell or pytest options."""

    model_config = ConfigDict(extra="forbid")
    targets: list[str] = Field(default_factory=list, description="Paths or exact node IDs in the registered project-relative test selection. Empty runs the current DUT plus applicable shared tests.")
    keyword: str = Field(default="", description="Optional pytest -k selection expression; empty for final full regression.")
    markers: str = Field(default="", description="Optional pytest -m expression; empty for final full regression.")
    timeout: int = Field(default=0, ge=0, le=3600, description="Seconds; zero uses the configured test timeout.")
    seed: int | None = Field(default=None, ge=1, le=MAX_RUN_SEED, description="Requested native seed; null uses the task seed. The project fixture must pass this seed to the native constructor.")
    waveforms: bool = Field(default=True, description="Capture native DUT waveforms before test execution. Does not advance simulation or change pin writes; false explicitly omits waveform capture.")
    coverage_batch: CoverageBatch | None = Field(default=None, description="Optional Verilator coverage claims to validate before a full run. Compare with CoverageInfo(view='delta', run=...). Remaining zeros and unmet targets are reported, not execution prerequisites. Omit to acquire independent full evidence.")


class CoverageArgs(BaseModel):
    """Page actual uncovered counters without substituting hand-authored percentages."""

    model_config = ConfigDict(extra="forbid")
    metric: Literal["line", "branch", "toggle"] = Field(default="line", description="Metric whose uncovered physical counters to inspect; absent metrics remain not_collected.")
    view: Literal["points", "groups", "delta"] = Field(default="points", description="Read reported misses or their source-line directory. For Verilator, delta compares a targeted run against zeros in the published full.")
    build: str | None = Field(default=None, min_length=1, description="Optional exact native build ID filter; never a glob.")
    source: str | None = Field(default=None, min_length=1, description="Optional exact counter source path filter; no path rewriting or globbing.")
    line: int | None = Field(default=None, ge=0, description="Optional exact source line, or the start of a range with end_line.")
    end_line: int | None = Field(default=None, ge=0, description="Optional inclusive range end. Requires view=delta and a start line.")
    offset: int = Field(default=0, ge=0, description="Offset into the selected zero points or source-line directory.")
    limit: int = Field(default=50, ge=1, le=200, description="Maximum points or directory entries to return.")
    run: str | None = Field(default=None, min_length=1, description="For view=delta, provide a targeted results/<run-id> for current inputs. Other views also accept full_run or comparison_run from UTProject runs as a comparison baseline. Omit to read an applicable full.")

    @model_validator(mode="after")
    def validate_range(self):
        """Allow source ranges only for delta comparisons."""
        if self.end_line is not None and (self.view != "delta" or self.line is None or self.end_line < self.line):
            raise ValueError("end_line requires view=delta and must be at or after line")
        return self


class CoverageInfo(UCTool):
    """Inspect signed simulator counters and the current line-gap review."""

    name: str = "CoverageInfo"
    description: str = "Read signed line/branch/toggle coverage and locate reported misses. Verilator supports exact targeted delta comparisons with the published full; VCS reports cumulative metrics. Supports exact build/source/line filters."
    args_schema: type[BaseModel] = CoverageArgs
    workspace: str
    project: str
    dut: str
    cfg: Any
    _index_cache: tuple | None = PrivateAttr(default=None)
    _delta_cache: tuple | None = PrivateAttr(default=None)

    def _run(self, metric="line", offset=0, limit=50, run_manager=None, view="points", build=None, source=None,
             line=None, run=None, end_line=None):
        """Return bounded native metrics and gap locations from the signed run only."""
        try:
            args = CoverageArgs(metric=metric, offset=offset, limit=limit, view=view, build=build, source=source,
                                line=line, run=run, end_line=end_line)
            thresholds = configured_thresholds(self.cfg)
            filters = {name: getattr(args, name) for name in ("build", "source", "line", "end_line")
                       if getattr(args, name) is not None}
            if args.view == "delta":
                if args.run is None:
                    raise ValueError("Provide the targeted RunToffee run when using view=delta")
                state = read_run_state(self.workspace, self.project, self.dut)
                if not state["full"]:
                    raise ValueError("Establish a full coverage baseline before comparing a targeted run")
                baseline = state["full"]["run"]
                base = archived_run(self.workspace, self.project, baseline, current=False)
                target = archived_run(self.workspace, self.project, args.run)
                revisions = {}
                for checked in (base, target):
                    artifacts = native_artifacts(self.workspace, self.project, self.dut, checked)
                    revisions.update(native_revisions(self.workspace, self.project, checked, artifacts))
                key = (base["record"]["signature"], target["record"]["signature"], tuple(revisions.items()),
                       args.metric, tuple(filters.items()), bool(thresholds))
                cached = self._delta_cache
                if cached is None or cached[0] != key:
                    last_line = args.line if args.end_line is None else args.end_line

                    def include(point):
                        """Match the selected metric, exact identities, and inclusive source range."""
                        metric, build, source, line, _ = point
                        return (metric == args.metric and (args.build is None or build == args.build)
                                and (args.source is None or source == args.source)
                                and (args.line is None or args.line <= line <= last_line))

                    old, new, native = compare_native_counts(self.workspace, self.project, self.dut, base, target,
                                                              include)
                    zeros = sorted(point for point, count in old.items() if count == 0)
                    observed = {point: new.get(point) for point in zeros}
                    unhit = {point for point, count in observed.items() if not count}
                    index = (coverage_index(self.workspace, self.project, self.dut, base, native=native)
                             if unhit or thresholds else None)
                    cached = (key, zeros, observed, unhit, index, bool(old), bool(new))
                _, zeros, observed, unhit, index, baseline_collected, targeted_collected = cached
                pending, tolerated, projected_target = unhit, set(), None
                if index is not None:
                    gains = {point for point, count in observed.items() if count} if thresholds else ()
                    coverage = coverage_data(self.workspace, self.project, self.dut, base, index=index,
                                             thresholds=thresholds, gains=gains)
                    pending, tolerated = unhit_dispositions(coverage["review"], unhit)
                    goal = coverage["targets"][args.metric]
                    if goal["threshold"] is not None:
                        projected_target = goal
                justified = unhit - pending - tolerated
                if any(file_revision(path) != revision for path, revision in revisions.items()):
                    raise ValueError("Coverage artifact changed while reading; retry CoverageInfo")
                self._delta_cache = cached
                points = []
                for point in zeros[args.offset:args.offset + args.limit]:
                    row = {"selector": point_selector(point), "targeted_count": observed[point]}
                    if point in justified:
                        row["disposition"] = "justified"
                    elif point in tolerated:
                        row["disposition"] = "optional"
                    points.append(row)
                if not baseline_collected:
                    next_action = "No baseline counters in this scope. Check the filters and metric collection."
                elif pending and not targeted_collected:
                    next_action = "No targeted counters in this scope. Verify that the affected cases collect this metric."
                elif pending:
                    next_action = "Continue with exact targets for actionable zeros; RunToffee() remains available when current full evidence is needed."
                elif projected_target and projected_target["state"] == "below_threshold":
                    next_action = "The projected coverage is below its final target. Continue coverage work; a full run can collect intermediate evidence."
                elif justified:
                    next_action = "Reuse the baseline review for justified zeros. Call RunToffee() when fresh full evidence is needed."
                elif tolerated:
                    next_action = "The projected target accounts for reviewed optional zeros. Use the signed full for the final verdict."
                elif not zeros:
                    next_action = "No baseline zeros in this scope. Reuse the full for review or select another scope."
                else:
                    next_action = "Reuse this comparison. Request a full only to close a batch needing fresh full evidence."
                return {"ok": True, "run": args.run, "baseline": baseline, "view": "delta", "metric": args.metric,
                        "filters": filters, "offset": args.offset,
                        "baseline_state": "collected" if baseline_collected else "not_collected",
                        "targeted_state": "collected" if targeted_collected else "not_collected",
                        "baseline_zeros": len(zeros), "new_hits": len(zeros) - len(unhit), "unverified": len(unhit),
                        "justified_unhit": len(justified), "tolerated_unhit": len(tolerated),
                        "pending_coverage_total": len(pending), "projected_target": projected_target,
                        "points": points,
                        "next_offset": args.offset + args.limit if args.offset + args.limit < len(zeros) else None,
                        "next_action": next_action}
            comparison = False
            if args.run is None:
                checked = current_run(self.workspace, self.project, self.dut, full=True,
                                      seed=configured_seed(self.cfg))
            else:
                try:
                    checked = archived_run(self.workspace, self.project, args.run)
                    seed = configured_seed(self.cfg)
                    if seed is not None and checked["record"]["seed"] != seed:
                        raise RunNotApplicable("The selected run uses another seed")
                except (RunNotApplicable, FileNotFoundError):
                    state = read_run_state(self.workspace, self.project, self.dut)
                    baselines = {item["run"] for item in (state["full"], state.get("previous_full")) if item is not None}
                    if args.run not in baselines:
                        raise
                    checked = archived_run(self.workspace, self.project, args.run, current=False, historical=True)
                    comparison = True
            record = checked["record"]
            artifacts = native_artifacts(self.workspace, self.project, self.dut, checked)
            revisions = native_revisions(self.workspace, self.project, checked, artifacts)
            key = (record["signature"], tuple(revisions.items()))
            cached = self._index_cache
            if cached is None or cached[0] != key:
                cached = (key, coverage_index(self.workspace, self.project, self.dut, checked, artifacts=artifacts))
            directory = (args.metric, filters, args.offset, args.limit) if args.view == "groups" else None
            data = coverage_data(self.workspace, self.project, self.dut, checked, directory=directory, index=cached[1],
                                 thresholds=thresholds)
            if args.view == "groups":
                page = data["directory"]
            else:
                rows = data[args.metric]["uncovered"]
                if filters:
                    rows = [row for row in rows if all(row[name] == value for name, value in filters.items())]
                uncovered = [row.copy() for row in rows[args.offset:args.offset + args.limit]]
                page = {"uncovered_total": len(rows), "uncovered": uncovered,
                        "next_offset": args.offset + args.limit if args.offset + args.limit < len(rows) else None}
            if any(file_revision(path) != revision for path, revision in revisions.items()):
                raise ValueError("Coverage artifact changed while reading; retry CoverageInfo")
            self._index_cache = cached
            review = data["review"]
            result = {"ok": True, "run": record["run"], "artifacts": list(data["artifacts"]),
                      "full_selection": record["full_selection"], "explicit_archive": args.run is not None,
                    "metrics": {name: {key: value for key, value in data[name].items() if key != "uncovered"}
                                 for name in ("line", "branch", "toggle")},
                     "targets": data["targets"],
                     "review": {**review, "gaps_total": len(review["gaps"]), "gaps": review["gaps"][:12],
                                "tolerated_total": len(review["tolerated"]), "tolerated": review["tolerated"][:12]},
                      "metric": args.metric, "view": args.view, "filters": filters, "offset": args.offset, **page}
            if comparison:
                result["comparison_baseline"] = True
            return result
        except (ValueError, KeyError, TypeError, OSError) as error:
            return {"ok": False, "error_code": "UT_COVERAGE_INVALID", "error": str(error)[:1800],
                    "next_action": "Read guide_doc/ut_coverage.md; obtain current native coverage, then review the actual uncovered counters. Do not substitute a zero/full percentage for missing data."}


class BuildArgs(BaseModel):
    """Select existing workspace RTL, not shell commands or arbitrary build flags."""

    model_config = ConfigDict(extra="forbid")
    source_file: str | None = Field(default=None, description="Workspace-relative .v/.sv source (or complete .fir for GSim). Omit all arguments to use the registered recipe.")
    top: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", description="RTL top name; defaults to the active DUT name.")
    simulator: Simulator = Field(default="verilator", description="Native simulator for this build: verilator, vcs, gsim, or uvs.")
    filelist: list[str] = Field(default_factory=list, description="Additional explicit workspace-relative .v/.sv dependencies.")
    jobs: int = Field(default=2, ge=1, le=32, description="Native build parallelism.")
    build_timeout: int | None = Field(default=None, ge=1, le=14400, strict=True, description="Positive native build budget in seconds, at most 14400; null uses the configured ut_timeout. Independent of test budgets. Ask the operator for a sufficient call window before a long build.")
    timing: bool = Field(default=False, strict=True, description="Allow RTL delays during Verilator compilation; does not modify RTL.")
    rtl_defines: list[str] = Field(default_factory=list, description="Unique NAME or NAME=VALUE RTL macros for both frontend and simulator; values must be safe single-token literals.")
    include_dirs: list[str] = Field(default_factory=list, description="Workspace-relative include directories; files and linked inputs must remain inside the workspace and are fingerprinted before/after building.")


def registered_build(cfg):
    """Read the operator's recipe from resolved configuration, if supplied."""
    runtime = cfg.get_value("runtime_options", None)
    recipe = runtime.get_value("ut_native_build_recipe", None) if runtime is not None else None
    if recipe is None:
        return None
    if hasattr(recipe, "as_dict"):
        recipe = recipe.as_dict()
    simulator = runtime.get_value("ut_simulator", None)
    if isinstance(recipe, dict) and simulator is not None:
        recipe = {"simulator": simulator, **recipe}
    args = BuildArgs.model_validate(recipe, strict=True)
    if not args.source_file:
        raise ValueError("ut_native_build_recipe requires source_file")
    return args


def registered_build_options(cfg, args=None):
    """Project a configured recipe onto the semantic build receipt fields."""
    args = args if args is not None else registered_build(cfg)
    if args is None:
        return None
    return args.model_dump(exclude={"build_timeout", "jobs"})


class BuildToffeeDUT(UCTool):
    """Build the actual supplied DUT package with predictable, bounded Picker options."""

    name: str = "BuildToffeeDUT"
    description: str = "Build supplied RTL using the selected Picker simulator. With an operator-registered recipe, call without arguments to build or reuse an output-bound matching package. Otherwise provide explicit RTL inputs and options. Refuses to replace existing packages."
    args_schema: type[BaseModel] = BuildArgs
    workspace: str
    project: str
    dut: str
    cfg: Any

    def _run(self, source_file=None, top=None, filelist=None, jobs=2, run_manager=None, simulator=None,
             timing=False, rtl_defines=None, include_dirs=None, build_timeout=None):
        """Validate arguments and native-output permissions before invoking Picker."""
        try:
            selected = self.cfg.get_value("runtime_options.ut_simulator", None)
            args = BuildArgs(source_file=source_file, top=top, simulator=simulator or selected or "verilator",
                              filelist=[] if filelist is None else filelist, jobs=jobs,
                              timing=timing, rtl_defines=[] if rtl_defines is None else rtl_defines,
                              include_dirs=[] if include_dirs is None else include_dirs, build_timeout=build_timeout)
            registered = registered_build(self.cfg)
            if registered is not None:
                if args != BuildArgs(simulator=selected or "verilator") and args != registered:
                    raise ValueError("Use BuildToffeeDUT() with the registered recipe; overrides are not allowed")
                args = registered
            if selected is not None and args.simulator != selected:
                raise ValueError(f"This task selected {selected}. Set ut_simulator before starting a different build.")
            if not args.source_file:
                raise ValueError("Provide source_file or configure ut_native_build_recipe")
            root = local_path(self.workspace, self.project, allow_root=True)
            if has_layout(root):
                check_layout(root)
            package = root / "dut" / self.dut
            if registered is not None and (package.exists() or package.is_symlink()):
                evidence = validate_package_receipts(self.workspace, project_layout(self.workspace, self.dut, self.project),
                                                     expected_options=registered_build_options(self.cfg, registered))
                return {"ok": True, "reused": True, "build_evidence": evidence}
            require_writable(self.workspace, self.cfg, [local_path(self.workspace, relative) for relative in
                              (f"{self.project}/dut/{self.dut}", f"{self.project}/results")], tree=True)
            timeout = self.cfg.get_value("runtime_options.ut_timeout", 1200) if args.build_timeout is None else args.build_timeout
            if args.build_timeout is not None and self.get_call_time_out() < timeout + 60:
                raise ValueError(f"Build budget {timeout}s needs a BuildToffeeDUT call window of at least {timeout + 60}s; "
                                 "ask the operator to grant that window, then retry without shortening the build budget")
            return build_dut(self.workspace, self.dut, self.project, args.source_file,
                             top=args.top, filelist=args.filelist, simulator=args.simulator, jobs=args.jobs, timing=args.timing,
                             rtl_defines=args.rtl_defines, include_dirs=args.include_dirs,
                              timeout=timeout,
                             cancelled=self.is_force_exit, progress=lambda message: self.stream_queue.put(message))
        except (ValueError, OSError) as error:
            return {"ok": False, "error_code": "UT_BUILD_ERROR", "error": str(error),
                    "next_action": "Check source_file/filelist/include_dirs, timing, rtl_defines and build_timeout, then read guide_doc/ut_project.md. Preserve existing packages and failure logs; ask the operator for a sufficient call window or an unavailable toolchain."}


class RunToffee(ManagerTool):
    """Run real tests with the selected interpreter and expose verifiable outcomes."""

    name: str = "RunToffee"
    description: str = "Execute registered DUT tests and collect exact outcomes and coverage. Empty targets acquire current full evidence or reuse an applicable complete run. Exact targets execute selected cases. Optional coverage_batch validates comparison claims; coverage gaps and FAIL outcomes do not block a full. Final acceptance still requires Check."
    args_schema: type[BaseModel] = RunArgs
    manager: Any = None
    workspace: str = ""
    project: str = ""
    dut: str = ""

    def bind(self, manager):
        """Bind once to resolved task configuration and stage cancellation ownership."""
        self.manager = manager
        self.workspace = manager.workspace
        values = manager.cfg.get_value("_temp_cfg")
        self.project = values["OUT"]
        self.dut = values["DUT"]
        return self

    def _run(self, targets=None, keyword="", markers="", timeout=0, seed=None, waveforms=True, run_manager=None,
             coverage_batch=None):
        """Run a bounded selection; force-exit also terminates pytest workers."""
        try:
            args = RunArgs(targets=targets or [], keyword=keyword, markers=markers, timeout=timeout, seed=seed,
                           waveforms=waveforms, coverage_batch=coverage_batch)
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
            defaults = default_targets(root, project_layout(self.workspace, self.dut, self.project))
            full = not args.keyword and not args.markers and (not args.targets or set(args.targets) == set(defaults))
            if args.coverage_batch is not None and (not full or not line_required):
                raise RunCoveragePreflight("coverage_batch requires a full selection with native coverage enabled")
            if args.coverage_batch is not None and simulator not in (None, "verilator"):
                raise RunCoveragePreflight("coverage_batch requires Verilator point counters. Call RunToffee() for a new full run.")
            runtime = load_runtime_config(self.workspace)
            with ExitStack() as stack:
                if full:
                    lock = direct_path(local_path(root, f"results/{self.dut}-coverage.lock"))
                    lock.parent.mkdir(parents=True, exist_ok=True)
                    stream = stack.enter_context(lock.open("a"))
                    try:
                        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError as error:
                        raise RunCoveragePreflight("A full run is already in progress; retry after it finishes") from error
                if full and args.coverage_batch is None:
                    # Missing or inapplicable evidence can be regenerated. Invalid signatures
                    # and changed recorded artifacts remain explicit failures, never cache misses.
                    try:
                        checked = current_run(self.workspace, self.project, self.dut, full=True, seed=requested_seed)
                        record = checked["record"]
                        missing = []
                        if line_required:
                            index = coverage_index(self.workspace, self.project, self.dut, checked)
                            missing.extend(collection_issues(index[0], thresholds))
                            if not record["line_coverage_required"]:
                                missing.append("native coverage request")
                        for artifact in checked["manifest"].get("artifacts", ()):
                            if artifact["kind"] in {"native", "native_summary", "functional", "html", "vendor_html", "native_viewers"}:
                                coverage_artifact_revision(root / record["run"], artifact, record)
                        if args.waveforms:
                            for case in checked["cases"]["cases"].values():
                                if (not case["selftest"] and not case.get("waveforms") and any(
                                        dut.get("simulator") != "gsim" or dut.get("waveform_format")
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
                            # Artifact reads may overlap edits; recheck current inputs before reuse.
                            checked = current_run(self.workspace, self.project, self.dut, full=True, seed=requested_seed)
                            if checked["record"]["run"] != record["run"]:
                                raise RunNotApplicable("The published full changed during reuse validation")
                            return run_result(root, checked, {"full_run": record["run"], "delta_count": len(state["delta"])},
                                              reused=True)
                    except (RunNotApplicable, FileNotFoundError):
                        pass
                result = run_tests(self.workspace, self.dut, self.project, args.targets,
                                   keyword=args.keyword, markers=args.markers,
                                   workers=cfg.get_value("runtime_options.ut_workers", 1),
                                   timeout=args.timeout or cfg.get_value("runtime_options.ut_timeout", 1200),
                                   seed=requested_seed, waveforms=args.waveforms, line_coverage_required=line_required,
                                   coverage_batch=args.coverage_batch,
                                   thresholds=thresholds,
                                   python_paths=[runtime["ucagent_python_path"], *runtime.get("plugin_python_paths", [])],
                                   cancelled=lambda: self.is_force_exit() or self.manager.agent.is_break(),
                                   progress=lambda message: self.stream_queue.put(message))
                if not full and result["ok"] and line_required:
                    if simulator == "vcs":
                        result["next_action"] = ("Check the targeted outcomes, then use RunToffee() for new full coverage. "
                                                 "Review the cumulative metrics and located misses with CoverageInfo.")
                    elif simulator in (None, "verilator"):
                        result["next_action"] = (f"With a published full, use CoverageInfo(view='delta', run={result['run']!r}) "
                                                 "with the affected source filters. Continue with exact targets for any actionable zeros.")
                return result
        except RunCoveragePreflight as error:
            return {"ok": False, "error_code": "UT_COVERAGE_PREFLIGHT", "error": str(error)[:1800],
                    "next_action": "Correct the named coverage_batch claim or selection. If the baseline cannot be compared, call RunToffee() without coverage_batch to acquire independent full evidence. For a concurrent full, wait for it to finish."}
        except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as error:
            return {"ok": False, "error_code": "UT_RUN_ERROR", "error": str(error)[:2000],
                    "next_action": "Check project configuration and test target; ask the operator if the runtime is unavailable."}


def create_tools(context):
    """Build task-bound tools without registering any Legacy workflow capability."""
    values = dict(workspace=str(context.workspace), project=context.output_dir, dut=context.dut_name, cfg=context.cfg)
    if context.cfg.get_value('runtime_options.ut_review_standalone', False):
        from .case_followup import ReviewUTCase
        return [ReviewUTCase(**values)]
    if context.cfg.get_value('runtime_options.ut_review_session', False):
        from .bug_review import ReviewCase
        return [ReviewCase(workspace=str(context.workspace), cfg=context.cfg)]
    tools = [UTProject(**values), BuildToffeeDUT(**values), WaveInfo(**values), CoverageInfo(**values), UTBatchWrite(**values)]
    if context.cfg.get_value('runtime_options.ut_case_followup', 'none') != 'none':
        from .case_followup import ReviewUTCase
        tools.append(ReviewUTCase(**values))
    return tools
