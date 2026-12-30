"""Merge Verilator counters and normalize DUT points and UVM bins."""

from collections import Counter, defaultdict
from pathlib import Path
import re

from ...utils.runner import _run_command
from .backend import BACKEND


_METRICS = {"line": "line", "toggle": "tgl", "branch": "branch", "expr": "cond",
            "fsm": "fsm", "fsm_state": "fsm", "fsm_arc": "fsm"}
_ROOT = "tb_top.dut"


def coverage_databases(run_dir: Path, report: dict) -> set[Path]:
    paths = set()
    for row in report["results"]:
        if row["status"] == "passed":
            for relative in row.get("coverage_paths", ()):
                path = (run_dir / relative).resolve()
                if path.is_relative_to(run_dir.resolve()) and path.is_file() and path.suffix == ".dat":
                    paths.add(path)
    return paths


def _scores(counts):
    scores = defaultdict(dict)
    for (instance, metric), (hit, total) in counts.items():
        scores[instance][metric] = round(100 * hit / total, 2)
    return dict(scores)


def read_counters(source: Path, env_name: str) -> tuple[dict, list, dict, dict]:
    prefix = f"{env_name}_env_pkg::{env_name}_coverage::cg_"
    bins = Counter()
    points = []
    own = defaultdict(lambda: [0, 0])
    tree = defaultdict(lambda: [0, 0])
    with source.open(encoding="utf-8", errors="replace") as stream:
        for row in stream:
            if not row.startswith("C '"):
                continue
            raw, value = row[3:].rsplit("' ", 1)
            fields = dict(pair.split("\x02", 1) for pair in raw.split("\x01") if "\x02" in pair)
            scope = fields.get("h", "")
            kind = fields.get("t")
            hits = int(value)
            if kind == "covergroup" and scope.startswith(prefix):
                match = re.fullmatch(r"(\w+)\.cp_(\w+)\.bin_(\w+)", scope[len(prefix):])
                if match:
                    bins[".".join(match.groups())] += hits
                continue
            metric = _METRICS.get(kind)
            if not metric or not (scope == _ROOT or scope.startswith(_ROOT + ".")):
                continue
            file = fields.get("f", "")
            line = int(fields["l"]) if fields.get("l", "").isdigit() else None
            detail = fields.get("o", kind)
            key = f"{metric}:{scope}:{file}:{line}:{fields.get('n', '')}:{kind}:{detail}"
            hit = int(hits > 0)
            points.append({"id": key, "metric": metric, "instance": scope, "file": file,
                           "line": line, "detail": detail, "covered": hit, "total": 1,
                           "status": "hit" if hit else "unhit"})
            own[scope, metric][0] += hit
            own[scope, metric][1] += 1
            while True:
                tree[scope, metric][0] += hit
                tree[scope, metric][1] += 1
                if scope == _ROOT:
                    break
                scope = scope.rsplit(".", 1)[0]
    return dict(bins), points, _scores(own), _scores(tree)


def extract_coverage(run_dir: Path, databases: set[Path], stem: str, env_name: str, environment: dict) -> tuple[dict, dict]:
    reason = "没有可用的通过用例覆盖率数据库"
    metrics = ["line", "cond", "tgl", "fsm", "branch", "assert"]
    functional = {"status": "unavailable", "reason": reason, "counts": {}}
    code = {"status": "unavailable", "reason": reason, "items": [], "points": [],
            "subtree": {}, "notes": [], "unavailable_metrics": metrics}
    if not databases:
        return functional, code
    log = run_dir / f"{stem}.verilator.log"
    merged = run_dir / f"{stem}.dat"
    merged.unlink(missing_ok=True)
    command = [environment.get("coverage_executable", BACKEND.coverage_executable), "--write", str(merged.resolve()), *map(str, sorted(databases))]
    result = _run_command(command, run_dir, log, 120, environment=environment)
    if result["status"] != "passed" or not merged.is_file():
        functional["reason"] = code["reason"] = f"Verilator 覆盖率合并失败，查看 {log.name}"
        return functional, code
    bins, points, scores, tree = read_counters(merged, env_name)
    if bins:
        functional.update(status="available", reason=None, counts=bins)
    else:
        functional["reason"] = "未找到验证环境的 covergroup 计数"
    if points:
        items = [{"id": f"{metric}:{scope}", "metric": metric, "instance": scope, "percent": score}
                 for scope, values in scores.items() for metric, score in values.items()]
        reported = {row["metric"] for row in items}
        code.update(status="available", reason=None, items=items, points=points, subtree=tree,
                    notes=(["Verilator 的条件列统计表达式覆盖点，行覆盖按工具报告的覆盖点计算。"]
                           if reported & {"cond", "line"} else []),
                    detail=merged.name, point_counts=dict(Counter(row["status"] for row in points)),
                    unavailable_metrics=[key for key in metrics if key not in reported])
    else:
        code.update(status="available", reason=None, detail=merged.name)
    return functional, code
