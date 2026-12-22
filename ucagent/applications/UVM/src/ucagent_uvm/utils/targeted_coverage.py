"""Read URG functional, code and assertion coverage for targeted cases."""

from collections import Counter
from pathlib import Path
import re
from shutil import copyfile
from tempfile import NamedTemporaryFile, TemporaryDirectory

import yaml

from .description import load_description
from .runner import _run_command, _write_json
from .urg_code_points import urg_dut_points


COVERAGE_GAPS_FILE = "coverage_gaps.yaml"

_RUN_NUMBER = re.compile(r"[0-9]+")
_GROUP = re.compile(r"Group\s*:\s+(\S+)")
_POINT = re.compile(r"User Defined Bins for (cp_[a-z][a-z0-9_]*)")
_BIN = re.compile(r"(bin_[a-z][a-z0-9_]*)\s+(\d+)\s+\d+(?:\s+\d+)?")


def run_directory(project: Path, number: object) -> Path:
    if not isinstance(number, str) or _RUN_NUMBER.fullmatch(number) is None:
        raise ValueError("运行编号需要是数字字符串，例如 \"001\"")
    return project / "runs" / number


def planned_bins(testplan: dict) -> list[str]:
    return [
        f"{group['id']}.{point['id']}.{entry['id']}"
        for group in testplan["covergroups"]
        for point in group["coverpoints"]
        for entry in point["bins"]
    ]


def coverage_gaps(coverage: dict) -> dict:
    """Project a baseline report into selectable gaps and collection diagnostics."""
    bins = coverage["bins"]
    code = coverage["code_coverage"]
    localized = {(point["metric"], point["instance"]) for point in code["points"]}
    return {
        "baseline_run": coverage["run"],
        "functional": {
            "status": coverage["coverage_status"],
            "reason": coverage["reason"],
            "gaps": [row for row in bins if row["status"] == "unhit"],
            "missing": [row["id"] for row in bins if row["status"] == "missing"],
        },
        "code_coverage": {
            "status": code["status"],
            "reason": code["reason"],
            "gaps": [row for row in code["points"] if row["status"] in {"unhit", "partial"}],
            "unavailable_metrics": code["unavailable_metrics"],
            "failed_assertions": [row for row in code["points"] if row["status"] == "failed"],
            "summary_only": [
                row for row in code["items"]
                if row["percent"] < 100 and (row["metric"], row["instance"]) not in localized
            ],
        },
    }


def write_yaml(path: Path, content: dict) -> None:
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            yaml.safe_dump(content, stream, allow_unicode=True, sort_keys=False)
            stream.flush()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def _code_gap_locations(rows: list[dict]) -> dict:
    metrics = {}
    for row in rows:
        metric = metrics.setdefault(row["metric"], {"count": 0, "instances": {}})
        metric["count"] += 1
        location = metric["instances"].setdefault(row["instance"], {})
        source = row.get("file")
        line = row.get("line")
        if not source or line is None:
            location["without_line"] = location.get("without_line", 0) + 1
        else:
            location.setdefault("lines", {}).setdefault(source, set()).add(line)

    for metric in metrics.values():
        for location in metric["instances"].values():
            for source, lines in location.get("lines", {}).items():
                location["lines"][source] = sorted(lines)
    return metrics


def coverage_gap_index(gaps: dict) -> dict:
    """List functional gap IDs and aggregate code gaps by source line."""
    functional = gaps["functional"]
    code = gaps["code_coverage"]
    groups = {}
    for status, ids in (
        ("unhit", (row["id"] for row in functional["gaps"])),
        ("missing", functional["missing"]),
    ):
        for ref in ids:
            group = groups.setdefault(ref.split(".", 1)[0], {"unhit": [], "missing": []})
            group[status].append(ref)

    return {
        "baseline_run": gaps["baseline_run"],
        "selectable": len(uncovered_ids(gaps)),
        "functional": {
            "status": functional["status"], "reason": functional["reason"],
            "unhit": len(functional["gaps"]), "missing": len(functional["missing"]),
            "groups": groups,
        },
        "code_coverage": {
            "status": code["status"], "reason": code["reason"],
            "gaps": len(code["gaps"]), "metrics": _code_gap_locations(code["gaps"]),
            "unavailable_metrics": code["unavailable_metrics"],
            "failed_assertions": len(code["failed_assertions"]),
            "summary_only": len(code["summary_only"]),
        },
    }


