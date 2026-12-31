"""Merge VCS databases and read URG text reports."""

from collections import Counter
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory

from ...utils.runner import _run_command
from .backend import BACKEND
from ...utils.urg_code_points import urg_dut_points


_GROUP = re.compile(r"Group\s*:\s+(\S+)")
_POINT = re.compile(r"User Defined Bins for (cp_[a-z][a-z0-9_]*)")
_BIN = re.compile(r"(bin_[a-z][a-z0-9_]*)\s+(\d+)\s+\d+(?:\s+\d+)?")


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


def coverage_databases(run_dir: Path, report: dict) -> set[Path]:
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


def extract_coverage(run_dir: Path, databases: set[Path], stem: str, env_name: str, environment: dict) -> tuple[dict, dict]:
    functional = {"status": "unavailable", "reason": "没有可用的通过用例覆盖率数据库", "counts": {}}
    code = {"status": "unavailable", "reason": functional["reason"], "items": [], "points": [],
            "subtree": {}, "notes": [], "unavailable_metrics": list(_METRIC_COLUMNS.values())}
    if not databases:
        return functional, code

    log = run_dir / f"{stem}.urg.log"
    with TemporaryDirectory(prefix="urg-", dir=run_dir) as scratch:
        output = Path(scratch) / "text"
        command = [environment.get("coverage_executable", BACKEND.coverage_executable), "-dir", *map(str, sorted(databases)), "-format", "text", "-report", str(output)]
        process = _run_command(command, run_dir, log, 120, environment=environment)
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
                "subtree": urg_dut_scores(modules, subtree=True), "notes": [],
                "points": points, "point_counts": dict(Counter(row["status"] for row in points)),
            }
        elif modules.is_file():
            code.update(status="available", reason=None)
        else:
            code["reason"] = f"URG 未生成 modinfo.txt，查看 {log.name}"

    metrics = {row["metric"] for row in code["items"]}
    code["unavailable_metrics"] = [metric for metric in _METRIC_COLUMNS.values() if metric not in metrics]
    return functional, code
