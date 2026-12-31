"""Render the UVM verification report from validated workflow artifacts."""

from collections import Counter, defaultdict
from html import escape
from itertools import zip_longest
from pathlib import Path
import re
from textwrap import wrap
from urllib.parse import quote

from .report_waveforms import report_waveforms
from .bug_summary import load_bugs
from .description import load_description
from .plan_schema import load_sync_testplan
from .run_workflow import validate_run_report
from .runner import load_run_config
from .targeted_closure import (
    COVERAGE_GAP_CATEGORIES, COVERAGE_GAP_PENDING, COVERAGE_GAP_REVIEW_FILE, GapReviewSummary,
    check_round_history, load_gap_review, regression_results,
)
from .targeted_coverage import (
    COVERAGE_GAPS_FILE, _DUT_INSTANCE, coverage_diagnostics, coverage_gaps, hit_ids, run_directory, uncovered_ids,
)


REPORT_FILE = "verification_report.md"
REPORT_CONCLUSION_KEY = "uvm_verification_conclusion"
_DIAGRAM_CASE_LIMIT = 3
_STATUS = {
    "passed": "通过", "failed": "失败", "timeout": "超时", "not_run": "未执行",
    "cancelled": "已取消", "available": "可用", "unavailable": "不可用", "suspected": "疑似",
}
_METRICS = {"line": "行", "branch": "分支", "cond": "条件", "tgl": "翻转", "fsm": "FSM", "assert": "断言"}
_STOPS = {
    "coverage_closed": "已采集覆盖点全部命中", "no_selectable_gaps": "无可补测缺口",
    "round_limit": "达到补测轮数上限",
}


def _text(value: object) -> str:
    if value is None:
        return "—"
    return re.sub(r"([\\|*_\[\]\x60~])", r"\\\1", escape(" ".join(str(value).split()), quote=False))


def _code(value: str) -> str:
    return "\x60" + value + "\x60"


def _link(label: str, path: str | Path) -> str:
    return f"[{_text(label)}]({quote(str(path), safe='/')})"


def _artifact(directory: Path, name: str | None, label: str) -> str:
    return _link(label, directory / name) if name else "—"


def _status(value: str) -> str:
    return _STATUS.get(value, _text(value))


def _table(headers: tuple[str, ...], rows: list[tuple]) -> str:
    return "\n".join(
        "| " + " | ".join(map(str, row)) + " |"
        for row in (headers, ("---",) * len(headers), *rows)
    )


def _section(title: str, *blocks: str) -> str:
    return "\n\n".join((f"## {title}", *blocks))


def _latest_results(reports: dict[str, dict]) -> dict[tuple[str, int], tuple[str, dict]]:
    latest = {}
    for run, report in reports.items():
        for row in report["results"]:
            latest[row["case_id"], row["seed"]] = run, row
    return latest


def _outcomes(counts: Counter) -> str:
    return "、".join(f"{counts[key]} {_STATUS[key]}" for key in ("passed", "failed", "timeout", "cancelled", "not_run")
                     if counts[key]) or "无结果"


def _format_conclusion(conclusion: str | None) -> str:
    paragraph = conclusion.strip() if isinstance(conclusion, str) else ""
    if not paragraph or re.search(r"\n[^\S\n]*\n", paragraph):
        raise ValueError("请通过 conclusion 参数提供一段非空的验证结论")
    return _text(paragraph)


