"""Inspect native counters and reconcile exact or compact zero-point reviews."""

from collections import Counter, OrderedDict
import json
from pathlib import Path
import re
import reprlib
import threading

from ..workspace.layout import project_layout
from ..workspace.paths import cached_digest, file_revision, local_path, review_source
from .build_receipts import native_build_records, selected_wrapper

_MAX_REVIEW_DOC_CACHE = 4
_REVIEW_DOC_CACHE: OrderedDict[tuple, tuple] = OrderedDict()
_REVIEW_DOC_LOCK = threading.Lock()


def _cached_read_review_spec(review_path, dut, read_spec):
    """Cache parsed stage_evidence YAML keyed by file revision (bounded to prevent memory growth)."""
    resolved = str(review_path.resolve())
    revision = file_revision(review_path)
    key = (resolved, dut, revision)
    with _REVIEW_DOC_LOCK:
        cached = _REVIEW_DOC_CACHE.get(key)
        if cached is not None:
            _REVIEW_DOC_CACHE.move_to_end(key)
            return cached
    document = read_spec(review_path, "stage_evidence", dut)
    if file_revision(review_path) == revision:
        with _REVIEW_DOC_LOCK:
            _REVIEW_DOC_CACHE[key] = document
            _REVIEW_DOC_CACHE.move_to_end(key)
            while len(_REVIEW_DOC_CACHE) > _MAX_REVIEW_DOC_CACHE:
                _REVIEW_DOC_CACHE.popitem(last=False)
    return document


def directory_page(locations, directory):
    """Project only the requested metric/filter directory slice from indexed zero locations."""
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
    return page


NATIVE_METRICS = ("line", "branch", "toggle")
REVISION_ARTIFACT_KINDS = frozenset({"native", "native_summary", "functional"})
COVERAGE_ARTIFACT_KINDS = REVISION_ARTIFACT_KINDS | {"html", "vendor_html", "native_viewers"}
DEFAULT_NATIVE_THRESHOLDS = {"line": 99, "branch": 99, "toggle": 90}
_DIAGNOSTIC_REPR = reprlib.Repr()
_DIAGNOSTIC_REPR.maxlevel = 1
_DAT_RECORD = re.compile(rb"C '(.*)' ([0-9]+)")
_LINE_SPAN = re.compile(rb"([0-9]+)(?:-([0-9]+))?")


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


def collection_issues(counters, thresholds=None):
    """List required native coverage metrics that are absent from a cached run."""
    required = {"line"}
    if thresholds == "default":
        required.update(metric for metric in ("branch", "toggle")
                        if counters[metric]["state"] == "collected")
    elif thresholds:
        required.update(thresholds)
    return [metric for metric in NATIVE_METRICS if metric in required
            and (counters[metric]["state"] != "collected"
                 or metric == "line" and counters["line"].get("missing_builds"))]


def _coverage_targets(counters, thresholds, gained, justified, optional):
    """Calculate policy coverage while leaving the reported native counts intact."""
    targets = {}
    for metric in NATIVE_METRICS:
        row = counters[metric]
        found = row["found"]
        eligible = found - justified[metric]
        hit = row["hit"] + gained[metric]
        missing = not found or bool(row.get("missing_builds"))
        effective = hit * 100 / eligible if eligible and not missing else None
        threshold = thresholds.get(metric)
        if missing:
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
    counts = dict.fromkeys(NATIVE_METRICS, 0)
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
    """Select one native counter dataset per build of the registered DUT."""
    if checked["record"]["dut"] != dut:
        raise ValueError(f"当前运行属于另一个 DUT（回执为 {checked['record']['dut']}，本阶段检查 {dut}），"
                         "不能用它验收本 DUT 的原生覆盖")
    wrapper = selected_wrapper(project_layout(workspace, dut, project))
    builds, paths = {}, set()
    for row in checked["manifest"].get("artifacts", []):
        if row['kind'] != 'native':
            continue
        build = row["build"]["build_id"]
        if row['build']['name'] != wrapper['class'] or wrapper['source'] not in row['build'].get('files', {}):
            continue
        if build in builds and builds[build]['build'] != row['build']:
            raise ValueError(f'Conflicting native coverage artifacts for build {build}')
        path = Path(row["path"])
        if build in builds or path in paths:
            raise ValueError(f"构建 {build} 登记了重复的原生覆盖工件：{path}；"
                             "无法确定该用哪份计数，请先修正 manifest")
        builds[build] = row
        paths.add(path)
    return builds


