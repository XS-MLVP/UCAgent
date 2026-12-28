"""Compare the baseline's coverage scope with targeted execution."""

from heapq import nsmallest

from .native_coverage import coverage_data, coverage_index, native_points
from ..workspace.paths import local_path
from .pytest_runner import RunCoveragePreflight, archived_run
from .run_state import read_run_state


def _identity(metric, row):
    """Keep the build and exact native slot in comparisons."""
    return metric, row["build"], row["source"], row["line"], row.get("point")


def point_selector(key):
    """Return an exact selector suitable for another coverage query or batch."""
    metric, build, source, line, point = key
    selector = {"metric": metric, "build": build, "source": source, "line": line}
    if point is not None:
        selector["point"] = point
    return selector


def _counts(native, include):
    """Index exact points in the requested range and reject ambiguous counters."""
    if any(row["build"].get("simulator") == "vcs" for row in native[2].values()):
        raise RunCoveragePreflight("VCS exports cumulative coverage, not exact hit counters; use a new full run to recheck coverage")
    counts = {}
    for metric, rows in native[0].items():
        for row in rows:
            key = _identity(metric, row)
            if include(key):
                if key in counts:
                    raise RunCoveragePreflight("Duplicate native point in the comparison scope")
                counts[key] = row["count"]
    return counts, set(native[2])


def compare_native_counts(workspace, project, dut, base, target, include):
    """Read recorded counts in the requested scope, retaining absence as missing evidence."""
    if not base["record"]["full_selection"] or target["record"]["full_selection"]:
        raise RunCoveragePreflight("Compare the published full with a targeted run")
    if base["record"]["seed"] != target["record"]["seed"]:
        raise RunCoveragePreflight("Targeted and full evidence must use the same seed")
    new, new_builds = _counts(native_points(workspace, project, dut, target), include)
    baseline = native_points(workspace, project, dut, base)
    old, old_builds = _counts(baseline, include)
    if not old_builds or old_builds != new_builds:
        raise RunCoveragePreflight("Targeted and full evidence must use the same native builds")
    return old, new, baseline


def unhit_dispositions(review, zeros):
    """Match blocking and tolerated zeros using only a validated baseline review."""
    if review["state"] not in {"complete", "gaps"}:
        return zeros, set()
    dispositions = {}
    for status in ("gaps", "tolerated"):
        rows = review[status]
        exact = {_identity(row["metric"], row) for row in rows if "group" not in row}
        groups = {_identity(row["metric"], row)[:4] for row in rows if "group" in row}
        dispositions[status] = {key for key in zeros if key in exact or key[:4] in groups} if rows else set()
    return dispositions["gaps"], dispositions["tolerated"]


