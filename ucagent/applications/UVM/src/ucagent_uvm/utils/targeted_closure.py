"""Persist bounded repair rounds and validate coverage closure evidence."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from itertools import product
from pathlib import Path
import re

from .description import load_description
from .run_workflow import validate_run_report
from .runner import load_run_config, same_run_commands
from .targeted_coverage import (
    hit_ids, load_coverage_gaps, residual_ids, run_directory, uncovered_ids,
)

CLOSURE_KEY = "ucagent_uvm.targeted_closure"
COVERAGE_GAP_REVIEW_FILE = "coverage_gap_review.yaml"
COVERAGE_GAP_PENDING = "待核查"
COVERAGE_GAP_CATEGORIES = (
    "不可达", "超出验证范围", "激励不足", "验证环境问题",
    "疑似 DUT 问题", "覆盖数据缺失", COVERAGE_GAP_PENDING,
)


@dataclass(frozen=True)
class GapReview:
    category: str
    reason: str
    count: int


@dataclass(frozen=True)
class GapReviewSummary:
    entries: dict[tuple[str, ...], GapReview]
    total: int
    diagnostics: int
    unreviewed: int

    @property
    def pending(self) -> int:
        return self.unreviewed + sum(entry.count for entry in self.entries.values()
                                     if entry.category == COVERAGE_GAP_PENDING)

    @property
    def reviewed(self) -> int:
        return self.total - self.pending


def round_limit(cfg) -> int:
    rounds = cfg.get_value("uvm_targeted_max_rounds", 3)
    if type(rounds) is not int or rounds < 1:
        raise ValueError("uvm_targeted_max_rounds 需要正整数")
    return rounds


def stop_reason(gaps: dict, completed: int, limit: int) -> str | None:
    if not uncovered_ids(gaps):
        return "no_selectable_gaps" if residual_ids(gaps) else "coverage_closed"
    return "round_limit" if completed == limit else None


def round_selection(baseline: Path, config: dict) -> dict:
    """Record the run inputs and the entire selectable gap set's baseline."""
    return {
        "baseline_run": baseline.name,
        "gap_count": len(uncovered_ids(load_coverage_gaps(baseline))),
        "cases": config["cases"],
        "seeds": config["seeds"],
    }


def regression_results(project: Path, coverage: dict, config: dict) -> dict[tuple[str, int], tuple[str, dict]]:
    """Return the latest executed result for each planned case and Seed with matching commands."""
    expected = set(product(config["cases"], config["seeds"]))
    latest = {}
    for run in coverage["functional_runs"]:
        directory = run_directory(project, run)
        recorded = load_description(directory / "config.json")
        if not same_run_commands(recorded, config):
            continue
        report = validate_run_report(directory)
        for result in report["results"]:
            pair = (result["case_id"], result["seed"])
            if pair in expected and result["status"] not in {"not_run", "cancelled"}:
                latest[pair] = run, result
    return latest


def missing_regression_cases(project: Path, coverage: dict, config: dict) -> set[tuple[str, int]]:
    """Find case and seed pairs absent from the compatible functional coverage runs."""
    return set(product(config["cases"], config["seeds"])) - regression_results(project, coverage, config).keys()


def validate_full_regression_report(directory: Path, config: dict) -> dict:
    """Require a successful build and an execution result for every planned case and seed."""
    recorded = load_description(directory / "config.json")
    if any(recorded[key] != config[key] for key in ("cases", "seeds")) or not same_run_commands(recorded, config):
        raise ValueError("全量回归的用例、Seed 或启动命令与当前计划不一致")
    report = validate_run_report(directory)
    if report["build"]["status"] != "passed" or any(
        result["status"] in {"not_run", "cancelled"} for result in report["results"]
    ):
        raise ValueError("全量回归未完成编译或仍有用例未执行")
    return report