def load_coverage_gaps(run_dir: Path) -> dict:
    """Read full detail from the coverage report and verify the corresponding index."""
    path = run_dir / COVERAGE_GAPS_FILE
    report = run_dir / "functional_coverage.json"
    if not path.is_file() or not report.is_file():
        raise ValueError(f"请先调用 CheckTargetedBins 生成基线 {run_dir.name} 的 {COVERAGE_GAPS_FILE}")
    coverage = load_description(report)
    gaps = coverage_gaps(coverage)
    if coverage["run"] != run_dir.name or load_description(path) != coverage_gap_index(gaps):
        raise ValueError(f"{path} 与累计覆盖率报告不一致，请重新生成该运行的缺口索引")
    return gaps


def query_coverage_gaps(
    gaps: dict, section: str, *, group: str | None = None,
    metric: str | None = None, instance: str | None = None, file: str | None = None,
    line: int | None = None, target_id: str | None = None, offset: int = 0, limit: int = 20,
) -> dict:
    """Return a bounded page of target details with the original identifiers."""
    functional = gaps["functional"]
    code = gaps["code_coverage"]
    if section in {"functional", "missing"} and any(v is not None for v in (metric, instance, file, line)):
        raise ValueError("功能覆盖查询使用 group 或 target_id 筛选")
    if section not in {"functional", "missing"} and group is not None:
        raise ValueError("group 仅适用于功能覆盖查询")
    if section in {"unavailable", "summary_only"} and (file is not None or line is not None):
        raise ValueError("此类缺口没有源码位置")
    if section == "unavailable" and instance is not None:
        raise ValueError("未采集指标没有实例位置")

    unavailable = [
        {"id": f"unavailable:{name}", "metric": name, "status": "unavailable", "reason": code["reason"]}
        for name in code["unavailable_metrics"]
    ]
    if functional["status"] == "unavailable":
        unavailable.append({
            "id": "unavailable:functional", "metric": "functional",
            "status": "unavailable", "reason": functional["reason"],
        })
    rows = {
        "functional": functional["gaps"],
        "missing": [{"id": ref, "status": "missing"} for ref in functional["missing"]],
        "code": code["gaps"],
        "failed_assertions": code["failed_assertions"],
        "summary_only": [{**row, "id": f"summary_only:{row['id']}"} for row in code["summary_only"]],
        "unavailable": unavailable,
    }[section]
    matching = sorted(
        (
            row for row in rows
            if (group is None or row["id"].split(".", 1)[0] == group)
            and (metric is None or row.get("metric") == metric)
            and (instance is None or row.get("instance") == instance)
            and (file is None or file in {row.get("file"), Path(row.get("file") or "").name})
            and (line is None or row.get("line") == line)
            and (target_id is None or row["id"] == target_id)
        ),
        key=lambda row: row["id"],
    )
    end = offset + limit
    return {
        "run": gaps["baseline_run"], "section": section, "total": len(matching),
        "next_offset": end if end < len(matching) else None, "items": matching[offset:end],
    }


def urg_bin_counts(source: Path, env_name: str) -> dict[str, int]:
    """Read group totals only so instance sections do not double-count hits."""
    prefix = f"{env_name}_env_pkg::{env_name}_coverage::cg_"
    group = point = None
    counts = {}
    with source.open(encoding="utf-8", errors="replace") as stream:
        for raw in stream:
            line = raw.strip()
            if match := _GROUP.fullmatch(line):
                name = match[1]
                group = name.removeprefix(prefix) if name.startswith(prefix) else None
                point = None
            elif line.startswith(("Group Instance", "---")):
                if line.startswith("Group Instance"):
                    group = None
                point = None
            elif match := _POINT.fullmatch(line):
                point = match[1].removeprefix("cp_")
            elif group and point and (match := _BIN.fullmatch(line)):
                ref = f"{group}.{point}.{match[1].removeprefix('bin_')}"
                counts[ref] = int(match[2])
    return counts


_DUT_INSTANCE = "tb_top.dut"
_METRIC_COLUMNS = {"LINE": "line", "COND": "cond", "TOGGLE": "tgl", "FSM": "fsm",
                   "BRANCH": "branch", "ASSERT": "assert"}


