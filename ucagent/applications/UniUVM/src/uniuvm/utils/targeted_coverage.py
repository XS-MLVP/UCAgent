"""Read simulator functional, code and assertion coverage for targeted cases."""

from collections import Counter
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import yaml

from .description import load_description
from .runner import _write_json
from ..simulators import get_backend
from ..simulators.vcs import coverage as vcs
from ..simulators.verilator import coverage as verilator


COVERAGE_GAPS_FILE = "coverage_gaps.yaml"

_RUN_NUMBER = re.compile(r"[0-9]+")
_DUT_INSTANCE = "tb_top.dut"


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
            "merge_diagnostic": code.get("merge_diagnostic"),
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
            **({"merge_diagnostic": code["merge_diagnostic"]} if code.get("merge_diagnostic") else {}),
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
        {"id": f"unavailable:{name}", "metric": name, "status": "N/A", "reason": code["reason"] or "未报告有效覆盖点"}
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


def sampling_version(project: Path, snapshot: dict) -> dict:
    """Record environment inputs while allowing new tests and Flat Sequences."""
    bench = snapshot["contracts"][str(project / "testbench.yaml")]
    sweep = {key: value for key, value in bench.items() if key != "tests"}
    agent_specs = {(project / config["spec"]).resolve() for config in bench["env"]["agents"].values()}
    sequence_fills = {
        str((spec.parent / filename).resolve())
        for spec in agent_specs for filename in load_description(spec).get("sequences", {}).values()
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
    simulator = get_backend(report.get("simulator", "vcs")).name
    backend = {"vcs": vcs, "verilator": verilator}[simulator]
    snapshot = run_dir / "config.json"
    environment = load_description(snapshot).get("environment", {}) if snapshot.exists() else {}
    stem = "functional_coverage"

    def databases(numbers):
        paths = set()
        for number in numbers:
            directory = run_directory(project, number)
            source = load_description(directory / "report.json")
            if source.get("simulator", "vcs") != simulator:
                raise ValueError(f"不能跨仿真器合并覆盖率：{number} 与 {run_dir.name}")
            paths.update(backend.coverage_databases(directory, source))
        return paths

    code_runs = [run_dir.name] if code_runs is None else code_runs
    functional_runs = code_runs if functional_runs is None else functional_runs
    functional_db = databases(functional_runs)
    code_db = functional_db if functional_runs == code_runs else databases(code_runs)
    functional, code = backend.extract_coverage(run_dir, functional_db, stem, env_name, environment)
    if functional_db != code_db:
        _, code = backend.extract_coverage(run_dir, code_db, stem + ".code", env_name, environment)
    if previous is not None and simulator == previous.get("simulator", "vcs") == "vcs":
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
        "simulator": simulator, "run": run_dir.name, "coverage_status": functional["status"], "reason": functional["reason"],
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


def coverage_diagnostics(gaps: dict) -> list[str]:
    """Keep collection failures and incomplete evidence separate from stimulus targets."""
    messages = []
    functional, code = gaps["functional"], gaps["code_coverage"]
    for label, data in (("功能覆盖", functional), ("代码覆盖", code)):
        if data.get("status") == "unavailable":
            messages.append(f"{label}采集异常：{data.get('reason') or '未取得有效统计'}")
    if functional["missing"]:
        messages.append(f"有 {len(functional['missing'])} 个计划 Bin 缺少计数。")
    if code["summary_only"]:
        messages.append(f"有 {len(code['summary_only'])} 项覆盖率低于 100%，仅有汇总数据。")
    if code["failed_assertions"]:
        messages.append(f"有 {len(code['failed_assertions'])} 项断言失败，请查看运行日志。")
    if code.get("merge_diagnostic"):
        messages.append(f"覆盖率合并异常：{code['merge_diagnostic']}")
    return messages
