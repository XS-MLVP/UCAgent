"""Inspect native counters and reconcile exact or compact zero-point reviews."""

from collections import Counter
from pathlib import Path
import re
import reprlib

from .paths import cached_digest, file_revision, local_path, review_source


NATIVE_METRICS = ("line", "branch", "toggle")
DEFAULT_NATIVE_THRESHOLDS = {"line": 99, "branch": 99, "toggle": 90}
_DIAGNOSTIC_REPR = reprlib.Repr()
_DIAGNOSTIC_REPR.maxlevel = 1


def configured_thresholds(cfg):
    """Read the default native coverage policy or explicit project percentages."""
    runtime = cfg.get_value("runtime_options", None) if cfg is not None else None
    if runtime is None:
        return {}
    option = "runtime_options.ut_native_coverage_thresholds"
    value = runtime.get_value("ut_native_coverage_thresholds", None)
    if value == "default":
        return value if runtime.get_value("ut_line_coverage", True) else {}
    if hasattr(value, "as_dict"):
        value = value.as_dict()
    if value is None:
        return {}
    if not isinstance(value, dict) or set(value) - set(NATIVE_METRICS):
        raise ValueError(f"{option} must be default, null or a mapping from line, branch or toggle to percentages in [0, 100]")
    for metric, threshold in value.items():
        if type(threshold) not in (int, float) or not 0 <= threshold <= 100:
            raise ValueError(f"{option}.{metric} must be a number in [0, 100]")
    if value and not runtime.get_value("ut_line_coverage", True):
        raise ValueError(f"{option} requires runtime_options.ut_line_coverage: true")
    return value


def _coverage_targets(counters, thresholds, gained, justified, optional):
    """Calculate policy coverage while leaving the reported native counts intact."""
    targets = {}
    for metric in NATIVE_METRICS:
        found = counters[metric]["found"]
        eligible = found - justified[metric]
        hit = counters[metric]["hit"] + gained[metric]
        effective = hit * 100 / eligible if eligible else None
        threshold = thresholds.get(metric)
        if not found:
            state = "not_collected"
        elif not eligible:
            state = "not_applicable"
        elif threshold is None:
            state = "not_configured"
        else:
            state = "met" if effective >= threshold else "below_threshold"
        targets[metric] = {"threshold": threshold, "state": state, "effective_coverage": effective,
                           "eligible_points": eligible, "justified_points": justified[metric],
                           "optional_points": optional[metric]}
    return targets


def _preview(value):
    """Bound diagnostic identities without changing any value used for exact matching."""
    if isinstance(value, str):
        return value if len(value) <= 160 else value[:160] + f"... ({len(value)} chars)"
    return _DIAGNOSTIC_REPR.repr(value)[:160]


def _unreviewed(locations, reviewed):
    """Count remaining zero points with at most four exact location examples per metric."""
    counts = dict.fromkeys(("line", "branch", "toggle"), 0)
    examples, sampled = [], dict.fromkeys(counts, 0)
    for position, points in locations.items():
        metric, build, source, line = position
        remaining = len(points) - len(reviewed.get(position, ()))
        counts[metric] += remaining
        if remaining and sampled[metric] < 4:
            examples.append({"metric": metric, "build": _preview(build), "source": _preview(source),
                             "line": line, "zero_points": remaining})
            sampled[metric] += 1
    return {"unreviewed_total": sum(counts.values()), "unreviewed_by_metric": counts,
            "unreviewed": examples}


def native_artifacts(workspace, project, dut, checked):
    """Select this DUT's native DAT files and the LCOV files from the same builds."""
    from .layout import project_layout

    if checked["record"]["dut"] != dut:
        raise ValueError("Current run belongs to another DUT")
    expected = "DUT" + project_layout(workspace, dut, project)["export_name"]
    artifacts = checked["manifest"].get("artifacts", [])
    builds = {Path(row["path"]).parent: row for row in artifacts
              if row["kind"] == "native" and row["build"]["name"] == expected}
    lcov = {parent: [] for parent in builds}
    for row in artifacts:
        if row["kind"] == "lcov" and (parent := Path(row["path"]).parent) in lcov:
            lcov[parent].append(row)
    return builds, lcov


