"""The CoverageInfo tool and its bounded native-coverage arguments."""
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, WithJsonSchema, model_validator

from ucagent import UCTool

from ..simulation.native_coverage import (
    NATIVE_METRICS,
    collection_issues,
    configured_thresholds,
    coverage_data,
    coverage_index,
    directory_page,
    native_artifacts,
    native_revisions,
)
from ..simulation.coverage_comparison import compare_native_counts, point_selector, unhit_dispositions
from ..simulation.functional_coverage import functional_artifact, functional_page, functional_verdict, load_functional_snapshot
from ..workspace.paths import file_revision, local_path
from ..workspace.specifications import verification_scope
from ..simulation.run_state import read_run_state
from ..simulation.pytest_runner import (
    RunCoveragePreflight,
    RunNotApplicable,
    archived_run,
    configured_seed,
    current_run,
)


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
    baseline: str = Field(min_length=1, description="Currently published full run before the coverage edits, results/<run-id>.")
    targeted: str = Field(min_length=1, description="Current targeted run of impacted exact nodeids, results/<run-id>.")
    # Inline this finite inner type so CLI MCP clients get no nested $ref.
    expect_hits: list[Annotated[NativeBatchPoint, WithJsonSchema(NativeBatchPoint.model_json_schema())]] = Field(
        description="Exact baseline zeros this batch must hit. Use [] when making no new-hit claim; baseline review completion is not required.")
    retain_hits: list[Annotated[NativeBatchPoint, WithJsonSchema(NativeBatchPoint.model_json_schema())]] = Field(
        description="Affected existing hits that must stay nonzero in the targeted run; supply [] only if none are affected.")
    scope: list[Annotated[NativeCoverageRange, WithJsonSchema(NativeCoverageRange.model_json_schema())]] = Field(
        default_factory=list, description="Affected RTL ranges decided before probing. Includes all metrics and must contain all expect_hits. Omit to check the entire source files and builds of expect_hits.")
    deferred: list[Annotated[DeferredCoveragePoint, WithJsonSchema(DeferredCoveragePoint.model_json_schema())]] = Field(
        default_factory=list, description="Still-open zeros in the scope that require separate work or external evidence. Keep actionable zeros in this batch.")


class CoverageArgs(BaseModel):
    """Page actual uncovered counters without substituting hand-authored percentages."""

    model_config = ConfigDict(extra="forbid")
    metric: Literal["line", "branch", "toggle", "functional"] = Field(default="line", description="Metric to inspect: native line/branch/toggle counters, or functional coverage (groups, items, and unhit bins without bulky provenance).")
    view: Literal["points", "groups", "delta", "bins"] = Field(default="points", description="Native metrics: reported misses ('points'), source-line directory ('groups'), or Verilator targeted 'delta'. Functional metric: group summaries ('groups'), points/crosses ('points'), or individual bins ('bins').")
    build: str | None = Field(default=None, min_length=1, description="Optional exact native build ID filter; never a glob.")
    source: str | None = Field(default=None, min_length=1, description="Optional exact counter source path filter; no path rewriting or globbing.")
    line: int | None = Field(default=None, ge=0, description="Optional exact source line, or the start of a range with end_line.")
    end_line: int | None = Field(default=None, ge=0, description="Optional inclusive range end. Requires view=delta and a start line.")
    group: str | None = Field(default=None, min_length=1, description="Optional exact functional group instance filter (metric='functional' only).")
    item: str | None = Field(default=None, min_length=1, description="Optional exact functional point or cross name filter (metric='functional' only).")
    only_unmet: bool = Field(default=True, description="For metric='functional', return only unmet groups/items and unhit, unattributed or illegal-hit bins; set false to inspect all items and bins.")
    offset: int = Field(default=0, ge=0, description="Offset into the selected rows.")
    limit: int = Field(default=50, ge=1, le=200, description="Maximum rows to return.")
    run: str | None = Field(default=None, min_length=1, description="For view=delta, provide a targeted results/<run-id> for current inputs. Other views also accept full_run or comparison_run from UTProject runs as a comparison baseline. Omit to read an applicable full.")

    @model_validator(mode="after")
    def validate_range(self):
        """Restrict view and filter parameters to their matching coverage metric."""
        if self.metric == "functional":
            if self.view == "delta":
                raise ValueError("view='delta' is only supported for native Verilator metrics")
            if any(value is not None for value in (self.build, self.source, self.line, self.end_line)):
                raise ValueError("build, source, line and end_line apply only to native coverage metrics")
            return self
        if self.view == "bins":
            raise ValueError("view='bins' is only supported for metric='functional'")
        if self.group is not None or self.item is not None or not self.only_unmet:
            raise ValueError("group, item and only_unmet=false apply only to metric='functional'")
        if self.end_line is not None and (self.view != "delta" or self.line is None or self.end_line < self.line):
            raise ValueError("end_line requires view=delta and must be at or after line")
        return self