def check_round_history(project: Path, state: dict) -> dict:
    if state["active"] is not None or state["stop_reason"] is None:
        raise ValueError("补测循环还未结束，请调用 RunUvmTargetedRound")
    previous = state["baseline_run"]
    rounds = state["rounds"]
    if len(rounds) > state["max_rounds"]:
        raise ValueError("补测轮次超出上限")
    for index, entry in enumerate(rounds, 1):
        directory = run_directory(project, entry["run"])
        selection = load_description(directory / "targeted_plan.json")
        coverage = load_description(directory / "functional_coverage.json")
        report = validate_run_report(directory)
        baseline = run_directory(project, previous)
        before = load_description(baseline / "functional_coverage.json")
        expected = round_selection(baseline, load_description(directory / "config.json"))
        if (entry["number"] != index or selection != entry["selection"]
                or selection != expected or report["status"] != entry["run_status"]
                or set(entry["newly_hit"]) != hit_ids(coverage) - hit_ids(before)
                or set(entry["reopened"]) != hit_ids(before) - hit_ids(coverage)):
            raise ValueError(f"补测第 {index} 轮的计划、运行或覆盖率与验收记录不一致")
        load_coverage_gaps(directory)
        previous = directory.name
    directory = run_directory(project, previous)
    gaps = load_coverage_gaps(directory)
    if stop_reason(gaps, len(rounds), state["max_rounds"]) != state["stop_reason"]:
        raise ValueError("补测循环结束时的累计覆盖率和停止原因不一致")
    regression = state.get("final_regression")
    mode = regression["mode"] if regression else None
    if mode not in (None, "reused", "rerun"):
        raise ValueError("请完成补测后的全量回归核对")
    if mode == "rerun":
        final = run_directory(project, regression["run"])
        if final.name == previous or final.name != state["coverage_run"]:
            raise ValueError("最终覆盖运行需要指向已验收的全量回归")
        config = load_run_config(project, selection={"cases": "all"})
        validate_full_regression_report(final, config)
        coverage = load_description(final / "functional_coverage.json")
        if coverage["functional_runs"] != [final.name] or coverage["code_runs"] != [final.name]:
            raise ValueError("最终覆盖率需要使用全量回归的覆盖数据库")
        return load_coverage_gaps(final)
    if previous != state["coverage_run"]:
        raise ValueError("补测累计覆盖运行与验收记录不一致")
    if mode == "reused":
        config = load_run_config(project, selection={"cases": "all"})
        coverage = load_description(directory / "functional_coverage.json")
        if regression["run"] != previous or missing_regression_cases(project, coverage, config):
            raise ValueError("当前采样版本的累计覆盖记录缺少全量用例或 Seed")
    return gaps


def _gap_review_locations(gaps: dict) -> dict[tuple[str, ...], set[str]]:
    """Map each displayed YAML position to the individual coverage gaps it reviews."""
    locations = {}
    functional = gaps["functional"]
    bins = [row["id"] for row in functional["gaps"]] + functional["missing"]
    for ref in bins:
        locations[("functional", ref.split(".", 1)[0], ref)] = {ref}

    code = gaps["code_coverage"]
    for row in (*code["gaps"], *code["failed_assertions"]):
        prefix = ("code_coverage", row["metric"], row["instance"])
        file, line = row.get("file"), row.get("line")
        location = (*prefix, file, str(line)) if file and line is not None else (*prefix, "without_line")
        locations.setdefault(location, set()).add(row["id"])

    located_ids = {target for ids in locations.values() for target in ids}
    for ref in residual_ids(gaps) - located_ids:
        locations[("diagnostics", ref)] = {ref}
    return locations


def _line_ranges(values: object, label: str) -> list[tuple[int, int]]:
    if not isinstance(values, list) or not values:
        raise ValueError(f"lines 需要非空的行号或闭区间列表：{label}")
    ranges = []
    for value in values:
        match = re.fullmatch(r"([1-9][0-9]*)(?:-([1-9][0-9]*))?", str(value))
        if match is None:
            raise ValueError(f"无效的行号或范围 {value!r}：{label}")
        start = int(match[1])
        end = int(match[2]) if match[2] else start
        if end < start:
            raise ValueError(f"行号范围必须按升序填写：{label} / {value}")
        ranges.append((start, end))
    return ranges