def coverage_artifact_revision(run, artifact, record=None):
    """Bind a coverage file to its run, using Toffee's digest if its recorded version differs."""
    path = Path(artifact["path"])
    if (".." in path.parts or not path.is_relative_to(run)
            or not path.resolve().is_relative_to(run.resolve())):
        raise ValueError(f"Coverage artifact is outside its run: {path}")
    relative = path.relative_to(run).as_posix()
    revision = file_revision(path)
    if artifact.get("size", revision[2]) != revision[2]:
        raise ValueError(f"Coverage artifact changed: {relative}")
    if record is not None:
        expected = artifact["sha256"]
        recorded = record.get("coverage_revisions", {}).get(relative)
        if (record["files"].get(relative, expected) != expected
                or recorded != list(revision) and cached_digest(path, revision) != expected):
            raise ValueError(f"Coverage artifact changed: {relative}")
    return path, relative, revision


def native_revisions(workspace, project, checked, artifacts):
    """Validate the file versions behind a cached native coverage view."""
    builds, lcov = artifacts
    record = checked["record"]
    root = local_path(workspace, project, allow_root=True).resolve()
    run = local_path(root, record["run"])
    revisions = {}
    for parent, artifact in builds.items():
        for row in (artifact, *lcov[parent]):
            path, _, revision = coverage_artifact_revision(run, row, record)
            revisions[path] = revision
    return revisions


def native_points(workspace, project, dut, checked, *, artifacts=None):
    """Read raw native counters without relying on an editable coverage review."""
    if artifacts is None:
        artifacts = native_artifacts(workspace, project, dut, checked)
    builds, lcov = artifacts
    revisions = native_revisions(workspace, project, checked, artifacts)
    points = {metric: [] for metric in ("line", "branch", "toggle")}
    paths = []
    for parent, artifact in builds.items():
        path = Path(artifact["path"])
        paths.append(str(path))
        # LCOV supplies physical lines; DAT retains branch/toggle points that
        # must never be reinterpreted as physical line hits.
        with path.open("rb") as stream:
            if stream.readline() != b"# SystemC::Coverage-3\n":
                raise ValueError(f"Invalid native coverage header: {path}")
            seen = set()
            for raw in stream:
                match = re.fullmatch(rb"C '(.*)' ([0-9]+)\n?", raw)
                if match is None or match[1] in seen:
                    raise ValueError(f"Malformed or duplicated native coverage point: {path}")
                seen.add(match[1])
                fields = dict(part.split(b"\x02", 1) for part in match[1].split(b"\x01") if b"\x02" in part)
                page = fields.get(b"page", b"").decode()
                metric = next((name for name in ("branch", "toggle") if page.startswith("v_" + name)), None)
                if metric:
                    points[metric].append({"build": artifact["build"]["build_id"],
                        "source": fields.get(b"f", b"").decode(), "line": int(fields.get(b"l", b"0")),
                        "point": match[1].decode(), "count": int(match[2])})
        del seen
        counts = {}
        for row in lcov[parent]:
            paths.append(row["path"])
            source = None
            for raw in Path(row["path"]).read_text().splitlines():
                if raw.startswith("SF:"):
                    source = raw[3:]
                    if not source:
                        raise ValueError("LCOV has an empty source path")
                elif raw.startswith("DA:"):
                    fields = raw[3:].split(",")
                    if source is None or len(fields) < 2:
                        raise ValueError("LCOV line count has no source or count")
                    line, count = int(fields[0]), int(fields[1])
                    if line < 1 or count < 0:
                        raise ValueError("LCOV line numbers must be positive and counts nonnegative")
                    counts[source, line] = counts.get((source, line), 0) + count
                elif raw == "end_of_record":
                    source = None
        points["line"].extend({"build": artifact["build"]["build_id"], "source": source,
                               "line": line, "count": count} for (source, line), count in sorted(counts.items()))
    if any(file_revision(path) != revision for path, revision in revisions.items()):
        raise ValueError("Native coverage changed while reading; retry the check")
    return points, paths, builds


def coverage_index(workspace, project, dut, checked, *, artifacts=None, native=None):
    """Index immutable raw counters separately from the editable zero-point dispositions."""
    points, paths, builds = (native_points(workspace, project, dut, checked, artifacts=artifacts)
                             if native is None else native)
    result = {"artifacts": paths, "builds": len(builds)}
    locations = {}
    for metric, rows in points.items():
        found, hit = len(rows), sum(row["count"] > 0 for row in rows)
        result[metric] = {"state": "collected" if found else "not_collected", "found": found, "hit": hit,
                          "coverage": hit * 100.0 / found if found else None,
                          "uncovered": [row for row in rows if not row["count"]]}
        for row in result[metric]["uncovered"]:
            position = (metric, row["build"], row["source"], row["line"])
            identities = locations.setdefault(position, set())
            point = row.get("point")
            if point in identities:
                raise ValueError(f"Duplicated native zero-point identity: {position}")
            identities.add(point)
    return result, locations, {artifact["build"]["build_id"] for artifact in builds.values()}


