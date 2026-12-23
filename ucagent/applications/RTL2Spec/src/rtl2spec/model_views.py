"""Deterministic Markdown projections and a clickable reverse index for JSON editors."""

import hashlib
import json
import re
from collections import Counter, defaultdict
from html import escape
from math import prod

from .verification_model import (
    Cross,
    CrossBin,
    Default,
    Interval,
    Transaction,
    Transition,
    ValueSet,
    VerificationModel,
    Wildcard,
)

SINGLE_SAMPLE_TYPES = {
    "value": "精确值（Value）",
    "range": "范围（Range）",
    "set": "集合（Set）",
    "wildcard": "通配（Wildcard）",
    "default": "兜底（Default）",
}
SOURCE_ROLES = {
    "implementation": "实现",
    "spec": "规格",
    "standard": "适用标准",
    "reference": "背景资料",
}


def model_files(module: str) -> tuple[str, ...]:
    """Keep the render targets and the tool's write policy identical."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", module):
        raise ValueError("需要顶层模块标识符")
    return (
        f"{module}_model.json",
        f"{module}_design_document_zh.md",
        f"{module}_verification_plan_zh.md",
        f"{module}_trace.md",
    )


def text(value: str) -> str:
    """Keep user text literal in headings, paragraphs and table cells."""
    return re.sub(r"([\\`*_\[\]~|#])", r"\\\1", escape(value, quote=False))


def marker(key):
    return f'<a id="{key}"></a>'


def link(key, file="", label=None):
    return f"[{text(label or key)}]({file}#{key})"


def distinct_labels(labels: dict[str, str]) -> dict[str, str]:
    """Keep short captions unless separate records would look identical."""
    counts = Counter(labels.values())
    return {
        key: f"{label}（{key}）" if counts[label] > 1 else label
        for key, label in labels.items()
    }


def key_lines(raw: str) -> dict[tuple, int]:
    """Locate JSON keys by full path, including repeated method and bin names."""

    def paths(obj, parent=()):
        if isinstance(obj, dict):
            for name, value in obj.items():
                yield (*parent, name)
                yield from paths(value, (*parent, name))
        elif isinstance(obj, list):
            for index, value in enumerate(obj):
                yield from paths(value, (*parent, index))

    def positions():
        previous, line = 0, 1
        for token in re.finditer(r'"(?:[^"\\]|\\.)*"\s*(:)?', raw):
            if token[1]:
                line += raw.count("\n", previous, token.start())
                previous = token.start()
                yield line

    return dict(zip(paths(json.loads(raw)), positions(), strict=True))


def stamped(body: str) -> str:
    """Detect inadvertent edits before replacing an earlier projection."""
    checksum = hashlib.sha256(body.encode()).hexdigest()
    return f"{body}\n<!-- rtl2spec-view:{checksum} -->\n"


def group_anchor(section, name):
    return f"{section}-{name.encode().hex()}"


def review_anchor(review):
    return group_anchor("review", review.subject) + "-" + review.pair


def transaction_summary(transaction: Transaction) -> str:
    edge = "上升沿" if transaction.edge == "posedge" else "下降沿"
    order = {
        "in_order": "按接收顺序完成",
        "per_id": "同一 ID 内按序完成，跨 ID 可乱序",
        "out_of_order": "允许乱序完成",
    }[transaction.order]
    lower = transaction.latency.min_cycles
    upper = transaction.latency.max_cycles
    if upper is None:
        window = f"最早第 {lower} 拍，未规定上限"
    elif lower == upper:
        window = f"第 {lower} 拍"
    else:
        window = f"第 {lower}–{upper} 拍"
    return (
        f"在 {transaction.clock} {edge}采样。接收：{transaction.accept}；"
        f"完成：{transaction.complete}。{order}。接收当拍为第 0 拍，完成窗口为{window}。"
        f"计时前提：{transaction.latency.assumptions}"
    )


def design_view(model, record, plan, trace):
    """Tell the integration story without repeating the verification inventory."""

    def prose(value):
        seen = set()
        parts = []
        for word in re.split(r"([A-Za-z_$][A-Za-z0-9_$]*)", value):
            if word in model.ports and word not in seen:
                parts.append(record(word, "ports", word))
                seen.add(word)
            else:
                parts.append(text(word))
        return "".join(parts)

    def has_spec(rule):
        return any(model.sources[key].normative for key in rule.sources)

    spec_count = sum(has_spec(rule) for rule in model.behaviors.values())
    mixed = 0 < spec_count < len(model.behaviors)
    doc = [
        f"**{model.module} 设计文档** · {record('配置：' + model.config, 'config')} · [配套验证计划]({plan})",
        "",
        marker("overview"),
        "",
        "# 概览",
        "",
        prose(model.overview),
        "",
    ]
    if model.generation_status == "partial":
        doc += ["**本次 RTL 仅部分生成，结论不覆盖缺失部分。**", ""]
    if not spec_count:
        doc += [
            f"> 本文根据{record('当前 RTL 实现', 'sources')}推导，尚未用独立规格确认。",
            "",
        ]
    if model.terms:
        doc += ["## 术语与缩写", "", "| 术语 | 在本模块中的含义 |", "| --- | --- |"]
        for term, meaning in model.terms.items():
            doc.append(f"| {text(term)} | {text(meaning)} |")
        doc.append("")

    doc += ["# 功能说明", ""]
    for feature, title in distinct_labels(model.feature_paths()).items():
        section = model.features[feature]
        doc += [
            marker(feature),
            "",
            f"## {text(title)}",
            "",
            "### 功能和特性描述",
            "",
            prose(section.summary),
        ]
        if section.highlights:
            doc.append("")
        table = len(section.highlights) > 1
        if table:
            doc += ["| 触发条件 | 模块动作 | 生效时机 |", "| --- | --- | --- |"]
        for name in section.highlights:
            rule = model.behaviors[name]
            condition = marker(name) + record(rule.when, "behaviors", name)
            status = "（仅由实现推导）" if mixed and not has_spec(rule) else ""
            if rule.issues:
                status += (
                    "（待确认："
                    + "、".join(link(key, plan) for key in rule.issues)
                    + "）"
                )
            if table:
                doc.append(
                    f"| {condition} | {text(rule.expect)}{status} | {text(rule.timing)} |"
                )
            else:
                doc.append(
                    f"{condition}：{text(rule.expect)}{status}。{text(rule.timing)}。"
                )
        doc += ["", "### 接口和数据流", "", prose(section.flow), ""]
        for name in section.highlights:
            rule = model.behaviors[name]
            if rule.transaction:
                summary = transaction_summary(rule.transaction)
                if rule.transaction.cancel:
                    cancel = rule.transaction.cancel
                    summary += f" 撤销：{cancel.when}；{cancel.effect}"
                doc += [
                    f"{record(rule.when, 'behaviors', name, 'transaction')}：{prose(summary)}",
                    "",
                ]

    doc += [
        "# 接口描述、时钟与复位",
        "",
        marker("clock-reset"),
        "",
        prose(model.clock_reset),
        "",
        "| 接口分组 | 接入方法 |",
        "| --- | --- |",
    ]
    for group, description in model.connections.items():
        anchor = group_anchor("connections", group)
        doc.append(f"| {marker(anchor)}{text(group)} | {prose(description)} |")
    doc.append("")
    coverage_questions = {
        key for _, row in model.obligations() for key in row.coverage_issues
    }
    design_questions = {key for rule in model.behaviors.values() for key in rule.issues}
    design_questions.update(
        key for feature in model.features.values() for key in feature.issues
    )
    design_questions.update(review.issue for review in model.reviews if review.issue)
    questions = {
        key: issue
        for key, issue in model.issues.items()
        if key not in coverage_questions or key in design_questions or issue.scenario
    }
    if questions:
        doc += ["## 接入前需确认", ""]
        for name, issue in questions.items():
            doc.append(
                f"- {record(issue.question, 'issues', name)} {text(issue.impact)}。"
            )
        doc.append("")
    doc += [
        "点击触发条件或信号名可查看对应的 JSON 记录。",
        "",
        " · ".join(
            [
                record("全部行为", "behaviors"),
                record("端口与位宽", "ports"),
                record("时钟与复位", "clock_reset"),
                record("设计依据", "sources"),
                f"[双向索引]({trace})",
            ]
        ),
        "",
    ]
    return doc


def match_text(match):
    def scalar(value):
        return text(json.dumps(value, ensure_ascii=False))

    if isinstance(match, Interval):
        return f"{match.low} 至 {match.high}（含两端）"
    if isinstance(match, ValueSet):
        return "{" + ", ".join(scalar(value) for value in match.values) + "}"
    if isinstance(match, Wildcard):
        return f"`{match.pattern}`（? 匹配 0 或 1）"
    if isinstance(match, Default):
        return "未匹配其他单次采样分档的值"
    if isinstance(match, Transition):
        return " → ".join(match_text(step) for step in match.steps)
    return scalar(match.value)


def cross_table(name, item, points, slots, cell):
    axes = item.axes(points)
    labels = distinct_labels({ref: slots[ref].label for axis in axes for ref in axis})

    def axis_label(ref):
        return link(ref, label=labels[ref])

    total = prod(map(len, axes))
    selected = sum(len(slot.combinations) for slot in item.bins.values())
    mode = "完整交叉" if item.mode == "full" else "选择性交叉"
    dimensions = " × ".join(link(point) for point in item.points)
    rows = [
        f"{mode}：{dimensions}。已列出 {selected}/{total} 个组合（含忽略和非法），不是实测覆盖率。",
        "",
    ]
    if item.scope:
        rows += [f"范围：{text(item.scope)}", ""]
    if any(isinstance(slots[ref].match, Transition) for axis in axes for ref in axis):
        rows += ["时序分档按最后一步所在的采样事件参与交叉。", ""]
    if len(axes) == 2 and max(map(len, axes)) <= 8 and selected == len(item.bins):
        cells = {
            tuple(slot.combinations[0]): f"{name}.{key}"
            for key, slot in item.bins.items()
        }
        left, right = axes
        title = f"{text(points[item.points[0]].expression)} ＼ {text(points[item.points[1]].expression)}"
        rows += [
            "| " + " | ".join([title, *map(axis_label, right)]) + " |",
            "|" + " --- |" * (len(right) + 1),
        ]
        for first in left:
            values = [axis_label(first)]
            for second in right:
                key = cells.get((first, second))
                values.append(" · ".join(cell(key)) if key else "未选")
            rows.append("| " + " | ".join(values) + " |")
        return rows
    if any(
        slot.policy == "cover" and len(slot.combinations) > 1
        for slot in item.bins.values()
    ):
        rows += ["同一计数档内的组合按“或”匹配，共用一个计数门槛，不要求逐个命中。", ""]
    rows += [
        "| 交叉分档 | 同次采样的组合 | 计划要求 | 目标 |",
        "| --- | --- | --- | --- |",
    ]
    for key, slot in item.bins.items():
        label, policy, target = cell(f"{name}.{key}")
        choices = " 或 ".join(
            " × ".join(map(axis_label, combination))
            for combination in slot.combinations
        )
        rows.append(f"| {label} | {choices} | {policy} | {target} |")
    return rows


def coverage_view(name, item, points, slots, trace, targets):
    """Show planned obligations, never measured hits or simulated results."""
    labels = distinct_labels(
        {f"{name}.{key}": slot.label for key, slot in item.bins.items()}
    )

    def requirement(slot):
        sources = "、".join(link(ref, trace) for ref in slot.sources)
        if slot.policy == "cover":
            detail = f"（补充依据：{sources}）" if sources else ""
            return f"至少 {slot.at_least} 次{detail}"
        status = "忽略" if slot.policy == "ignore" else "非法，命中须报告"
        return f"{status}：{text(slot.reason)}（{sources}）"

    def cell(key):
        slot = slots[key]
        label = marker(key) + link(key, trace, labels[key])
        target = targets(key) if slot.policy == "cover" else "—"
        return label, requirement(slot), target

    if isinstance(item, Cross):
        lines = []
        conditions = [points[point].iff for point in item.points] + [item.iff]
        sample = points[item.points[0]].sample
    else:
        lines = [f"统计对象：{text(item.expression)}。"]
        conditions = [item.iff]
        sample = item.sample
    lines.append(f"采样时机：{text(sample)}。")
    if any(conditions):
        lines.append(
            "仅在以下条件同时成立时采样："
            + "；".join(text(gate) for gate in dict.fromkeys(conditions) if gate)
            + "。"
        )
    basis = "、".join(link(ref, trace) for ref in (*item.sources, *item.behaviors))
    rows = [
        f"统计理由：{text(item.rationale)}",
        "",
        "".join(lines) + f"依据：{basis}。",
        "",
    ]
    if isinstance(item, Cross):
        return rows + cross_table(name, item, points, slots, cell)

    for temporal in (False, True):
        group = [
            (key, slot.match)
            for key, slot in item.bins.items()
            if isinstance(slot.match, Transition) == temporal
        ]
        if not group:
            continue
        if temporal:
            if rows[-1]:
                rows.append("")
            rows += [
                "时序分档（Transition Bin）在同一场景内连续采样，采样条件不成立时中断序列。",
                "",
                "| 时序分档 | 步骤类型 | 状态转移 | 附加约束 | 计划要求 | 目标 |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        else:
            rows += [
                "| 覆盖分档 | 分档类型 | 命中条件 | 计划要求 | 目标 |",
                "| --- | --- | --- | --- | --- |",
            ]
        for key, match in group:
            label, policy, target = cell(f"{name}.{key}")
            if temporal:
                steps = " → ".join(step.kind.capitalize() for step in match.steps)
                fields = [steps, match_text(match), text(match.guard or "—")]
            else:
                fields = [SINGLE_SAMPLE_TYPES[match.kind], match_text(match)]
            rows.append("| " + " | ".join([label, *fields, policy, target]) + " |")
    return rows


def render_views(model: VerificationModel, raw: str) -> dict[str, str]:
    module = model.module
    source, design, plan, trace = model_files(module)
    lines = key_lines(raw)
    refs = defaultdict(dict)
    by_scenario = defaultdict(list)
    investigations = defaultdict(list)
    slots = model.bins()
    bin_labels = distinct_labels({key: slot.label for key, slot in slots.items()})
    scenario_labels = distinct_labels(
        {key: scenario.title for key, scenario in model.scenarios.items()}
    )
    for target, row in model.obligations():
        if row.scenario:
            by_scenario[row.scenario].append((target, row))
        for key in (row.behavior_id, row.scenario, row.check, *row.coverage_issues):
            if key:
                refs[key][target] = None
        for ref in row.bins:
            refs[ref][target] = None
            slot = slots[ref]
            if isinstance(slot, CrossBin):
                for combination in slot.combinations:
                    for member in combination:
                        refs[member][target] = None

    def targets(key):
        return "、".join(link(name, plan) for name in refs[key]) or "待规划"

    def back(key):
        return link(key, trace, "记录")

    def record(label, *path):
        return link(f"L{lines[path]}", source, label)

    def behavior_link(name, label=None):
        feature = model.behaviors[name].feature
        if name in model.features[feature].highlights:
            return link(name, design, label)
        return record(label or name, "behaviors", name)

    def header(title):
        config = "，".join(
            [
                text(model.config),
                *(f"{text(key)}={number}" for key, number in model.parameters.items()),
            ]
        )
        intro = [
            f"\n# {module} {title}",
            "",
            f"配置：{config} · [设计]({design}) · [验证计划]({plan}) · [双向索引]({trace}) · [机器记录]({source})",
            "",
        ]
        if model.generation_status == "partial":
            intro += ["**本次 RTL 仅部分生成，结论不覆盖缺失部分。**", ""]
        return intro

    index = header("双向索引") + [
        "按 ID 查找。左侧跳到 JSON 定义行，右侧跳到对应文档。从[来源与引用](#sources)可查直接引用原文的覆盖项，也可沿预期行为反查相关覆盖项。",
        "",
        "| 机器记录 | 设计说明与依据 | 验证计划 |",
        "| --- | --- | --- |",
    ]

    def entry(key, path, design_ref="—", plan_ref="—"):
        label = text(
            path[-1] if path[0] in {"ports", "features", "connections"} else key
        )
        index.append(
            f"| {marker(key)}[{label}]({source}#L{lines[path]}) | {design_ref} | {plan_ref} |"
        )

    doc = design_view(model, record, plan, trace)
    entry("overview", ("overview",), link("overview", design, "概览"))
    feature_labels = distinct_labels(model.feature_paths())
    levels = {None: 0}
    children = defaultdict(list)
    for name, title in feature_labels.items():
        parent = model.features[name].parent
        levels[name] = levels[parent] + 1
        children[parent].append(name)
        entry(
            name,
            ("features", name),
            link(name, design, title),
            link(name, plan, "行为与场景"),
        )
    for name in model.connections:
        anchor = group_anchor("connections", name)
        entry(anchor, ("connections", name), link(anchor, design, name))
    source_behaviors = defaultdict(list)
    source_refs = defaultdict(list)
    coverage_refs = defaultdict(list)
    for name, definition in (model.coverpoints | model.crosses).items():
        for key in definition.sources:
            source_refs[key].append(link(name, plan))
        for key in definition.behaviors:
            coverage_refs[key].append(link(name, plan))
        if isinstance(definition, Cross):
            for point in definition.points:
                coverage_refs[point].append(link(name, plan))
    by_feature = defaultdict(list)
    for name, rule in model.behaviors.items():
        feature = rule.feature
        by_feature[feature].append(name)
        anchor = feature
        for key in rule.sources:
            source_behaviors[key].append(f"{link(feature)} → {link(name)}")
        if name in model.features[feature].highlights:
            anchor = name
        evidence = "、".join(link(key) for key in rule.sources)
        references = targets(name)
        if coverage_refs[name]:
            references += " · 相关覆盖：" + "、".join(coverage_refs[name])
        entry(
            name,
            ("behaviors", name),
            f"{link(anchor, design, feature_labels[feature])} · {evidence}",
            references,
        )
    entry("clock-reset", ("clock_reset",), link("clock-reset", design, "时钟与复位"))
    for name, port in model.ports.items():
        group = link(group_anchor("connections", port.group), design, port.group)
        entry(group_anchor("port", name), ("ports", name), group)
    for key, slot in slots.items():
        for source_id in slot.sources:
            source_refs[source_id].append(link(key, plan))
    for key, issue in model.issues.items():
        if issue.scenario:
            investigations[issue.scenario].append(key)
        for source_id in issue.sources:
            source_refs[source_id].append(link(key, plan))
    for review in model.reviews:
        for source_id in review.sources:
            source_refs[source_id].append(
                link(review_anchor(review), plan, review.pair)
            )

    def coverage_links(row):
        bins = "、".join(link(ref, label=bin_labels[ref]) for ref in row.bins)
        if not row.coverage_issues:
            return bins
        pending = "、".join(link(key) for key in row.coverage_issues)
        return (bins + "；" if bins else "") + f"统计条件待定：{pending}"

    def scenario_link(key):
        return link(key, label=scenario_labels[key])

    methods = {"simulation": "仿真", "formal": "形式化", "review": "审阅"}
    test = header("验证计划") + [
        "以下是验证计划，不是运行结果。正确性检查判断响应是否符合预期。并列的分档各自统计、分别达标，不要求同时命中。命中分档不代表检查通过。",
        "",
        "[按功能查漏](#features) · [按目标查看检查与分档](#targets)",
        "",
        marker("features"),
        "",
        "## 按功能查看：行为 × 场景",
        "",
        "L1 表示顶层功能，L2 表示下一级，依次类推。只列已评审的组合。未列出表示未评审，不等于不适用。点击目标查看检查与分档，点击评审理由查看原始判断。",
        "",
    ]
    planned = defaultdict(list)
    for target, row in model.obligations():
        method = methods[model.testpoints[target].method]
        planned[row.behavior_id, row.scenario].append(
            f"{link(target)}（{method}）· {link(row.check)}"
        )
    matrix = defaultdict(list)
    for position, review in enumerate(model.scenario_reviews):
        matrix[review.behavior].append((position, review))
    decisions = {"required": "必查，已规划", "excluded": "不适用", "unknown": "待确认"}
    for feature, title in feature_labels.items():
        section = model.features[feature]
        tag = f"L{levels[feature]}:{feature}"
        test += [
            marker(feature),
            "",
            f"### {text(title)}",
            "",
            f"{link(feature, trace, tag)} · {link(feature, design, '设计说明')}",
            "",
        ]
        if children[feature]:
            test += [
                "子功能："
                + "、".join(
                    link(key, label=model.features[key].title)
                    for key in children[feature]
                ),
                "",
            ]
        if section.issues:
            test += [
                "功能待确认：" + "、".join(link(key) for key in section.issues),
                "",
            ]
        if not by_feature[feature]:
            continue
        test += [
            "| 预期行为 | 场景 | 适用性与理由 | 目标与检查 |",
            "| --- | --- | --- | --- |",
        ]
        for behavior in by_feature[feature]:
            rule = model.behaviors[behavior]
            label = link(behavior, trace, rule.expect)
            for position, review in matrix[behavior]:
                decision = decisions[review.decision]
                basis = record(review.basis, "scenario_reviews", position, "basis")
                checks = "；".join(planned[behavior, review.scenario])
                if review.issue:
                    checks = link(review.issue)
                test.append(
                    f"| {label} | {scenario_link(review.scenario)} | {decision}：{basis} | {checks or '—'} |"
                )
            if checks := planned[behavior, None]:
                test.append(f"| {label} | 不指定场景 | 已规划 | {'；'.join(checks)} |")
            if rule.issues:
                test.append(
                    f"| {label} | — | 行为待确认 | {'、'.join(link(key) for key in rule.issues)} |"
                )
        test.append("")
    if model.scope_exclusions:
        test += [marker("exclusions"), "", "### 本次范围外的内容", ""]
        for position, exclusion in enumerate(model.scope_exclusions):
            reason = record(exclusion.reason, "scope_exclusions", position, "reason")
            ports = "、".join(text(port) for port in exclusion.ports)
            evidence = "、".join(link(key, trace) for key in exclusion.sources)
            test.append(f"- {ports + '：' if ports else ''}{reason}（{evidence}）")
            for key in exclusion.sources:
                source_refs[key].append(link("exclusions", plan, "范围排除"))
        test.append("")
    test += [marker("targets"), "", "## 验证目标", ""]
    for name, target in model.testpoints.items():
        test += [
            marker(name),
            "",
            f"### {text(target.goal)}",
            "",
            f"{link(name, trace)} · {target.priority} · {methods[target.method]}",
            "",
            "| 功能 | 场景 | 预期行为 | 正确性检查 | 覆盖分档（命中条件） | 关联 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        behaviors = {}
        for position, row in enumerate(target.bindings):
            behavior = row.behavior_id
            feature = model.behaviors[behavior].feature
            behaviors[behavior] = None
            scenario = scenario_link(row.scenario) if row.scenario else "—"
            coverage = coverage_links(row) or "—"
            line = lines["testpoints", name, "bindings", position, "check"]
            issues = "".join(
                " · " + link(issue) for issue in model.behaviors[behavior].issues
            )
            test.append(
                f"| {link(feature, label=feature_labels[feature])} | {scenario} | {behavior_link(behavior, model.behaviors[behavior].expect)}{issues} | {link(row.check)} | {coverage} | [原文]({source}#L{line}) |"
            )
        test.append("")
        entry(
            name,
            ("testpoints", name),
            "、".join(behavior_link(key) for key in behaviors),
            link(name, plan),
        )
    if not model.testpoints:
        test += ["所有行为尚待澄清，暂无可用验证目标。", ""]
    for section, title in [
        ("scenarios", "场景与步骤"),
        ("behaviors", "正确性检查"),
        ("coverpoints", "功能覆盖点与分档"),
        ("crosses", "交叉覆盖"),
        ("issues", "未决问题"),
    ]:
        records = getattr(model, section)
        if section == "behaviors":
            records = {key: rule for key, rule in records.items() if rule.checks}
        if not records:
            continue
        test += [f"## {title}", ""]
        if section == "crosses":
            test += [
                "交叉覆盖（CROSS）指定一起统计的覆盖点。交叉分档（Cross Bin）指定哪些组合算命中。各点必须在同一次采样中命中对应分档，不能跨次拼接。",
                "",
            ]
        for name, item in records.items():
            if section == "behaviors":
                related = behavior_link(name)
                evidence = "、".join(link(key, trace) for key in item.sources)
                test += [
                    f"### {text(item.expect)}",
                    "",
                    f"依据：{related} · {text(item.when)} · {text(item.timing)} · {evidence}",
                    "",
                ]
                transaction = item.transaction
                if transaction:
                    matching = {
                        "fifo": "按队首",
                        "id": "按 ID",
                        "reference": "按参考模型",
                    }[transaction.match]
                    pairs = "、".join(
                        f"{request} ↔ {response}"
                        for request, response in zip(
                            transaction.request_keys,
                            transaction.response_keys,
                            strict=True,
                        )
                    )
                    if pairs:
                        matching += f"（{pairs}）"
                    progress = link(f"{name}.{transaction.progress_check}")
                    test += [
                        f"{record('事务时序', section, name, 'transaction')}：{text(transaction_summary(transaction))}",
                        "",
                        f"- {text(matching)}匹配：{text(transaction.correlation)}",
                        f"- 从接收开始跟踪未完成请求：{progress}。",
                    ]
                    if transaction.cancel:
                        test.append(
                            f"- 撤销：{text(transaction.cancel.when)}；{text(transaction.cancel.effect)}"
                        )
                    test.append("")
                for method, check in item.checks.items():
                    key = f"{name}.{method}"
                    test += [
                        f"{marker(key)}{link(key, trace)} · {targets(key)}",
                        "",
                        f"{text(check.sample)}，观察 {text(check.observe)}。{text(check.compare)}。",
                        "",
                    ]
                    if check.implementation_hint:
                        test += [
                            f"实现建议（未执行）：{text(check.implementation_hint)}。",
                            "",
                        ]
                    entry(
                        key, (section, name, "checks", method), related, link(key, plan)
                    )
                continue
            heading = name
            if section == "scenarios":
                heading = f"{text(item.title)} · {name}"
            elif section in {"coverpoints", "crosses"}:
                kind = "普通分档" if section == "coverpoints" else "交叉分档"
                heading = f"{name} · {len(item.bins)} 个{kind}"
            test += [marker(name), "", f"### {heading}", ""]
            related = "—"
            if section == "scenarios":
                test += [f"前提：{text(item.given)}", ""]
                test.extend(
                    f"{index}. {text(step)}" for index, step in enumerate(item.steps, 1)
                )
                test.append("")
                for target, row in by_scenario[name]:
                    behavior = row.behavior_id
                    rule = model.behaviors[behavior]
                    expected = behavior_link(behavior, rule.expect)
                    coverage = coverage_links(row)
                    prefix = "；统计：" if row.bins else "；"
                    detail = prefix + coverage if coverage else ""
                    questions = "、".join(link(key) for key in rule.issues)
                    if questions:
                        detail += f"；待确认：{questions}"
                    test.append(
                        f"- {link(target)} · {link(row.check)}：{expected}{detail}。"
                    )
                for key in investigations[name]:
                    test.append(
                        f"- **仅调查，不判对错。** {link(key)}：{text(model.issues[key].observe)}。"
                    )
            elif section in {"coverpoints", "crosses"}:
                related = "、".join(
                    link(key) for key in (*item.sources, *item.behaviors)
                )
                test += coverage_view(
                    name, item, model.coverpoints, slots, trace, targets
                )
                if coverage_refs[name]:
                    test += ["", "参与交叉：" + "、".join(coverage_refs[name])]
            else:
                related = (
                    "、".join(
                        behavior_link(key)
                        for key, rule in model.behaviors.items()
                        if name in rule.issues
                    )
                    or "—"
                )
                kind = {
                    "conflict": "规格与实现冲突",
                    "unspecified": "实现路径缺少规格说明",
                    "question": "待确认",
                }[item.kind]
                test += [
                    f"**{kind}**：{text(item.question)} 影响：{text(item.impact)}。关闭条件：{text(item.resolve)}。"
                ]
                if related != "—":
                    test += ["", f"涉及行为：{related}。"]
                if item.ports:
                    test += [
                        "",
                        "涉及端口："
                        + "、".join(record(port, "ports", port) for port in item.ports)
                        + "。",
                    ]
                if item.scenario:
                    test += [
                        "",
                        "调查步骤：" + scenario_link(item.scenario) + "。",
                    ]
                if item.sources:
                    test.append("")
                    for key in item.sources:
                        evidence = model.sources[key]
                        role = SOURCE_ROLES[evidence.kind]
                        test.append(
                            f"- {role} {link(key, trace)}：{text(evidence.basis)}"
                        )
            reverse = (
                f" · {targets(name)}" if refs[name] and section != "scenarios" else ""
            )
            test += ["", f"{back(name)}{reverse}", ""]
            entry(
                name,
                (section, name),
                related,
                "、".join([link(name, plan), *coverage_refs[name]]),
            )
            if section in {"coverpoints", "crosses"}:
                for slot, definition in item.bins.items():
                    key = f"{name}.{slot}"
                    basis = "、".join(link(ref) for ref in (name, *definition.sources))
                    entry(key, (section, name, "bins", slot), basis, link(key, plan))
    if model.reviews:
        entry("reviews", ("reviews",), plan_ref=link("reviews", plan, "候选评审"))
        test += [
            marker("reviews"),
            "",
            "## 附录：候选评审",
            "",
            "| 对象 | 评审依据 | 处理方式 |",
            "| --- | --- | --- |",
        ]
        for position, review in enumerate(model.reviews):
            subject = record(review.subject, "reviews", position, "subject")
            evidence = "、".join(link(key, trace) for key in review.sources)
            if review.plan:
                disposition = "适用：" + link(review.plan.target)
                if review.plan.scenario:
                    disposition += " · " + scenario_link(review.plan.scenario)
                disposition += " · " + link(review.plan.check)
                if coverage := coverage_links(review.plan):
                    disposition += " · " + coverage
            elif review.issue:
                disposition = "待确认：" + link(review.issue)
            else:
                disposition = "排除"
            test.append(
                f"| {marker(review_anchor(review))}{subject} | {text(review.basis)}（{evidence}） | {disposition} |"
            )
        test.append("")
    index += [
        "",
        marker("sources"),
        "",
        "## 来源与引用",
        "",
        "| 来源 | 文件与行号 | 原文要点 | 功能与预期行为 | 覆盖项、问题、评审与排除 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for name, evidence in model.sources.items():
        ranges = "、".join(
            str(start) if start == end else f"{start}–{end}"
            for start, end in evidence.ranges
        )
        location = f"{text(evidence.path)}：{ranges}"
        if evidence.locator:
            location += f"（{text(evidence.locator)}）"
        label = f"{marker(name)}{record(name, 'sources', name)} · {SOURCE_ROLES[evidence.kind]}"
        behaviors = "、".join(source_behaviors[name]) or "—"
        references = "、".join(source_refs[name]) or "—"
        index.append(
            f"| {label} | {location} | {text(evidence.basis)} | {behaviors} | {references} |"
        )
    identity = f"<!-- {source} sha256:{hashlib.sha256(raw.encode()).hexdigest()} -->"
    return {
        filename: stamped("\n".join([*parts, "", identity]))
        for filename, parts in ((design, doc), (plan, test), (trace, index))
    }