def _overview(
    state: dict, plan: dict, latest: dict, before: dict, final: dict,
    review: GapReviewSummary, bugs: list[dict], build_status: str,
    code_scores: dict[str, float], conclusion: str,
) -> str:
    cases = {case["id"] for point in plan["testpoints"] for case in point["cases"]}
    counts = Counter(row["status"] for _, row in latest.values())
    unselected = len(cases - {case for case, _ in latest})
    unhit = len(uncovered_ids(coverage_gaps(final)))
    diagnostics = coverage_diagnostics(coverage_gaps(final))
    functional_text, _ = _functional_score(final)
    unavailable = final["code_coverage"]["unavailable_metrics"]
    coverage = [f"功能 {functional_text}"]
    coverage.extend(f"{label} {_metric_score(code_scores, unavailable, metric)}" for metric, label in _METRICS.items())
    delta = len(hit_ids(final) - hit_ids(before))
    outcome = _outcomes(counts)
    if unselected:
        outcome += f" · {unselected} 个计划用例未选中"
    risk = f"**{unhit}** 项未命中覆盖"
    if diagnostics:
        risk += " · 存在覆盖诊断，详见覆盖率章节"
    if review.pending:
        risk += f" · {review.pending} 项待核查"
    return _section(
        "结论",
        conclusion,
        _table(("关注项", "结果"), [
            ("最终运行编译", _status(build_status)),
            ("最新用例结果", outcome),
            ("最终覆盖率", " · ".join(coverage)),
            ("补测收益", f"{len(state['rounds'])}/{state['max_rounds']} 轮 · 新增命中 **{delta}** · "
             f"{_STOPS[state['stop_reason']]}"),
            ("遗留风险", risk),
            ("已登记疑似缺陷", len(bugs)),
        ]),
    )


def _ascii_box(title: str, lines: list[str], *, width: int) -> list[str]:
    """Draw a box with a bounded content width and room for nested boxes."""
    label = f"- {title} "
    if len(label) > width + 2:
        label = ""
        lines = [title, *lines]
    border = "+" + "-" * (width + 2) + "+"
    content = []
    for line in lines:
        for part in wrap(line, width) if len(line) > width else (line,):
            content.append(f"| {part:<{width}} |")
    return ["+" + label.ljust(width + 2, "-") + "+", *content, border]


def _ascii_grid(cards: list[tuple[str, ...]], *, width: int, columns: int, label_width: int) -> list[str]:
    """Lay out a compact grid with evenly sized cards."""
    border = "+" + "-" * (label_width + 2) + "+"
    rows = []
    for offset in range(0, len(cards), columns):
        labels = [
            [part for label in card for part in wrap(label, label_width)]
            for card in cards[offset:offset + columns]
        ]
        height = max(map(len, labels))
        boxes = []
        for parts in labels:
            padded = parts + [""] * (height - len(parts))
            boxes.append([border, *(f"| {value:^{label_width}} |" for value in padded), border])
        if rows:
            rows.append("")
        rows.extend("  ".join(line).center(width) for line in zip(*boxes))
    return rows


def _platform_diagram(bench: dict, specs: dict) -> str:
    """Place the HDL and UVM hierarchies side by side, joined by run_test."""
    dut = bench["tb"]["dut"]
    env = bench["env"]
    agents = env["agents"]
    hdl_width = 18
    agent_width = 42
    env_width = agent_width + 4
    uvm_width = env_width + 4

    hdl = _ascii_box("dut", [f"({dut['module']})"], width=hdl_width - 4)
    interfaces = ["clk_rst"] if dut.get("clock") else []
    interfaces.extend(f"{instance}_bus" for instance in agents)
    if interfaces:
        hdl += ["", *_ascii_box("Interfaces", interfaces, width=hdl_width - 4)]

    env_cards = [("vseqr",)]
    env_cards.extend((instance,) for instance in env.get("scoreboards", {}))
    if env.get("coverage"):
        env_cards.append(("coverage",))
    uvm = _ascii_grid(env_cards, width=env_width, columns=3, label_width=10)
    if agents:
        agent_cards = [
            (instance, f"({specs[Path(agent['spec'])]['name']})", f"[{agent['mode']}]")
            for instance, agent in agents.items()
        ]
        grid = _ascii_grid(agent_cards, width=agent_width, columns=2, label_width=16)
        uvm += ["", *_ascii_box("Agents", grid, width=agent_width)]

    left = _ascii_box("tb_top", hdl, width=hdl_width)
    right = _ascii_box("uvm_test_top", _ascii_box(f"env ({bench['name']}_env)", uvm, width=env_width), width=uvm_width)
    fence = "\x60" * 3
    gap_width = 12
    cases = list((bench.get("tests") or {}).get("cases", ()))
    diagram_width = len(left[0]) + gap_width + len(right[0]) - 4
    if cases:
        shown = [(f"{case}_test",) for case in cases[:_DIAGRAM_CASE_LIMIT]]
        test_types = _ascii_grid(shown, width=diagram_width, columns=2, label_width=37)
        if extra := len(cases) - len(shown):
            test_types.append(f"... (+{extra})".center(diagram_width))
    else:
        test_types = ["No test cases"]
    lines = [fence + "text", *_ascii_box(f"UVM test types ({len(cases)} total)", test_types, width=diagram_width)]
    if cases:
        select_column = len(left[0]) + gap_width + len(right[0]) // 2
        lines.extend((" " * select_column + "| +UVM_TESTNAME", " " * select_column + "v"))
    else:
        lines.append("")
    for index, (hdl_row, uvm_row) in enumerate(zip_longest(left, right, fillvalue="")):
        gap = {1: " run_test() ", 2: " ---------> "}.get(index, " " * gap_width)
        lines.append(f"{hdl_row:<{len(left[0])}}{gap}{uvm_row}".rstrip())
    return "\n".join((*lines, fence))