def check_coverage_batch(workspace, project, dut, seed, batch, sources, thresholds=None):
    """Validate explicit comparison claims and report remaining work without gating execution."""
    state = read_run_state(workspace, project, dut)
    full = state["full"]
    if full is None or full["run"] != batch.baseline:
        current = f" {full['run']}" if full else ""
        raise RunCoveragePreflight(f"Use the current published full{current} as the coverage baseline")
    base = archived_run(workspace, project, batch.baseline, current=False, historical=True)
    before = base["record"]
    if before["dut"] != dut or not before["full_selection"] or before["seed"] != seed or not before["line_coverage_required"]:
        raise RunCoveragePreflight("The baseline must be a native full selection for this DUT and seed")
    target = archived_run(workspace, project, batch.targeted)
    trial = target["record"]
    if (trial["dut"] != dut or trial["full_selection"] or trial["seed"] != seed
            or not trial["line_coverage_required"]):
        raise RunCoveragePreflight("Use a targeted native run for the current DUT, inputs and seed")
    if trial["source_after"] != sources:
        raise RunCoveragePreflight("The declared targeted run is stale for the current inputs")

    cases = target["cases"]["cases"]
    selection = trial["selection"]
    if (selection["keyword"] or selection["markers"] or not cases
            or set(selection["targets"]) != set(cases) or any("::" not in node for node in cases)
            or not any(not row["selftest"] and row["native_duts"] for row in cases.values())):
        raise RunCoveragePreflight("Select the impacted exact pytest nodeids, including a real DUT case")
    outcomes = {row["status"] for row in cases.values()}
    if outcomes - {"PASS", "FAIL"}:
        raise RunCoveragePreflight("Verify the exact targeted outcomes before requesting a full")
    if any(state['delta'].get(f'{seed}:{node}', {}).get('run') != batch.targeted for node in cases):
        raise RunCoveragePreflight("The declared targeted coverage is no longer the published delta for its nodes")

    hits = [_identity(row.metric, row.model_dump()) for row in batch.expect_hits]
    keep = [_identity(row.metric, row.model_dump()) for row in batch.retain_hits]
    deferred = {_identity(row.metric, row.model_dump()): row for row in batch.deferred}
    requested = set(hits + keep)
    if (len(requested) != len(hits) + len(keep) or len(deferred) != len(batch.deferred)
            or requested.intersection(deferred)):
        raise RunCoveragePreflight("Expected, retained and deferred native points must be distinct")
    ranges = {}
    for row in batch.scope:
        ranges.setdefault((row.build, row.source), []).append((row.line, row.end_line))
    sources_in_scope = {key[1:3] for key in hits}

    def in_scope(key):
        """Check all collected metrics at the relevant physical locations."""
        source = key[1:3]
        if not ranges:
            return source in sources_in_scope
        return any(first <= key[3] <= last for first, last in ranges.get(source, ()))

    if not all(in_scope(key) for key in hits):
        raise RunCoveragePreflight("Every expect_hits point must fall within the declared coverage scope")
    old, new, baseline = compare_native_counts(workspace, project, dut, base, target,
                                               lambda key: key in requested or in_scope(key))
    if ranges:
        lines_by_source = {}
        for _, build, source, line, _ in old:
            lines_by_source.setdefault((build, source), set()).add(line)
        for row in batch.scope:
            if not any(row.line <= line <= row.end_line for line in lines_by_source.get((row.build, row.source), ())):
                raise RunCoveragePreflight(f"Coverage scope has no baseline counters at {row.source}:{row.line}-{row.end_line} (build {row.build})")
    for index, key in enumerate(hits):
        if old.get(key) != 0 or not new.get(key, 0):
            raise RunCoveragePreflight(f"expect_hits[{index}] must be an exact baseline zero with a nonzero targeted count at {key[2]}:{key[3]}")
    for index, key in enumerate(keep):
        if not old.get(key, 0) or not new.get(key, 0):
            raise RunCoveragePreflight(f"retain_hits[{index}] must be nonzero in both runs at {key[2]}:{key[3]}")
    pending = {key for key, count in old.items() if count == 0 and in_scope(key) and not new.get(key, 0)}
    for key, row in deferred.items():
        if key not in pending:
            raise RunCoveragePreflight(f"A deferred point must be a still-unhit baseline zero within this batch at {key[2]}:{key[3]}")
        if not local_path(workspace, row.evidence.split("#", 1)[0]).is_file() or not row.reason.strip():
            raise RunCoveragePreflight(f"Explain the deferral and cite its existing evidence at {key[2]}:{key[3]}")
    pending.difference_update(deferred)
    index = coverage_index(workspace, project, dut, base, native=baseline)
    gains = {key for key, count in old.items() if count == 0 and in_scope(key) and new.get(key, 0)}
    coverage = coverage_data(workspace, project, dut, base, index=index, thresholds=thresholds, gains=gains)
    pending, _ = unhit_dispositions(coverage["review"], pending)
    unmet = {metric: target for metric, target in coverage["targets"].items()
             if target["threshold"] is not None and target["state"] in {"not_collected", "below_threshold"}}
    return state, {"baseline": batch.baseline, "targeted": batch.targeted,
                   "pending_coverage": [point_selector(key) for key in nsmallest(20, pending)],
                   "pending_coverage_total": len(pending), "deferred_total": len(deferred),
                   "unmet_coverage_targets": unmet, "review_state": coverage["review"]["state"]}