def urg_dut_scores(source: Path, *, subtree: bool = False) -> dict[str, dict[str, float]]:
    """Read the selected score scope for every DUT instance in the URG report."""
    section = "Instance's subtree :" if subtree else "Instance :"
    lines = iter(source.read_text(encoding="utf-8", errors="replace").splitlines())
    scores = {}
    instance = None
    for raw in lines:
        line = raw.strip()
        if line.startswith("Module Instance : "):
            name = line.removeprefix("Module Instance : ")
            instance = name if name == _DUT_INSTANCE or name.startswith(_DUT_INSTANCE + ".") else None
            if instance:
                scores[instance] = {}
        elif instance and line == section:
            columns = next((row.split() for row in lines if row.strip()), [])
            if not columns or columns[0] != "SCORE":
                continue
            values = next(lines, "").split()
            for column, value in zip(columns, values):
                metric = _METRIC_COLUMNS.get(column)
                if metric and re.fullmatch(r"\d+(?:\.\d+)?", value):
                    scores[instance][metric] = float(value)
            instance = None
    return scores


def urg_dut_coverage(source: Path) -> list[dict]:
    """Return the individual metrics for each instance's own logic."""
    return [
        {"id": f"{metric}:{instance}", "metric": metric, "instance": instance, "percent": percent}
        for instance, scores in urg_dut_scores(source).items()
        for metric, percent in scores.items()
    ]


def _coverage_databases(run_dir: Path, report: dict) -> set[Path]:
    databases = set()
    for row in report["results"]:
        if row["status"] != "passed":
            continue
        for relative in row.get("coverage_paths", ()):
            path = (run_dir / relative).resolve()
            if path.is_relative_to(run_dir.resolve()) and path.is_dir():
                databases.add(path)
    if databases:
        # Runtime -cm_dir stores test counters. URG also needs the compile-time design database.
        command = report.get("build", {}).get("command") or []
        build = run_dir / "build"
        design = build / "simv.vdb"
        if "-cm_dir" in command:
            index = command.index("-cm_dir") + 1
            if index < len(command):
                design = build / command[index]
        if design.is_dir() and design.resolve().is_relative_to(run_dir.resolve()):
            databases.add(design.resolve())
    return databases


def _extract_coverage(run_dir: Path, databases: set[Path], stem: str, env_name: str) -> tuple[dict, dict]:
    functional = {"status": "unavailable", "reason": "没有可用的通过用例覆盖率数据库", "counts": {}}
    code = {"status": "unavailable", "reason": functional["reason"], "items": [], "points": [],
            "unavailable_metrics": list(_METRIC_COLUMNS.values())}
    if not databases:
        return functional, code

    log = run_dir / f"{stem}.urg.log"
    with TemporaryDirectory(prefix="urg-", dir=run_dir) as scratch:
        output = Path(scratch) / "text"
        command = ["urg", "-dir", *map(str, sorted(databases)), "-format", "text", "-report", str(output)]
        process = _run_command(command, run_dir, log, 120)
        if process["status"] != "passed":
            functional["reason"] = code["reason"] = f"URG {process['status']}，查看 {log.name}"
            return functional, code

        groups = output / "grpinfo.txt"
        if groups.is_file():
            functional = {"status": "available", "reason": None, "counts": urg_bin_counts(groups, env_name)}
        else:
            functional["reason"] = f"URG 未生成 grpinfo.txt，查看 {log.name}"

        modules = output / "modinfo.txt"
        items = urg_dut_coverage(modules) if modules.is_file() else []
        if items:
            detail = f"{stem}.urg.modinfo.txt"
            copyfile(modules, run_dir / detail)
            points = urg_dut_points(modules)
            code = {
                "status": "available", "reason": None, "items": items, "detail": detail,
                "points": points, "point_counts": dict(Counter(row["status"] for row in points)),
            }
        else:
            code["reason"] = f"URG 未报告 {_DUT_INSTANCE} 的代码或断言覆盖率，查看 {log.name}"

    metrics = {row["metric"] for row in code["items"]}
    code["unavailable_metrics"] = [metric for metric in _METRIC_COLUMNS.values() if metric not in metrics]
    return functional, code


def sampling_version(project: Path, snapshot: dict) -> dict:
    """Record environment inputs while allowing new tests and Flat Sequences."""
    bench = snapshot["contracts"][str(project / "testbench.yaml")]
    sweep = {key: value for key, value in bench.items() if key != "tests"}
    vip_specs = {(project / config["spec"]).resolve() for config in bench["env"]["agents"].values()}
    sequence_fills = {
        str((spec.parent / filename).resolve())
        for spec in vip_specs for filename in load_description(spec).get("sequences", {}).values()
    }
    return {
        "testbench": sweep,
        "contracts": {path: value for path, value in snapshot["contracts"].items()
                      if path != str(project / "testbench.yaml")},
        "fills": {
            kind: {path: stamp for path, stamp in fills.items() if path not in sequence_fills}
            for kind, fills in snapshot["fills"].items()
        },
    }