def _port_bindings(dut: dict, agents: dict) -> str:
    ports = defaultdict(list)
    for endpoint, port in dut.get("ports", {}).items():
        instance, signal = endpoint.split(".", 1)
        ports[instance].append(f"{_code(signal)} ↔ {_code(port)}")
    clocks = []
    if clock := dut.get("clock"):
        clocks.append(f"时钟 {_code(clock['port'])}（{clock['period_ns']} ns）")
    if reset := dut.get("reset"):
        polarity = "低" if reset["active_low"] else "高"
        clocks.append(f"复位 {_code(reset['port'])}（{polarity}有效，保持 {reset['cycles']} 周期）")
    blocks = [" · ".join(clocks) + "。时钟和复位由 TB 的时序接口提供。" if clocks
              else "配置未指定由模板驱动的时钟或复位。"]
    rows = [(_code(f"{name}_bus"), "、".join(ports[name])) for name in agents if ports.get(name)]
    if rows:
        blocks.append(_table(("接口实例", "VIF 信号 ↔ DUT 端口"), rows))
    if unconnected := dut.get("unconnected"):
        blocks.append(_table(("未连接信号", "原因"), [(_code(name), _text(reason)) for name, reason in unconnected.items()]))
    return "\n\n".join(blocks)


def _platform(project: Path, bench: dict) -> str:
    env = bench["env"]
    dut = bench["tb"]["dut"]
    agents = env["agents"]
    specs = {spec: load_description(project / spec) for spec in dict.fromkeys(Path(a["spec"]) for a in agents.values())}
    links = [f"**平台配置** {_link('testbench.yaml', 'testbench.yaml')}"]
    links.extend(
        f"**{label}** {_link(directory, directory)}"
        for label, directory in (("填充文件", ".uniuvm/fills/"), ("测试平台源码", "tb/"))
        if (project / directory).is_dir()
    )
    blocks = [
        _platform_diagram(bench, specs),
        " · ".join(links),
        "### Agent 与激励入口",
    ]
    if agents:
        blocks.append(_table(("Agent 实例", "模式", "Agent 类型", "接口实例", "激励入口"), [
            (_code(instance), agent["mode"], _link(specs[Path(agent["spec"])]["name"], agent["spec"]),
             _code(f"{instance}_bus"), _code(f"vseqr.{instance}_seqr") if agent["mode"] == "active" else "—")
            for instance, agent in agents.items()
        ]))
        agent_rows = []
        for spec, config in specs.items():
            agent_type = config["name"]
            item = config.get("item_type") or f"{agent_type}_txn_pkg::{agent_type}_txn"
            rsp = config.get("response_transaction")
            response = _code(rsp.get("item_type", f"{agent_type}_rsp_pkg::{agent_type}_rsp")) if rsp else "同请求事务"
            driver = _link("Driver", spec.parent / config["agent"]["driver"]["drive_trans"])
            monitor = _link("Monitor", spec.parent / config["agent"]["monitor"]["collect_trans"])
            sequences = config.get("sequences", {})
            agent_rows.append((
                _text(agent_type), _code(item), response,
                "、".join(map(_code, config["interface"]["drives"])) or "—",
                "、".join(_link(seq, spec.parent / body) for seq, body in sequences.items()) or "—",
                f"{driver} · {monitor}",
            ))
        blocks.extend((
            "Active Agent 创建 Sequencer、Driver 和 Monitor。Passive Agent 通过 Monitor 观察，不接入激励入口。",
            _table(("Agent 类型", "请求事务", "响应事务", "声明的驱动信号", "Sequence", "实现填充"), agent_rows),
        ))
    else:
        blocks.append("测试平台没有声明 Agent。")
    blocks.extend(("### DUT 连线与时钟复位", _port_bindings(dut, agents), "### 检查与覆盖率采样"))
    consumers = []
    for instance, cfg in env.get("scoreboards", {}).items():
        model = cfg.get("reference_model")
        consumers.append((
            _code(instance), "事务检查", _link("检查实现", cfg["checks"]),
            _link("参考模型", model) if model else "—",
        ))
    if coverage := env.get("coverage"):
        groups = coverage.get("groups", {})
        consumers.append((
            _code("coverage"), "功能覆盖采样",
            "、".join(_link(group, path) for group, path in groups.items()) or "—", "—",
        ))
    if consumers:
        if agents:
            blocks.append(
                "各 Agent 的 Monitor 经 Agent 的 \x60analysis_port\x60 发布事务。"
                "Env 将每路事务同时接到下表中的组件，各组件通过对应的一路输入处理事务。"
            )
        blocks.append(_table(("组件实例", "职责", "实现", "参考模型"), consumers))
    else:
        blocks.append("测试平台没有配置 Scoreboard 或功能覆盖收集组件。")
    return _section("验证平台结构", *blocks)