def coverage_data(workspace, project, dut, checked, *, directory=None, index=None, thresholds=None, gains=()):
    """Audit real counters and exact dispositions; gains are only for delta planning."""
    counters, locations, build_ids = coverage_index(workspace, project, dut, checked) if index is None else index
    result = counters.copy()
    if thresholds == "default":
        # Branch and toggle can be absent on a build without those counters.
        thresholds = {metric: goal for metric, goal in DEFAULT_NATIVE_THRESHOLDS.items()
                      if metric == "line" or counters[metric]["state"] == "collected"}
    else:
        thresholds = thresholds or {}
    observed_gains, gained = {}, Counter()
    for metric, build, source, line, point in gains:
        position = (metric, build, source, line)
        if point not in locations.get(position, ()):
            raise ValueError("A projected native hit must match an actual full-baseline zero")
        observed_gains.setdefault(position, set()).add(point)
    for position, points in observed_gains.items():
        gained[position[0]] += len(points)
    justified, optional = Counter(), Counter()
    result["targets"] = _coverage_targets(counters, thresholds, gained, justified, optional)
    reviewed = {}
    if directory is not None:
        # Audit indexes cover every metric; only this requested projection is sorted.
        metric, filters, offset, limit = directory
        positions = sorted(position for position in locations if position[0] == metric
            and ("build" not in filters or position[1] == filters["build"])
            and ("source" not in filters or position[2] == filters["source"])
            and ("line" not in filters or position[3] == filters["line"]))
        page = {"groups_total": len(positions), "uncovered_total": sum(len(locations[pos]) for pos in positions),
                "next_offset": offset + limit if offset + limit < len(positions) else None, "groups": []}
        for position in positions[offset:offset + limit]:
            metric, build, source, line = position
            selector = {"metric": metric, "build": build, "source": source, "line": line}
            if metric != "line":
                selector["group"] = {"scope": "source-line"}
            page["groups"].append({"metric": metric, "build": build, "source": source, "line": line,
                "zero_points": len(locations[position]), "selector": selector if source and line > 0 else None})
        result["directory"] = page
    result["review"] = {"state": "missing", "gaps": [], "tolerated": [], "issue_kind": "review_missing",
                        "error": "Record a line_coverage review for this run"}
    review_path = local_path(workspace, (Path(project) / f"docs/reviews/{dut}-stage-evidence.md").as_posix())
    if not review_path.is_file():
        result["review"].update(_unreviewed(locations, reviewed))
        return result
    from .audit import read_spec
    issue_kind, location = "review_invalid", None
    try:
        entry = read_spec(review_path, "stage_evidence", dut).get("reviews", {}).get("line_coverage")
        if not isinstance(entry, dict) or entry.get("run") != checked["record"]["run"]:
            issue_kind = "review_stale" if isinstance(entry, dict) else "review_missing"
            raise ValueError("line_coverage review must identify the exact current run")
        if set(entry) - {"run", "source", "observation", "next_action", "uncovered"}:
            raise ValueError("line_coverage uses run, source, observation, next_action and uncovered")
        for key in ("observation", "next_action"):
            if not isinstance(entry.get(key), str) or not entry[key].strip():
                raise ValueError(f"line_coverage review needs {key}")
        review_source(workspace, review_path, entry.get("source"))
        if result["line"]["state"] != "collected":
            raise ValueError("No current signed native LCOV physical line counts; do not claim full coverage")
        dispositions = entry.get("uncovered")
        if not isinstance(dispositions, list):
            raise ValueError("Review every collected metric's zero points in uncovered")
        if len(build_ids) != result["builds"]:
            raise ValueError("Native coverage builds need distinct build IDs for review")
        open_rows = []
        for row in dispositions:
            if not isinstance(row, dict):
                raise ValueError("Each zero-point disposition must be a selector mapping")
            metric, source, line = row.get("metric", "line"), row.get("source"), row.get("line")
            build = row.get("build", next(iter(build_ids)) if len(build_ids) == 1 else None)
            label = f"metric={_preview(metric)} build={_preview(build)} source={_preview(source)} line={_preview(line)}"
            if "point" in row:
                label += f" point={_preview(row['point'])!r}"
            if (not isinstance(row.get("status"), str) or row["status"] not in {"gap", "justified", "optional"} or not isinstance(row.get("reason"), str)
                    or not row["reason"].strip()):
                raise ValueError(f"Each zero-point disposition needs gap, justified or optional and an independent reason: {label}")
            if set(row) - {"metric", "build", "source", "line", "point", "group", "status", "reason", "count"}:
                raise ValueError(f"Unknown zero-point selector fields: {label}")
            if (not isinstance(metric, str) or metric not in ("line", "branch", "toggle")
                    or not isinstance(source, str) or not source
                    or type(line) is not int or line < 0):
                raise ValueError(f"Invalid zero-point location: {label}")
            if len(build_ids) > 1 and "build" not in row:
                raise ValueError(f"Multiple native builds require an explicit build on each selector: {label}; "
                                 f"available={[_preview(value) for value in sorted(build_ids)[:8]]}")
            if not isinstance(build, str) or not build or build not in build_ids:
                raise ValueError(f"Unknown native build in zero-point selector: {label}")
            if "count" in row and (type(row["count"]) is not int or row["count"] != 0):
                raise ValueError(f"A zero-point selector cannot change the native count: {label}")
            position = (metric, build, source, line)
            identities = locations.get(position, ())
            covered = observed_gains.get(position, ())
            if "group" in row:
                if (metric == "line" or line < 1 or row["group"] != {"scope": "source-line"}
                        or "point" in row):
                    raise ValueError(f"Group requires branch/toggle, positive source line, scope=source-line and no point: {label}")
                matched = len(identities)
                if position in reviewed:
                    raise ValueError(f"Overlapping or duplicate zero-point review: {label}")
                if matched:
                    reviewed[position] = identities
                unhit = matched - len(covered)
            else:
                point = row.get("point")
                if (metric == "line" and point is not None or metric != "line"
                        and (not isinstance(point, str) or not point)):
                    raise ValueError(f"Use an exact native point for branch/toggle or an explicit group: {label}")
                matched = int(point in identities)
                unhit = matched - int(point in covered)
                if matched:
                    seen = reviewed.setdefault(position, set())
                    if point in seen:
                        raise ValueError(f"Overlapping or duplicate zero-point review: {label}")
                    seen.add(point)
            if not matched:
                issue_kind, location = "selector_mismatch", label
                raise ValueError(f"Selector matches no actual zero points: {label}")
            if row["status"] == "justified":
                justified[metric] += unhit
            elif unhit:
                open_rows.append(({**row, "metric": metric, "build": build}, unhit))
                if row["status"] == "optional":
                    optional[metric] += unhit
        remaining = _unreviewed(locations, reviewed)
        if remaining["unreviewed_total"]:
            issue_kind = "review_incomplete"
            raise ValueError(f"Unreviewed native zero points: {remaining['unreviewed_total']}; "
                             f"by metric={remaining['unreviewed_by_metric']}; locations={remaining['unreviewed']}")
        targets = _coverage_targets(counters, thresholds, gained, justified, optional)
        result["targets"] = targets
        gaps, tolerated, gap_points = [], [], 0
        for row, count in open_rows:
            if row["status"] == "optional" and targets[row["metric"]]["state"] == "met":
                tolerated.append(row)
            else:
                gaps.append(row)
                gap_points += count
        missing_metrics = [metric for metric in thresholds if targets[metric]["state"] == "not_collected"]
        result["review"] = {"state": "gaps" if gaps or missing_metrics else "complete", "gaps": gaps,
                             "tolerated": tolerated, "gap_points": gap_points, **remaining}
        if missing_metrics:
            result["review"].update(issue_kind="coverage_metric_not_collected",
                                    error=f"Configured native coverage not collected: {', '.join(missing_metrics)}")
        elif gaps:
            first = gaps[0]
            result["review"]["issue_kind"] = "coverage_gaps"
            result["review"]["location"] = f"{_preview(first.get('metric'))}:{_preview(first.get('source'))}:{_preview(first.get('line'))}"
            result["review"]["error"] = (f"Native coverage review has {len(gaps)} gap dispositions ({gap_points} zero points); "
                f"metric={_preview(first.get('metric', 'line'))} build={_preview(first.get('build'))} "
                f"source={_preview(first.get('source'))} line={_preview(first.get('line'))}")
    except (ValueError, KeyError, TypeError, OSError) as error:
        result["review"] = {"state": "invalid", "gaps": [], "tolerated": [], "issue_kind": issue_kind,
                            "error": str(error)[:1800], **_unreviewed(locations, reviewed)}
        if location:
            result["review"]["location"] = location
    return result