def coverage_artifact_revision(run, artifact, record=None):
    """Validate the manifest digest on collection and whenever the file version changes."""
    path = Path(artifact["path"])
    if (".." in path.parts or not path.is_relative_to(run)
            or not path.resolve().is_relative_to(run.resolve())):
        raise ValueError(f"原生覆盖工件不在本次运行目录内：{path}；"
                         "运行目录外的文件不能作为本次证据")
    relative = path.relative_to(run).as_posix()
    revision = file_revision(path)
    recorded = record.get("coverage_revisions", {}).get(relative) if record is not None else None
    if (artifact.get("size", revision[2]) != revision[2] or
            (record is not None or artifact["kind"] in REVISION_ARTIFACT_KINDS)
            and recorded != list(revision) and cached_digest(path, revision) != artifact["sha256"]):
        raise ValueError(f"原生覆盖工件与运行记录不一致（大小或摘要已变化）：{relative}；"
                         "请重新取得当前全量，保留旧工件")
    return path, relative, revision


def native_revisions(workspace, project, checked, artifacts):
    """Validate the file versions behind a cached native coverage view."""
    record = checked["record"]
    root = local_path(workspace, project, allow_root=True).resolve()
    run = local_path(root, record["run"])
    revisions = {}
    for artifact in artifacts.values():
        path, _, revision = coverage_artifact_revision(run, artifact, record)
        revisions[path] = revision
    return revisions


def native_points(workspace, project, dut, checked, *, artifacts=None):
    """Project recorded counters to the source locations they identify."""
    builds = native_artifacts(workspace, project, dut, checked) if artifacts is None else artifacts
    revisions = native_revisions(workspace, project, checked, builds)
    points = {metric: [] for metric in NATIVE_METRICS}
    for build, artifact in builds.items():
        path = Path(artifact["path"])
        if artifact["build"].get("simulator") == "vcs":
            evidence = json.loads(path.read_bytes())
            # VCS reports cumulative totals and misses, not counts for hit points.
            # A source location is reviewable only when it identifies one miss.
            locations = Counter((row["file"], row["line"]) for row in evidence["items"] if row["kind"] == "line")
            if len([row for row in evidence["items"] if row["kind"] == "line"]) == evidence["metrics"].get("line", {}).get("uncovered"):
                points["line"].extend({"build": build, "source": source, "line": line, "count": 0}
                                      for (source, line), count in sorted(locations.items()) if source and line > 0 and count == 1)
            continue
        lines = {}
        unmapped = False
        for key, count in _dat_points(path):
            fields = dict(part.split(b"\x02", 1) for part in key.split(b"\x01") if b"\x02" in part)
            native_type = fields.get(b"t") or fields.get(b"page", b"").split(b"/", 1)[0].removeprefix(b"v_")
            metric = native_type.decode("ascii", errors="replace")
            if metric not in NATIVE_METRICS:
                continue
            source = fields.get(b"f", b"").decode()
            line = int(fields.get(b"l") or 0)
            if metric != "line":
                points[metric].append({"build": build, "source": source, "line": line,
                                       "point": key.decode(), "count": count})
            if metric != "toggle":
                if not source or line <= 0:
                    unmapped = True
                    continue
                # As in Coverview, a physical line takes the largest count of
                # its contributing points. Overlapping spans never add hits.
                for start, end in _line_spans(path, line, fields.get(b"S", b"")):
                    for number in range(start, end + 1):
                        location = (source, number)
                        lines[location] = max(lines.get(location, 0), count)
        if not unmapped:
            points["line"].extend({"build": build, "source": source, "line": line, "count": count}
                                  for (source, line), count in sorted(lines.items()))
    if any(file_revision(path) != revision for path, revision in revisions.items()):
        raise ValueError("读取期间原生覆盖工件发生变化；请重试检查，必要时用当前运行重新核对")
    return points, [str(path) for path in revisions], builds


def _dat_points(path):
    """Yield exact Verilator point identities and counts without loading the whole file."""
    with path.open("rb") as stream:
        if stream.readline().rstrip(b"\r\n") != b"# SystemC::Coverage-3":
            raise ValueError(f"原生覆盖文件头无效，不是 SystemC::Coverage-3 格式：{path}")
        seen = set()
        for raw in stream:
            raw = raw.rstrip(b"\r\n")
            if not raw or raw.startswith(b"#"):
                continue
            match = _DAT_RECORD.fullmatch(raw)
            if match is None or (count := int(match[2])) > 2**63 - 1:
                raise ValueError(f"原生覆盖记录无效（格式错误或计数超出范围）：{path}")
            key = match[1]
            if key in seen:
                raise ValueError(f"原生覆盖点重复，无法确定该用哪个计数：{path}")
            seen.add(key)
            yield key, count