def _scope(plan: dict) -> str:
    behavior_plan = "\n".join(
        f"- **{_text(row['name'])}**（{_code(row['id'])}） {_text(row['desc'])}"
        for row in plan["dut_behaviors"]
    )
    return _section("DUT 验证范围", behavior_plan)


def _wave_links(path: Path, links: dict) -> str:
    raw = _link("原始 VCD" if path.suffix.lower() == ".vcd" else "原始波形", path)
    return f"{links[path]} · {raw}" if path in links else raw


def _case_execution(results: list[tuple[int, str, dict]], links: dict) -> str:
    if not results:
        return "**未选择执行**"
    lines = []
    for seed, run, row in sorted(results):
        folder = Path("runs", run)
        evidence = [_link(f"运行 {run}", folder / "report.json")]
        if row.get("log"):
            evidence.append(_artifact(folder, row["log"], "日志"))
        if row.get("waveform"):
            evidence.append(_wave_links(folder / row["waveform"], links))
        uvm = row.get("uvm")
        if uvm and (uvm["errors"] or uvm["fatals"]):
            evidence.append(f"UVM Error / Fatal {uvm['errors']} / {uvm['fatals']}")
        lines.append(f"Seed {seed} · **{_status(row['status'])}** · {' · '.join(evidence)}")
    return "<br>".join(lines)


def _case_anchor(case_id: str) -> str:
    return f"case-{case_id}"


def _testcases(plan: dict, latest: dict, links: dict) -> str:
    by_case = defaultdict(list)
    for (case, seed), (run, row) in latest.items():
        by_case[case].append((seed, run, row))
    behavior_names = {row["id"]: row["name"] for row in plan["dut_behaviors"]}
    rows = []
    for point in plan["testpoints"]:
        for case in point["cases"]:
            refs = "、".join(_text(behavior_names[ref]) for ref in case["behavior_refs"])
            rows.append((
                _text(point["name"]),
                f'<a id="{_case_anchor(case["id"])}"></a>{_text(case["name"])}'
                f"<br>{_code(case['id'])} · {len(case['coverage_refs'])} Bin",
                f"**激励** {_text(case['stimulus'])}<br>"
                f"**判定** {_text(case['check'])}<br>"
                f"**关联行为** {refs or '—'}",
                _case_execution(by_case[case["id"]], links),
            ))
    return _section(
        "验证用例",
        f"每个用例一行，执行结果采用各 Seed 最新的运行记录。完整映射见 {_link('验证计划', 'testplan.yaml')}。",
        _table(("测试点", "用例", "规划", "实际执行"), rows),
    )