class CoverageInfo(UCTool):
    """Inspect recorded simulator counters, functional coverage reports, and line-gap reviews."""

    name: str = "CoverageInfo"
    budget_category: str = Field(default="inspect", exclude=True)
    description: str = ("Read recorded line/branch/toggle coverage or functional coverage (metric='functional', "
                        "view='groups'|'points'|'bins', group/item/only_unmet filters). Functional covered requires "
                        "a current full, met goals and all mandatory CK/Hazard hits from functional tests, independent of page filters. "
                        "Verilator supports targeted delta comparisons; VCS reports cumulative metrics. "
                        "Supports exact build/source/line filters.")
    args_schema: type[BaseModel] = CoverageArgs
    workspace: str
    project: str
    dut: str
    cfg: Any
    _index_cache: tuple | None = PrivateAttr(default=None)
    _data_cache: tuple | None = PrivateAttr(default=None)
    _delta_cache: tuple | None = PrivateAttr(default=None)
    _functional_cache: tuple | None = PrivateAttr(default=None)

    def _run(self, metric="line", offset=0, limit=50, run_manager=None, view="points", build=None, source=None,
             line=None, run=None, end_line=None, group=None, item=None, only_unmet=True):
        """Return bounded native metrics or functional coverage summaries from the selected run."""
        try:
            args = CoverageArgs(metric=metric, offset=offset, limit=limit, view=view, build=build, source=source,
                                line=line, run=run, end_line=end_line, group=group, item=item, only_unmet=only_unmet)
            thresholds = configured_thresholds(self.cfg)
            required = self.cfg.get_value('runtime_options.ut_line_coverage', None) if self.cfg else None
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
                key = (base["record"]["run"], target["record"]["run"], tuple(revisions.items()),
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
                                             thresholds=thresholds, gains=gains, line_coverage_required=required)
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
                    next_action = "The projected target accounts for reviewed optional zeros. Use the current full run for the final verdict."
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
            if args.metric == "functional":
                artifact = functional_artifact(self.workspace, self.project, self.dut, checked)
                snapshot = None
                if artifact:
                    path, relative, revision, nodes = artifact
                    fn_key = (record['run'], str(path.resolve()), revision, nodes)
                    cached_fn = self._functional_cache
                    if cached_fn is None or cached_fn[0] != fn_key:
                        cached_fn = (fn_key, load_functional_snapshot(path, revision, nodes))
                        self._functional_cache = cached_fn
                    elif file_revision(path) != revision:
                        raise ValueError('Coverage artifact changed while reading; retry CoverageInfo')
                    snapshot = cached_fn[1]
                # Cache measurements only. Filters and historical/partial runs cannot grant full-plan credit.
                declared = checked['manifest'].get('functional_groups')
                if args.run is not None and record['full_selection'] and not comparison:
                    published = read_run_state(self.workspace, self.project, self.dut)['full']
                    comparison = not published or published['run'] != record['run'] or published['order'] != record['order']
                if comparison or not record['full_selection']:
                    verdict = {'state': 'comparison_only' if comparison else 'partial_selection', 'covered': False}
                else:
                    try:
                        scope = verification_scope(self.workspace, self.dut, self.project)
                    except (ValueError, OSError, KeyError, TypeError, yaml.YAMLError) as error:
                        verdict = {'state': 'unverified_plan' if snapshot else 'missing_report', 'covered': False,
                                   'plan_error': str(error)[:600],
                                   'next_action': '按 guide_doc/ut_contracts.md 核对设计规格、场景与矩阵后重新查询。'}
                    else:
                        verdict = functional_verdict(snapshot, declared, scope)
                page = functional_page(
                    snapshot or {'groups': [], 'items': [], 'coverage': None},
                    view=args.view,
                    verdict=verdict,
                    manifest_groups=declared,
                    group=args.group,
                    item=args.item,
                    only_unmet=args.only_unmet,
                    offset=args.offset,
                    limit=args.limit,
                )
                result = {"ok": True, "run": record["run"], **({'artifact': relative} if artifact else {}),
                          "full_selection": record["full_selection"], "explicit_archive": args.run is not None,
                          "metric": "functional", "view": args.view, **page}
                if comparison:
                    result["comparison_baseline"] = True
                return result
            artifacts = native_artifacts(self.workspace, self.project, self.dut, checked)
            revisions = native_revisions(self.workspace, self.project, checked, artifacts)
            key = (record["run"], tuple(revisions.items()))
            cached = self._index_cache
            if cached is None or cached[0] != key:
                cached = (key, coverage_index(self.workspace, self.project, self.dut, checked, artifacts=artifacts))
                self._data_cache = None
            review_path = local_path(self.workspace, f"{self.project}/docs/reviews/{self.dut}-stage-evidence.md")
            review_rev = file_revision(review_path) if review_path.is_file() else None
            thresholds_key = thresholds if thresholds == "default" else tuple(sorted((thresholds or {}).items()))
            data_key = (key, review_rev, thresholds_key, required)
            cached_data = self._data_cache
            if cached_data is not None and cached_data[0] == data_key:
                # Re-check cited source validity on cache hit without re-parsing large YAML reviews.
                src_check = cached_data[2]
                if src_check is None or (src_check[0].is_file() and file_revision(src_check[0]) == src_check[1]):
                    data = cached_data[1]
                else:
                    cached_data = None
            else:
                cached_data = None
            if cached_data is None:
                data = coverage_data(self.workspace, self.project, self.dut, checked, directory=None, index=cached[1],
                                     thresholds=thresholds, line_coverage_required=required)
                src_check = None
                if review_rev is not None and data.get("review", {}).get("state") in {"complete", "gaps"}:
                    try:
                        from ..workspace.specifications import read_spec
                        from ..simulation.native_coverage import _cached_read_review_spec
                        from ..workspace.paths import review_source
                        doc = _cached_read_review_spec(review_path, self.dut, read_spec)
                        ref = doc.get("reviews", {}).get("line_coverage", {}).get("source")
                        src_path = review_source(self.workspace, review_path, ref)
                        src_check = (src_path, file_revision(src_path))
                    except (ValueError, KeyError, TypeError, OSError):
                        src_check = None
                if (data.get("review", {}).get("state") in {"complete", "gaps", "missing", "not_required"}
                        and (file_revision(review_path) if review_path.is_file() else None) == review_rev):
                    self._data_cache = (data_key, data, src_check)
            if args.view == "groups":
                page = directory_page(cached[1][1], (args.metric, filters, args.offset, args.limit))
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
                                  for name in NATIVE_METRICS},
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