def _line_spans(path, anchor, locations):
    """Decode the anchor line and Verilator's additional inclusive source spans."""
    yield anchor, anchor
    for location in filter(None, locations.split(b",")):
        match = _LINE_SPAN.fullmatch(location)
        if match is None:
            raise ValueError(f"原生源码行段无效 {location!r}：{path}")
        start, end = int(match[1]), int(match[2] or match[1])
        if not 0 < start <= end:
            raise ValueError(f"原生源码行段无效 {location!r}：{path}")
        yield start, end


def coverage_index(workspace, project, dut, checked, *, artifacts=None, native=None):
    """Index immutable raw counters separately from the editable zero-point dispositions."""
    points, paths, builds = (native_points(workspace, project, dut, checked, artifacts=artifacts)
                             if native is None else native)
    wrapper = selected_wrapper(project_layout(workspace, dut, project))
    # A build with no coverage inputs has no artifact but remains a line obligation.
    selected_builds = [build for build in native_build_records(checked['manifest'])
                       if build['name'] == wrapper['class'] and wrapper['source'] in build.get('files', {})]
    if len({build['build_id'] for build in selected_builds}) != len(selected_builds):
        raise ValueError('Selected native build index contains duplicate identities')
    required = {build['build_id'] for build in selected_builds}
    result = {"artifacts": paths, "builds": len(required)}
    locations = {}
    vcs = {build: artifact["metrics"] for build, artifact in builds.items() if artifact["build"].get("simulator") == "vcs"}
    for metric, rows in points.items():
        key = "statement" if metric == "line" else metric
        vendor = [metrics[key] for metrics in vcs.values() if metrics.get(key, {}).get("total") is not None]
        vendor_found = sum(row["total"] for row in vendor)
        vendor_hit = sum(row["covered"] for row in vendor)
        located_vendor = sum(row["build"] in vcs for row in rows)
        found = len(rows) - located_vendor + vendor_found
        hit = sum(row["count"] > 0 for row in rows) + vendor_hit
        result[metric] = {"state": "collected" if found else "not_collected", "found": found, "hit": hit,
                          "coverage": hit * 100.0 / found if found else None,
                          "uncovered": [row for row in rows if not row["count"]]}
        if vendor:
            result[metric]["unlocated"] = vendor_found - vendor_hit - located_vendor
        for row in result[metric]["uncovered"]:
            position = (metric, row["build"], row["source"], row["line"])
            identities = locations.setdefault(position, set())
            point = row.get("point")
            if point in identities:
                raise ValueError(f"同一位置出现重复的原生零点身份，无法唯一处置：{position}")
            identities.add(point)
    native_lines = {row["build"] for row in points["line"] if row["build"] not in vcs}
    native_lines.update(build for build, metrics in vcs.items() if metrics.get("statement", {}).get("total"))
    result["line"]["missing_builds"] = sorted(required - native_lines)
    return result, locations, required