def collect_coverage(
    project: Path, run_dir: Path, refs: list[str], *,
    code_runs: list[str] | None = None, functional_runs: list[str] | None = None,
    previous: dict | None = None, sampling: dict | None = None,
) -> Path:
    """Read the selected compatible databases into one cumulative report."""
    env_name = load_description(project / "testbench.yaml")["name"]
    report = load_description(run_dir / "report.json")
    stem = "functional_coverage"

    def databases(numbers):
        paths = set()
        for number in numbers:
            directory = run_directory(project, number)
            paths.update(_coverage_databases(directory, load_description(directory / "report.json")))
        return paths

    code_runs = [run_dir.name] if code_runs is None else code_runs
    functional_runs = code_runs if functional_runs is None else functional_runs
    functional_db = databases(functional_runs)
    code_db = functional_db if functional_runs == code_runs else databases(code_runs)
    functional, code = _extract_coverage(run_dir, functional_db, stem, env_name)
    if functional_db != code_db:
        _, code = _extract_coverage(run_dir, code_db, stem + ".code", env_name)
    if previous is not None:
        if functional_runs[:len(previous["functional_runs"])] == previous["functional_runs"] and previous["functional_runs"]:
            observed = {row["id"]: row["hits"] for row in previous["bins"] if row["hits"] is not None}
            if observed:
                functional = {"status": "available", "reason": None, "counts": {
                    **functional["counts"],
                    **{key: max(value, functional["counts"].get(key, 0)) for key, value in observed.items()},
                }}
        if code_runs[:len(previous["code_runs"])] == previous["code_runs"] and previous["code_runs"]:
            code = _retain_code_points(code, previous["code_coverage"])
    bins = []
    for ref in refs:
        hits = functional["counts"].get(ref)
        if functional["status"] == "unavailable":
            status = "unavailable"
        elif hits is None:
            status = "missing"
        else:
            status = "hit" if hits > 0 else "unhit"
        bins.append({"id": ref, "status": status, "hits": hits})

    target = run_dir / f"{stem}.json"
    _write_json(target, {
        "run": run_dir.name, "coverage_status": functional["status"], "reason": functional["reason"],
        "run_status": report["status"], "run_report": "report.json", "bins": bins, "code_coverage": code,
        "code_runs": code_runs, "functional_runs": functional_runs, "sampling": sampling,
    })
    return target


def _retain_code_points(current: dict, previous: dict) -> dict:
    """Retain measured results when URG omits points during an otherwise compatible merge."""
    if previous["status"] != "available":
        return current
    if current["status"] == "unavailable":
        return {**previous, "merge_diagnostic": current["reason"]}
    points = {row["id"]: row for row in current["points"]}
    toggle_instances = {row["instance"] for row in points.values() if row["metric"] == "tgl"}
    for old in previous["points"]:
        row = points.get(old["id"])
        # The cumulative URG toggle table defines the current bit identifiers for this instance.
        if row is None and old["metric"] == "tgl" and old["instance"] in toggle_instances:
            continue
        if row is None or (
            all(row[key] == old[key] for key in ("metric", "instance", "file", "line", "detail", "total"))
            and row["status"] != "failed"
            and (old["status"] == "failed" or old["covered"] > row["covered"])
        ):
            points[old["id"]] = old
    merged = list(points.values())
    items = {row["id"]: row for row in current["items"]}
    for old in previous["items"]:
        items.setdefault(old["id"], old)
    return {
        **current, "points": merged, "items": list(items.values()),
        "point_counts": dict(Counter(row["status"] for row in merged)),
        "unavailable_metrics": [metric for metric in current["unavailable_metrics"] if metric in previous["unavailable_metrics"]],
    }


def hit_ids(coverage: dict) -> set[str]:
    return {
        row["id"] for rows in (coverage["bins"], coverage["code_coverage"]["points"])
        for row in rows if row["status"] == "hit"
    }


def uncovered_ids(gaps: dict) -> set[str]:
    return {row["id"] for section in ("functional", "code_coverage") for row in gaps[section]["gaps"]}


def residual_ids(gaps: dict) -> set[str]:
    """Include collection gaps in the final review, even when they have no selectable bin."""
    functional = gaps["functional"]
    code = gaps["code_coverage"]
    residual = uncovered_ids(gaps) | set(functional["missing"])
    residual.update(f"unavailable:{metric}" for metric in code["unavailable_metrics"])
    residual.update(f"summary_only:{row['id']}" for row in code["summary_only"])
    residual.update(row["id"] for row in code["failed_assertions"])
    if functional["status"] == "unavailable":
        residual.add("unavailable:functional")
    return residual