def _run_history(
    project: Path, initial: str, state: dict, reports: dict, settings: dict, latest: dict,
) -> str:
    baseline = state["baseline_run"]
    accepted_rounds = {row["run"]: row for row in state["rounds"]}
    regression = state.get("final_regression") or {}
    history = []
    for run, report in reports.items():
        round_result = accepted_rounds.get(run)
        counts = Counter(row["status"] for row in report["results"])
        if regression.get("mode") == "rerun" and run == regression["run"]:
            label = "最终回归"
        else:
            label = f"补测 {round_result['number']}" if round_result else ("基线" if run == baseline else "首轮")
        history.append((
            _link(run, Path("runs", run, "report.json")), label, _status(report["build"]["status"]),
            _outcomes(counts), round_result["selection"]["gap_count"] if round_result else "—",
            f"{len(round_result['newly_hit'])} / {len(round_result['reopened'])}" if round_result else "—",
            "、".join(map(_text, round_result["attempts"])) if round_result and round_result["attempts"] else "—",
        ))
    repair = project / "runs" / initial / "repair.json"
    links = [_link("运行配置", "run.yaml")]
    if repair.is_file():
        links.append(_link("首轮复核记录", repair.relative_to(project)))
    if regression.get("mode") == "reused":
        run = regression["run"]
        coverage = _link(run, Path("runs", run, "functional_coverage.json"))
        counts = Counter(row["status"] for _, row in latest.values())
        history.append((coverage, "最终回归（复用）", "—", _outcomes(counts), "—", "—", "—"))
    tools = dict.fromkeys(
        f"{row.get('simulator') or '未记录'} {row.get('simulator_version') or ''}".strip()
        for row in reports.values()
    )
    seeds = "、".join(map(str, settings["seeds"]))
    return _section(
        "运行与补测记录",
        _table(("运行", "阶段", "编译", "用例结果", "轮前缺口", "新增 / 回退", "重跑"), history),
        f"仿真器 {'、'.join(tools)} · 默认 Seed {seeds} · 并发 {_text(settings['jobs'])} · 单用例超时 {settings['timeout_seconds']} 秒。"
        f"参见 {'、'.join(links)}。",
    )


def _functional_rows(plan: dict, before: dict, final: dict, bench: dict) -> list[tuple]:
    results = []
    old = {row["id"]: row["status"] for row in before["bins"]}
    new = {row["id"]: row["status"] for row in final["bins"]}
    sources = (bench["env"].get("coverage") or {}).get("groups", {})
    for group in plan["covergroups"]:
        refs = [f"{group['id']}.{point['id']}.{entry['id']}"
                for point in group["coverpoints"] for entry in point["bins"]]
        counts = Counter(new[ref] for ref in refs)
        known = sum(old.get(ref) == "hit" for ref in refs)
        old_hit = f"{known}/{len(refs)}" if before["coverage_status"] == "available" else "N/A"
        new_hit = f"{counts['hit']}/{len(refs)}" if final["coverage_status"] == "available" else "N/A"
        results.append((
            _text(group["name"]), old_hit, new_hit, counts["unhit"], counts["missing"], counts["unavailable"],
            _link("采样实现", sources[group["id"]]) if group["id"] in sources else "—",
        ))
    return results


def _behavior_acceptance_index(plan: dict, latest: dict) -> str:
    statuses = defaultdict(Counter)
    for (case_id, _), (_, row) in latest.items():
        statuses[case_id][row["status"]] += 1

    passed = defaultdict(list)
    pending = defaultdict(list)
    for point in plan["testpoints"]:
        for case in point["cases"]:
            case_id = case["id"]
            link = f"[{_text(case['name'])}](#{_case_anchor(case_id)})"
            counts = statuses[case_id].copy()
            passed_seeds = counts.pop("passed", 0)
            for ref in case["behavior_refs"]:
                if passed_seeds:
                    passed[ref].append(f"{link}（{passed_seeds} 个 Seed）")
                if counts or not passed_seeds:
                    result = _outcomes(counts) if counts else "未执行"
                    pending[ref].append(f"{link}（{result}）")

    rows = [
        (
            f"{_text(behavior['name'])}（{_code(behavior['id'])}）",
            "<br>".join(passed[behavior["id"]]) or "—",
            "<br>".join(pending[behavior["id"]]) or "—",
        )
        for behavior in plan["dut_behaviors"]
    ]
    return _section(
        "附录 · 预期行为验收索引",
        "按各用例每个 Seed 的最新结果列出证据。同一用例的不同 Seed 可以分别出现在两列。",
        _table(("DUT 预期行为", "通过的用例", "待解决的用例"), rows),
    )