def coverage_data(workspace, project, dut, checked, *, directory=None, index=None, thresholds=None, gains=(),
                  review_document=None, line_coverage_required=None):
    """Audit real counters and exact dispositions; gains are only for delta planning."""
    counters, locations, build_ids = coverage_index(workspace, project, dut, checked) if index is None else index
    result = counters.copy()
    if line_coverage_required is None:
        line_coverage_required = checked['record'].get('line_coverage_required', True)
    if not line_coverage_required:
        thresholds = {}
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
            raise ValueError(f"声明的原生新命中必须对应基线里的实际零点（metric={_preview(metric)} "
                             f"build={_preview(build)} source={_preview(source)} line={_preview(line)} "
                             f"point={_preview(point)!r}）；否则不能把它算作新增覆盖")
        observed_gains.setdefault(position, set()).add(point)
    for position, points in observed_gains.items():
        gained[position[0]] += len(points)
    justified, optional = Counter(), Counter()
    result["targets"] = _coverage_targets(counters, thresholds, gained, justified, optional)
    reviewed = {}
    if directory is not None:
        # Audit indexes cover every metric; only this requested projection is sorted.
        result["directory"] = directory_page(locations, directory)
    if not line_coverage_required:
        result['review'] = {'state': 'not_required', 'gaps': [], 'tolerated': []}
        return result
    if checked['record'].get('line_coverage_required') is False:
        result['review'] = {'state': 'missing', 'gaps': [], 'tolerated': [], 'issue_kind': 'run_required',
                            'error': '当前全量没有请求必需的原生行覆盖，请在启用行覆盖后调用 RunToffee()。'}
        return result
    result["review"] = {"state": "missing", "gaps": [], "tolerated": [], "issue_kind": "review_missing",
                        "error": "当前运行还没有 line_coverage 审阅记录；"
                                 "缺少逐零点处置依据，本阶段无法确认哪些未命中仍需补测。"}
    review_path = local_path(workspace, (Path(project) / f"docs/reviews/{dut}-stage-evidence.md").as_posix())
    if review_document is None and not review_path.is_file():
        result["review"].update(_unreviewed(locations, reviewed))
        # A missing review cannot be the primary diagnosis while required counters
        # were never collected; ask for recollection first and keep the rest pending.
        required = collection_issues(counters, thresholds)
        if required:
            result["review"].update(issue_kind="coverage_metric_not_collected",
                                    error=f"配置要求的原生覆盖指标尚未采集：{', '.join(required)}；"
                                          "缺少这些计数就无法核对相应覆盖率，本阶段不能完成。")
        return result
    from ..workspace.specifications import REVIEW_KEYS_WITH_RUN, read_spec
    issue_kind, location = "review_invalid", None
    try:
        document = _cached_read_review_spec(review_path, dut, read_spec) if review_document is None else review_document
        entry = document.get("reviews", {}).get("line_coverage")
        if not isinstance(entry, dict) or entry.get("run") != checked["record"]["run"]:
            issue_kind = "review_stale" if isinstance(entry, dict) else "review_missing"
            raise ValueError(f"line_coverage 审阅没有标明确切的当前运行 run={checked['record']['run']}；"
                             "旧运行的处置不能用于本次覆盖验收")
        if entry.keys() - (REVIEW_KEYS_WITH_RUN | {"uncovered"}):
            raise ValueError("line_coverage 审阅只能使用 run、source、observation、next_action 和 uncovered 字段；"
                             "请删除多余字段并按当前格式重写")
        for key in ("observation", "next_action"):
            if not isinstance(entry.get(key), str) or not entry[key].strip():
                raise ValueError(f"line_coverage 审阅缺少非空的 {key}；"
                                 "没有它无法说明本次处置依据或后续动作")
        review_source(workspace, review_path, entry.get("source"))
        if result["line"]["state"] != "collected" or result["line"]["missing_builds"]:
            issue_kind = "coverage_metric_not_collected"
            raise ValueError("当前运行缺少物理行计数，无法判断哪些源码行未覆盖；"
                             f"缺行数据的构建：{result['line']['missing_builds'][:8]}。请先补齐这些构建的 line 采集再核对审阅")
        dispositions = entry.get("uncovered")
        if not isinstance(dispositions, list):
            raise ValueError("uncovered 必须逐项列出每个已采集指标的零点处置；"
                             "只给部分指标或省略列表都不算完成审阅")
        open_rows = []
        for row in dispositions:
            if not isinstance(row, dict):
                raise ValueError("每个零点处置必须是选择器映射；请在 uncovered 中逐项写 metric/build/source/line")
            metric, source, line = row.get("metric", "line"), row.get("source"), row.get("line")
            build = row.get("build", next(iter(build_ids)) if len(build_ids) == 1 else None)
            label = f"metric={_preview(metric)} build={_preview(build)} source={_preview(source)} line={_preview(line)}"
            if "point" in row:
                label += f" point={_preview(row['point'])!r}"
            if (not isinstance(row.get("status"), str) or row["status"] not in {"gap", "justified", "optional"} or not isinstance(row.get("reason"), str)
                    or not row["reason"].strip()):
                raise ValueError(f"每个零点处置都要写 status（gap、justified 或 optional）和非空的独立 reason：{label}")
            if set(row) - {"metric", "build", "source", "line", "point", "group", "status", "reason", "count"}:
                raise ValueError(f"零点选择器包含未知字段，只能使用 metric、build、source、line、point、group、status、reason、count：{label}")
            if (metric not in NATIVE_METRICS
                    or not isinstance(source, str) or not source
                    or type(line) is not int or line < 0):
                raise ValueError(f"零点位置无效，metric 必须是 line、branch 或 toggle，source 必须是非空字符串，line 必须是非负整数：{label}")
            if len(build_ids) > 1 and "build" not in row:
                raise ValueError(f"存在多个原生构建时，每个选择器都必须写明 build：{label}；"
                                 f"现有构建={[_preview(value) for value in sorted(build_ids)[:8]]}")
            if not isinstance(build, str) or not build or build not in build_ids:
                raise ValueError(f"零点选择器引用了不存在的原生构建，请写当前构建的 build ID：{label}")
            if "count" in row and (type(row["count"]) is not int or row["count"] != 0):
                raise ValueError(f"零点选择器不能改写原生计数，count 只能是 0 或省略：{label}")
            position = (metric, build, source, line)
            identities = locations.get(position, ())
            covered = observed_gains.get(position, ())
            if "group" in row:
                if (metric == "line" or line < 1 or row["group"] != {"scope": "source-line"}
                        or "point" in row):
                    raise ValueError(f"group 只适用于 branch 或 toggle，且要求正数 source line、scope=source-line 且不能写 point：{label}")
                matched = len(identities)
                if position in reviewed:
                    raise ValueError(f"同一个零点被重复或重叠审阅：{label}")
                if matched:
                    reviewed[position] = identities
                unhit = matched - len(covered)
            else:
                point = row.get("point")
                if (metric == "line" and point is not None or metric != "line"
                        and (not isinstance(point, str) or not point)):
                    raise ValueError(f"branch/toggle 必须写精确 point，或使用 group 选择整行零点：{label}")
                matched = int(point in identities)
                unhit = matched - int(point in covered)
                if matched:
                    seen = reviewed.setdefault(position, set())
                    if point in seen:
                        raise ValueError(f"同一个零点被重复或重叠审阅：{label}")
                    seen.add(point)
            if not matched:
                issue_kind, location = "selector_mismatch", label
                raise ValueError(f"选择器对不上任何实际零点，请用 CoverageInfo 核对当前构建的 metric/build/source/line，"
                                 f"不要凭空补造零点：{label}")
            if row["status"] == "justified":
                justified[metric] += unhit
            elif unhit:
                open_rows.append(({**row, "metric": metric, "build": build}, unhit))
                if row["status"] == "optional":
                    optional[metric] += unhit
        remaining = _unreviewed(locations, reviewed)
        if remaining["unreviewed_total"]:
            issue_kind = "review_incomplete"
            raise ValueError(f"还有 {remaining['unreviewed_total']} 个原生零点没有审阅；"
                             f"按 metric={remaining['unreviewed_by_metric']}；"
                             f"locations={remaining['unreviewed']}。未审零点不能省略，否则本阶段无法确认处置完整")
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
        aggregate_gaps = [metric for metric in NATIVE_METRICS if counters[metric].get('unlocated')
                          and targets[metric]['state'] in {'below_threshold', 'not_configured'}]
        result["review"] = {"state": "gaps" if gaps or missing_metrics or aggregate_gaps else "complete", "gaps": gaps,
                             "tolerated": tolerated, "gap_points": gap_points, **remaining}
        if aggregate_gaps:
            result['review']['aggregate_gaps'] = aggregate_gaps
        if missing_metrics:
            result["review"].update(issue_kind="coverage_metric_not_collected",
                                    error=f"配置要求的原生覆盖指标尚未采集：{', '.join(missing_metrics)}；"
                                          "缺计数时不能按阈值验收，请先补齐采集。")
        elif gaps:
            first = gaps[0]
            result["review"]["issue_kind"] = "coverage_gaps"
            result["review"]["location"] = f"{_preview(first.get('metric'))}:{_preview(first.get('source'))}:{_preview(first.get('line'))}"
            result["review"]["error"] = (f"原生覆盖审阅还有 {len(gaps)} 项 gap 处置（{gap_points} 个零点）；"
                f"metric={_preview(first.get('metric', 'line'))} build={_preview(first.get('build'))} "
                 f"source={_preview(first.get('source'))} line={_preview(first.get('line'))}。"
                 "这些必验缺口阻止本阶段完成。")
        elif aggregate_gaps:
            detail = "; ".join(f"{metric} {targets[metric]['effective_coverage']}% < {targets[metric]['threshold']}%"
                               if metric in thresholds else f"{metric}: {counters[metric]['unlocated']} unlocated"
                               for metric in aggregate_gaps)
            result["review"].update(issue_kind="coverage_gaps",
                                    error=f"原生覆盖仍有累计缺口（{detail}）；"
                                          "报告里有汇总计数，但无法逐点定位未命中，请对照模拟器报告核对，"
                                          "不能只改审阅或百分比。")
    except (ValueError, KeyError, TypeError, OSError) as error:
        result["review"] = {"state": "invalid", "gaps": [], "tolerated": [], "issue_kind": issue_kind,
                            "error": str(error)[:1800], **_unreviewed(locations, reviewed)}
        if location:
            result["review"]["location"] = location
    return result