def _review_entries(node: dict, prefix: tuple[str, ...] = ()):
    for key, value in node.items():
        path = (*prefix, key)
        section = path[0]
        depth = len(path)
        label = " / ".join(path)
        if section == "code_coverage" and depth == 4 and key != "without_line" and isinstance(value, list):
            for entry in value:
                if not isinstance(entry, dict) or entry.keys() != {"lines", "category", "reason"}:
                    raise ValueError(f"复核分组需要 lines、category 和 reason：{label}")
                ranges = _line_ranges(entry["lines"], label)
                yield path, entry, ranges
            continue
        leaf = (
            (section == "functional" and depth == 3)
            or (section == "diagnostics" and depth == 2)
            or (section == "code_coverage" and (depth == 5 or (depth == 4 and key == "without_line")))
        )
        if not isinstance(value, dict):
            expected = "包含 category 和 reason 的映射" if leaf else "分组映射"
            raise ValueError(f"缺口复核需要{expected}：{label}")
        if not leaf:
            yield from _review_entries(value, path)
            continue
        if value.keys() != {"category", "reason"}:
            raise ValueError(f"缺口复核需要 category 和 reason 两个字段：{label}")
        yield path, value, None


def load_gap_review(project: Path, gaps: dict) -> GapReviewSummary:
    """Resolve the submitted reasons and count omitted gaps without requiring one entry per location."""
    path = project / COVERAGE_GAP_REVIEW_FILE
    review = load_description(path, allow_line_numbers=True)
    if not isinstance(review, dict) or review.keys() - {"functional", "code_coverage", "diagnostics"}:
        raise ValueError(f"{path} 使用 functional、code_coverage 和 diagnostics 映射")
    locations = _gap_review_locations(gaps)
    file_aliases = {}
    file_lines = {}
    for location in locations:
        if len(location) == 5:
            metric, instance, file, line = location[1:]
            file_aliases.setdefault((metric, instance, Path(file).name), set()).add(file)
            file_lines.setdefault(location[:4], []).append(int(line))
    for lines in file_lines.values():
        lines.sort()

    entries = {}
    claimed = set()
    for location, entry, ranges in _review_entries(review):
        label = " / ".join(location)
        category, reason = entry["category"], entry["reason"]
        if category not in COVERAGE_GAP_CATEGORIES:
            raise ValueError(f"缺口分类无效：{label}，可选值：{'、'.join(COVERAGE_GAP_CATEGORIES)}")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"缺口原因需要非空文字：{label}")

        if len(location) == 5 or ranges is not None:
            files = file_aliases.get(location[1:4], set())
            if location[:4] not in file_lines and len(files) == 1:
                location = (*location[:3], next(iter(files)), *location[4:])

        if ranges is None:
            if location not in locations:
                raise ValueError(f"复核位置不在最终缺口中：{label}")
            matched = [location]
        else:
            lines = file_lines.get(location, [])
            matched = []
            for start, end in ranges:
                first, last = bisect_left(lines, start), bisect_right(lines, end)
                if first == last:
                    raise ValueError(f"行号范围没有匹配最终缺口：{label} / {start}-{end}")
                matched.extend((*location, str(line)) for line in lines[first:last])
            selectors = ", ".join(str(start) if start == end else f"{start}-{end}" for start, end in ranges)
            location = (*location, selectors)

        count = 0
        for position in matched:
            if position in claimed:
                raise ValueError(f"复核位置重复：{' / '.join(position)}")
            claimed.add(position)
            count += len(locations[position])
        entries[location] = GapReview(category, reason.strip(), count)

    return GapReviewSummary(
        entries=entries,
        total=sum(map(len, locations.values())),
        diagnostics=sum(len(ids) for location, ids in locations.items() if location[0] == "diagnostics"),
        unreviewed=sum(len(locations[location]) for location in locations.keys() - claimed),
    )