def _functional_coverage_plan(plan: dict) -> str:
    blocks = []
    for group in plan["covergroups"]:
        rows = []
        for point in group["coverpoints"]:
            point_label = f"{_text(point['name'])}（{_code(point['id'])}）"
            sample = _text(point["sample"])
            for entry in point["bins"]:
                bin_label = f"{_text(entry['name'])}（{_code(entry['id'])}）"
                rows.append((point_label, sample, bin_label, _text(entry["condition"])))
                point_label = sample = ""
        blocks.extend((
            f"### {_text(group['name'])}（{_code(group['id'])}）",
            _text(group["desc"]),
            _table(("覆盖点", "采样说明", "Bin", "计划命中条件"), rows),
        ))
    return _section("附录 · 功能覆盖计划", *blocks)


def _percent(value: float | None, *, unit: bool = False) -> str:
    return f"{value:.2f}{'%' if unit else ''}" if value is not None else "N/A"


def _metric_score(scores: dict[str, float], unavailable: list[str], metric: str) -> str:
    return "N/A" if metric in unavailable else _percent(scores.get(metric), unit=True)


def _change(before: float | None, final: float | None) -> str:
    if before is None or final is None:
        return "—"
    delta = round(final - before, 2)
    return f"{delta:+.2f}" if delta else "0.00"


def _functional_score(data: dict) -> tuple[str, float | None]:
    counts = Counter(row["status"] for row in data["bins"])
    total = counts.total()
    if data["coverage_status"] == "unavailable":
        return "N/A", None
    if not total:
        return "N/A", None
    score = 100 * counts["hit"] / total
    return f"{score:.2f}%（{counts['hit']}/{total}）", score


def _coverage_detail(project: Path, directory: Path, code: dict) -> Path | None:
    """Link the optional backend artifact without reading its contents."""
    name = code.get("detail")
    if name and Path(name).name == name and (project / directory / name).is_file():
        return directory / name
    return None


def _instance_coverage(code: dict) -> tuple[str, ...]:
    subtree = code.get("subtree", {})
    own = defaultdict(dict)
    for row in code["items"]:
        own[row["instance"]][row["metric"]] = row["percent"]
    instances = sorted(own.keys() | subtree.keys())
    heading = "### 实例覆盖率明细（最终）"
    if not instances:
        return heading, "没有可用的 DUT 实例覆盖率统计。"
    headers = ("DUT 实例", *_METRICS.values())

    def rows(scores):
        return [(_text(name), *(_percent(scores.get(name, {}).get(metric)) for metric in _METRICS))
                for name in instances]

    return (
        heading,
        "两张表使用同一实例列表，分别对应子树统计和实例自身统计。N/A 表示未报告有效覆盖点。",
        "#### 含各自子实例（%）",
        _table(headers, rows(subtree)),
        "#### 仅实例自身（%）",
        _table(headers, rows(own)),
    )


def _coverage(
    project: Path, plan: dict, bench: dict, state: dict, before: dict, final: dict,
) -> str:
    current_gaps = coverage_gaps(final)
    code = current_gaps["code_coverage"]
    old_directory = Path("runs", state["baseline_run"])
    directory = Path("runs", state["coverage_run"])
    old_detail = _coverage_detail(project, old_directory, before["code_coverage"])
    detail = _coverage_detail(project, directory, final["code_coverage"])
    old_tree = before["code_coverage"].get("subtree", {})
    tree = final["code_coverage"].get("subtree", {})
    old_scores, scores = old_tree.get(_DUT_INSTANCE, {}), tree.get(_DUT_INSTANCE, {})
    old_unavailable = before["code_coverage"]["unavailable_metrics"]
    unavailable = code["unavailable_metrics"]
    counts = Counter(row["metric"] for row in code["gaps"])
    old_function, old_rate = _functional_score(before)
    new_function, new_rate = _functional_score(final)
    comparable = before.get("sampling") == final.get("sampling")
    rows = [(
        "功能覆盖", old_function, new_function,
        _change(old_rate, new_rate) if comparable else "采样已变化",
        "N/A" if current_gaps["functional"]["status"] == "unavailable"
        else len(current_gaps["functional"]["gaps"]),
    )]
    for metric, label in _METRICS.items():
        old, new = old_scores.get(metric), scores.get(metric)
        rows.append((
            label, _metric_score(old_scores, old_unavailable, metric),
            _metric_score(scores, unavailable, metric),
            _change(old, new) if metric not in old_unavailable and metric not in unavailable else "—",
            "N/A" if metric in unavailable else counts[metric],
        ))
    delta = hit_ids(final) - hit_ids(before)
    reopened = hit_ids(before) - hit_ids(final)
    sources = [
        _link("最终缺口索引", directory / "coverage_gaps.yaml"),
        _link("最终累计覆盖数据", directory / "functional_coverage.json"),
    ]
    if old_detail:
        sources.append(_link("基线覆盖数据", old_detail))
    if detail and detail != old_detail:
        sources.append(_link("最终覆盖数据", detail))
    diagnostics = list(final["code_coverage"].get("notes", [])) if scores else []
    for label, gaps in (("基线", coverage_gaps(before)), ("最终", current_gaps)):
        if label == "基线" and before["run"] == final["run"]:
            continue
        diagnostics.extend(f"**{label}覆盖诊断** {_text(message)}" for message in coverage_diagnostics(gaps))
    return _section(
        "覆盖率",
        f"基线 {_code(state['baseline_run'])} → 最终 {_code(state['coverage_run'])}。"
        f"新增命中 **{len(delta)}** 项，回退 **{len(reopened)}** 项。",
        "### 基线与最终对照",
        _table(("指标", "基线", "最终", "变化（百分点）", "最终缺口"), rows),
        "功能覆盖以计划 Bin 总数为分母。代码和断言覆盖百分比取整个 DUT 的子树统计。"
        "缺口数只统计有明细的未命中或部分覆盖项。N/A 表示未报告有效覆盖点，不计入缺口，也不代表已覆盖或设计中不存在相应结构。— 表示无法比较。",
        *diagnostics,
        "参见 " + "、".join(sources) + "。",
        "### 功能覆盖明细",
        _table(("覆盖组", "基线命中", "最终命中", "未命中", "报表缺失", "不可用", "采样"),
               _functional_rows(plan, before, final, bench)),
        "命中列以命中数/计划 Bin 数表示。报表缺失是报告未返回计划中的 Bin，不可用是该指标没有可用数据。"
        "参见 [功能覆盖计划](#functional-coverage-plan)中的采样说明与 Bin 条件。",
        *_instance_coverage(final["code_coverage"]),
    )


def _defects(bugs: list[dict], links: dict) -> str:
    blocks = [f"项目缺陷清单登记 {len(bugs)} 项。参见 {_link('缺陷记录', 'bugs.yaml')}。"]
    for bug in bugs:
        rows = [
            (_text(occ["run"]), _text(occ["case_id"]), occ["seed"], _text(occ["detail"]),
             _artifact(Path(), occ.get("log"), "日志"), _wave_links(Path(occ["waveform"]), links) if occ.get("waveform") else "—")
            for occ in bug["occurrences"]
        ]
        blocks.extend((
            f"### {_text(bug['id'])} {_text(bug.get('title'))}",
            f"- 状态 {_status(bug.get('status', 'suspected'))}。\n"
            f"- 预期 {_text(bug.get('expected'))}。\n- 实际 {_text(bug.get('actual'))}。",
        ))
        if rows:
            blocks.append(_table(("运行", "用例", "Seed", "复现证据", "日志", "波形"), rows))
    return _section("疑似 DUT 缺陷", *blocks)


def _gap_review(review: GapReviewSummary, coverage_run: str) -> str:
    if not review.total:
        return _section("遗留缺口", "遗留覆盖缺口 **0** 项。")
    counts = Counter({COVERAGE_GAP_PENDING: review.unreviewed})
    notes = defaultdict(list)
    for path, entry in review.entries.items():
        counts[entry.category] += entry.count
        if path[0] == "code_coverage":
            metric, instance = path[1:3]
            kind = _METRICS.get(metric, metric)
            position = f"{Path(path[3]).name}:{path[4]}" if len(path) == 5 else "无行号"
            example = f"{kind} {instance} {position}"
        else:
            example = path[-1]
        notes[entry.category, entry.reason.rstrip("。.")].append((example, entry.count))
    index = _link("最终缺口索引", Path("runs", coverage_run, COVERAGE_GAPS_FILE))
    review_file = _link(COVERAGE_GAP_REVIEW_FILE, COVERAGE_GAP_REVIEW_FILE)
    blocks = [
        f"已归因 **{review.reviewed}** 项 · 待核查 **{review.pending}** 项。"
        f"参见 {review_file}、{index}。",
        _table(("归因分类", "缺口数"), [
            (category, counts[category]) for category in COVERAGE_GAP_CATEGORIES if counts[category]
        ]),
    ]
    if notes:
        blocks.extend([
            "### 原因与位置",
            _table(("归因分类", "缺口数", "原因", "位置示例"), [
                (_text(category), sum(count for _, count in items), _text(reason), _text(items[0][0]))
                for (category, reason), items in sorted(notes.items())
            ]),
        ])
    return _section("遗留缺口", *blocks)


def render_verification_report(
    project: Path, state: dict | None, run_session: dict | None = None, *, conclusion: str | None,
    workspace: Path | None = None, snapshots: dict | None = None,
) -> str:
    """Create a repeatable Markdown report using the workflow's adopted run records."""
    if not state:
        raise ValueError("缺少已验收的定向补测记录")
    paragraph = _format_conclusion(conclusion)
    gaps = check_round_history(project, state)
    review = load_gap_review(project, gaps)
    baseline, coverage_run = state["baseline_run"], state["coverage_run"]
    if run_session and run_session["number"] != baseline:
        raise ValueError("定向补测基线与 Run 阶段采用的运行编号不一致")
    initial = (run_session or {}).get("baseline", baseline)
    run_ids = [initial, baseline, *(row["run"] for row in state["rounds"]), coverage_run]
    reports = {run: validate_run_report(run_directory(project, run)) for run in dict.fromkeys(run_ids)}
    before = load_description(run_directory(project, baseline) / "functional_coverage.json")
    final = load_description(run_directory(project, coverage_run) / "functional_coverage.json")
    if state.get("final_regression"):
        config = load_run_config(project, selection={"cases": "all"})
        latest = regression_results(project, final, config)
    else:
        latest = _latest_results({run: reports[run] for run in dict.fromkeys(run_ids[1:])})
    plan = load_sync_testplan(project / "testplan.yaml")
    bench = load_description(project / "testbench.yaml")
    snapshot = project / "runs" / coverage_run / "config.json"
    settings = load_description(snapshot if snapshot.exists() else project / "run.yaml")
    bugs = load_bugs(project / "bugs.yaml")["bugs"]
    links = report_waveforms(
        (workspace or project.parent).resolve(), project.resolve(), bench["tb"]["dut"], latest, bugs,
        snapshots if snapshots is not None else {},
    )
    sections = (
        ("overview", _overview(
            state, plan, latest, before, final, review, bugs, reports[coverage_run]["build"]["status"],
            final["code_coverage"].get("subtree", {}).get(_DUT_INSTANCE, {}), paragraph,
        )),
        ("verification-scope", _scope(plan)),
        ("platform", _platform(project, bench)),
        ("testcases", _testcases(plan, latest, links)),
        ("run-history", _run_history(project, initial, state, reports, settings, latest)),
        ("coverage", _coverage(project, plan, bench, state, before, final)),
        ("remaining-gaps", _gap_review(review, coverage_run)),
        ("suspected-defects", _defects(bugs, links)),
        ("functional-coverage-plan", _functional_coverage_plan(plan)),
        ("behavior-acceptance", _behavior_acceptance_index(plan, latest)),
    )
    contents = "\n".join(
        f"- [{section.splitlines()[0].removeprefix('## ')}](#{anchor})"
        for anchor, section in sections
    )
    body = (
        f'<a id="{anchor}"></a>\n\n{section}'
        for anchor, section in sections
    )
    return "\n\n".join((f"# {_text(bench['tb']['dut']['module'])} UVM 验证报告", "## 目录", contents, *body)) + "\n"
