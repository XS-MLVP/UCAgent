"""Render human delivery views from the same evidence retained in the JSON report."""

from html import escape
import json
import posixpath
from pathlib import Path
import re
from urllib.parse import quote, urlsplit

from jinja2 import Environment, FileSystemLoader, StrictUndefined


SUMMARY_START = "<!-- toffee-ut-summary:start -->"
SUMMARY_END = "<!-- toffee-ut-summary:end -->"
SUMMARY_JSON = "docs/delivery-summary.json"
REPORT_TEMPLATE = Path(__file__).resolve().parents[1] / "templates/project/docs/Report.md.j2"
WORKSPACE_README_START = "<!-- toffee-ut-workspace-readme:start -->"
WORKSPACE_README_END = "<!-- toffee-ut-workspace-readme:end -->"


def render_report_template(dut):
    """Render the canonical report shell from the packaged project template."""
    template_root = REPORT_TEMPLATE.parents[1]
    environment = Environment(loader=FileSystemLoader(template_root), undefined=StrictUndefined,
                              keep_trailing_newline=True, autoescape=False)
    return environment.get_template("docs/Report.md.j2").render(DUT=dut)


def render_workspace_readme(dut, project, layout, inventory):
    """Render navigation using registered project paths and inventoried source material."""
    project = Path(project)
    entries = [
        (project, "ToffeeUT 验证工程。"),
        (project / "docs/Report.md", "验证报告，包含本轮结论、检查进度、覆盖率和逐例问题入口。"),
        (project / SUMMARY_JSON, "与报告对应的机器摘要。"),
        (project / "workspace.json", "DUT、环境、用例和规格的路径登记。"),
        (project / "conftest.py", "pytest 夹具与插件的统一注册入口。"),
        (project / "pytest.ini", "测试发现与运行配置。"),
        (project / layout['environment'], "Toffee 测试环境。"),
        *[(project / path, "pytest 用例入口。") for path in layout['tests']],
        *[(project / path, "设计需求、来源、功能分组与检查点。") for path in layout['design_specs']],
        *[(project / path, "验证场景、比较判据、完成条件与计划矩阵。") for path in layout['verification_specs']],
        (project / "docs/reviews", "静态分析、阶段审阅和覆盖缺口的当前记录。"),
        (project / "docs/bugs", "逐例问题报告，按 open、closed 管理。"),
        (project / "dut" / dut, "编译后的原生 DUT 包。"),
        (project / "results/input_inventory.json", "原始资料与 RTL 输入清单。"),
        (project / "results", "按运行 ID 保存的回执、用例结果、日志和覆盖产物。"),
        *[(Path(path), "输入 RTL 源文件。") for path in sorted(inventory['rtl'])],
        *[(Path(path), "输入需求或接口资料。") for path in sorted(inventory['documents'])],
    ]
    template_root = REPORT_TEMPLATE.parents[2] / "workspace"
    environment = Environment(loader=FileSystemLoader(template_root), undefined=StrictUndefined,
                              keep_trailing_newline=True, autoescape=False)
    rows = [("[" + _text(path.as_posix()) + "](" + quote(path.as_posix(), safe="/") + ")", description)
            for path, description in dict.fromkeys(entries)]
    return environment.get_template("README.md.j2").render(
        DUT=dut, entries=rows, report_url=quote((project / "docs/Report.md").as_posix(), safe="/"))


def validate_markdown_headings(text, artifact):
    """Require a blank line above and below every Markdown heading in a fixed report."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not re.match(r"^#{1,6} +\S", line):
            continue
        if (index == 0 or lines[index - 1].strip()
                or index + 1 == len(lines) or lines[index + 1].strip()):
            raise ValueError(
                f"{artifact}:{index + 1} 的标题前后必须各留一空行。"
                "请用 UTProject(action=\"summary\") 重新生成报告，再补齐模板区外人工说明的空行。")


def validate_report(text, dut, *, expected_summary=None):
    """Validate the canonical report title, owned summary, and Markdown heading layout."""
    artifact = "docs/Report.md"
    lines = text.decode("utf-8").splitlines() if isinstance(text, bytes) else text.splitlines()
    title = f"# {dut} 单元验证报告"
    if len(lines) < 3 or lines[0] != "" or lines[1] != title:
        raise ValueError(
            f"{artifact} 必须以独立空行和标题 {title!r} 开始。"
            "请将报告首行留空、第二行恢复为该标题，随后留一空行并重新汇总。")
    raw = text.decode("utf-8") if isinstance(text, bytes) else text
    bounds = summary_block_slice(raw.encode("utf-8"))
    if bounds is None:
        raise ValueError(f"{artifact} 缺少唯一的 ToffeeUT 摘要边界，请恢复 "
                         f"{SUMMARY_START} 和 {SUMMARY_END}，随后调用 UTProject(action=\"summary\")。")
    block = raw.encode("utf-8")[bounds]
    if expected_summary is not None and block != expected_summary:
        raise ValueError(f"{artifact} 的 ToffeeUT 摘要与当前证据不一致，请调用 UTProject(action=\"summary\")。")
    validate_markdown_headings(raw, artifact)
    return True


def validate_workspace_readme(text, dut, project, artifact="README.md", *, expected_text=None):
    """Check the generated workspace navigation page before publishing or reusing it."""
    raw = text.decode("utf-8") if isinstance(text, bytes) else text
    start = raw.find(WORKSPACE_README_START)
    end = raw.find(WORKSPACE_README_END)
    if (start < 0 or end < start or raw.count(WORKSPACE_README_START) != 1
            or raw.count(WORKSPACE_README_END) != 1):
        raise ValueError(
            f"{artifact} 的 ToffeeUT 导航内容缺失或格式不符。"
            "请调用 UTProject(action=\"scaffold\") 重新生成工作区目录说明。")
    block = raw[start:end + len(WORKSPACE_README_END)]
    if expected_text is not None and raw != expected_text:
        raise ValueError(
            f"{artifact} 的固定目录说明与工作区登记不一致。"
            "请调用 UTProject(action=\"scaffold\") 根据当前工程路径和输入清单重新生成。")
    report_url = quote((Path(project) / 'docs/Report.md').as_posix(), safe='/')
    results_url = quote((Path(project) / 'results').as_posix(), safe='/')
    if (f"# {dut} 验证工作区" not in block or f"]({report_url})" not in block
            or f"]({results_url})" not in block):
        raise ValueError(f"{artifact} 缺少 Report.md 或 results/ 的关键路径。")
    validate_markdown_headings(block, artifact)
    return True


def summary_block_slice(text: bytes) -> slice | None:
    """Locate the complete generated block; distinguish an unwritten report from damaged markers."""
    start, end = SUMMARY_START.encode(), SUMMARY_END.encode()
    if start not in text and end not in text:
        return None
    if text.count(start) != 1 or text.count(end) != 1 or text.index(start) > text.index(end):
        raise ValueError(f"汇总起止标记格式有误，请在 docs/Report.md 恢复唯一且顺序正确的 "
                         f"{SUMMARY_START} 和 {SUMMARY_END}，再调用 UTProject(action=\"summary\")。")
    return slice(text.index(start), text.index(end) + len(end))


def machine_summary(data):
    """Serialize the complete delivery projection deterministically for publication and audit."""
    return (json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True,
                       separators=(",", ":")) + "\n").encode("utf-8")


def _text(value):
    """Keep evidence literal in Markdown text, tables, summaries and link labels."""
    if value is None:
        value = "not recorded"
    elif isinstance(value, bool):
        value = json.dumps(value)
    elif isinstance(value, dict):
        return "; ".join(f"{_text(k)}: {_text(v)}" for k, v in sorted(value.items())) or "—"
    elif isinstance(value, list):
        return ", ".join(map(_text, value)) or "—"
    return escape(str(value)).translate(str.maketrans({
        "`": "&#96;", "|": "&#124;", "[": "&#91;", "]": "&#93;",
        "*": "&#42;", "_": "&#95;", "~": "&#126;", "\\": "&#92;",
        "#": "&#35;", "\r": "&#13;", "\n": "<br>",
    }))


def _excerpt(text, limit):
    """Keep the context and terminal diagnostic in a bounded human preview."""
    if len(text) <= limit:
        return _text(text)
    half = limit // 2
    return _text(text[:half]) + " … (see cases.json) … " + _text(text[-half:])


def report_link(data, path, label=None, *, workspace=False):
    """Link workspace files and HTTP(S) sources; display malformed or external paths as text."""
    path = str(path)
    if label is None and path.startswith(data['provenance']['project_root'] + '/'):
        label = posixpath.relpath(path, data['provenance']['project_root'])
    label = _text(path if label is None else label)
    if not path or path.startswith("//") or "\\" in path or any(ord(ch) < 32 for ch in path):
        return label
    try:
        url = urlsplit(path)
    except ValueError:
        return label
    if url.scheme:
        if not workspace or url.scheme not in {"http", "https"} or not url.netloc:
            return label
        target = quote(path, safe="/:?#&=%")
    else:
        provenance = data["provenance"]
        base = provenance["workspace_root"] if workspace else provenance["project_root"]
        filename, separator, fragment = path.partition("#") if workspace else (path, "", "")
        absolute = posixpath.normpath(posixpath.join(base, filename))
        if posixpath.commonpath((absolute, provenance["workspace_root"])) != provenance["workspace_root"]:
            return label
        relative = posixpath.relpath(absolute, posixpath.join(provenance["project_root"], "docs"))
        target = quote(relative, safe="/")
        if separator:
            target += "#" + quote(fragment, safe="")
    return "[" + label + "](" + target + ")"


def render_summary(data):
    """Render the owned Markdown block, indexing full evidence instead of inlining it."""
    cases = data["case_details"]
    contracts = data["contracts"]
    provenance = data["provenance"]
    issues = data["issues"]
    issue_problems = data.get("issue_problems", [])
    case_ids = {node: index for index, node in enumerate(sorted(cases), 1)}

    def case_refs(nodes):
        """Point table cells at exact run-local cases without repeating long nodeids."""
        return ", ".join(f"[C{case_ids[node]}](#case-{case_ids[node]})" for node in nodes) or "—"

    lines = [SUMMARY_START, "", "## ToffeeUT 验证结果", "",
             f"**交付状态：{_text(data['status'])}**", "",
             f"- 本轮运行：{report_link(data, data['run'])}",
             f"- 全量选择：{_text(data['full_selection'])}；请求种子：{_text(data['requested_seed'])}",
             "- 工作区说明：" + report_link(data, "README.md", "README.md", workspace=True),
             "- 机器摘要：" + report_link(data, SUMMARY_JSON, "delivery-summary.json"), "",
             "用例按 pytest 精确节点 ID 统计。功能候选的筛选标签不证明已实现或已检查。退出码为 0、覆盖点命中或流程完成都不代表 DUT 硬件验收通过。", "",
             "| 用例范围 | 总数 | 原始结果 |", "|---|---:|---|"]
    for population in ("all", "functional", "selftest"):
        counts = data["case_counts"][population]
        label = {"all": "全部用例", "functional": "功能候选", "selftest": "设施自检"}[population]
        lines.append(f"| {label} | {_text(counts['total'])} | {_text(counts['outcomes'])} |")
    progress = data['progress']
    percent = f"{progress['percent']:.2f}%" if progress['planned'] else '—'
    reports = {f"BUG-{issue['bug']}-CASE-{issue['case']}": issue['path'] for issue in issues if 'bug' in issue}
    coverage = data['functional_coverage']
    lines.extend(['', '### FG / FC / CK 验证进度', '',
                  f"FG：{progress['groups']}；FC：{progress['functions']}；CK：{progress['checkpoints']} "
                  f"（{_text(progress['checkpoint_results'])}）。", '',
                  f"**已比较：{progress['compared']} / {progress['planned']} 个计划项（{percent}）** · "
                  f"{_text(progress['cell_results'])}。每个矩阵项只计一次，失败项仍计入。", '',
                  '| FG | FC / 引理对象 | CK | 检查内容 | 已比较 / 计划 | 结果 | Toffee 覆盖 | 失败 CASE |',
                  '|---|---|---|---|---:|---|---|---|'])
    details = []
    for key, point in sorted(data['checkpoints'].items(), key=lambda p: (p[1]['group'] or '', p[1]['requirement'] or '', p[0])):
        links = []
        for item in point['coverage']:
            label = f"{item['instance']} / {item['item']}"
            if item['bin']:
                label += ' / ' + item['bin']
            if not item['hit']:
                label += ' (unhit)'
            links.append(report_link(data, coverage['report'], label))
        related = ', '.join(report_link(data, reports[c], c) for c in point['cases'])
        if point['unmapped_failures']:
            review = '复核同场景中未归入失败矩阵项的失败用例：' + case_refs(point['unmapped_failures'])
            related = f'{related}；{review}' if related else review
        ratio = f"{point['compared']} / {point['planned']}" if point['planned'] else '—'
        basis = [point['requirement']] if point['requirement'] else []
        if point.get('lemma'):
            basis.append(f"{point['lemma']} @ {point['target']}")
        description = point['comparison'] or f"{point['layer']}: {point['reason']}"
        lines.append('| ' + ' | '.join((_text(point['group'] or '—'), _text(basis), _text(key),
                      _excerpt(description, 160), ratio, point['status'], ', '.join(links) or '—',
                     related or '—')) + ' |')
        details.extend(['', f"<details><summary>{_text(key)} · {_text(point['results'])}</summary>", '',
                        '| 场景 | 矩阵项 | 检查内容 | 计划状态 | 比较结果 |', '|---|---|---|---|---|'])
        for cell in point['cells']:
            row = data['matrix'][cell]
            results = ', '.join(case_refs([node]) + ': ' + _text(result)
                                for node, result in sorted(row['comparisons'].items()))
            plan = row['status'] if row['status'] == 'planned' else row['status'] + ': ' + row['reason']
            values = (row['scenario'], cell, row['outcome'], plan)
            details.append('| ' + ' | '.join(map(_text, values)) + ' | ' + (results or '—') + ' |')
        details.extend(['', '</details>'])
    lines.extend(details)
    lines.extend(["", "### 验证范围与证据缺口", ""])
    gaps = [(title, data[field]) for title, field in (
        ("问题", "problems"), ("未覆盖场景", "missing_scenarios"),
        ("依据未确认的需求", "unconfirmed_requirements"), ("范围排除项", "scope_exclusions"),
        ("静态检查候选", "static_candidates")) if data[field]]
    for field, title in (('missing_checkpoints', '未命中的必测 CK'), ('missing_hazards', '未承接或未命中的必测 Hazard'),
                         ('unknown_checkpoints', '未声明的覆盖关联')):
        if coverage.get(field):
            gaps.append((title, coverage[field]))
    if coverage['state'] == 'unattributed_hits':
        gaps.append(('功能用例的命中不足以达标的覆盖组',
                     [group['instance'] for group in coverage['groups'] if not group['case_goals_met']]))
    lines.extend(f"- {title}: {_text(value)}" for title, value in gaps)
    for node, findings in sorted(data.get('weak_assertions', {}).items()):
        first = findings[0]
        lines.append(f"- {case_refs([node])} 不能作为通过证据：{_text(first['source'])}（{_text(first['kind'])}）。")
    for issue in data.get('specification_issues', ())[:12]:
        lines.append(f"- 规格来源：{_text(issue['error'])} {_text(issue['next_action'])}")
    if data.get("allowed_freedom_requirements"):
        lines.append("- 已确认允许自由度的需求（按允许集合/窗口校验，不阻塞）："
                     + _text(data["allowed_freedom_requirements"]))
    ledger = data.get("epistemic_ledger")
    if isinstance(ledger, dict) and ledger.get("has_epistemic"):
        counts = ledger["counts"]
        lines.extend(["", "### 语义状态与核验台账", "",
                      "| 类别 | 数量 | 需求 ID |", "|---|---:|---|"])
        labels = (
            ("requirement", "[设计要求] confirmed"),
            ("allowed-freedom-confirmed", "[明确允许的自由] confirmed（不阻塞）"),
            ("impl-fact-pending", "[实现事实-待确认] inferred"),
            ("allowed-freedom-pending", "[明确允许的自由] 待确认"),
            ("conflict", "[冲突] open"),
            ("unknown", "[未知] open"),
            ("legacy-confirmed", "未细分类 confirmed"),
            ("legacy-inferred", "未细分类 inferred"),
            ("legacy-open", "未细分类 open"),
        )
        for key, label in labels:
            if counts.get(key):
                lines.append(f"| {label} | {counts[key]} | {_text(', '.join(ledger['items'][key]))} |")
    spec_ledger = data.get("spec_ledger")
    if isinstance(spec_ledger, dict) and spec_ledger.get("entries"):
        lines.extend(["", "动态台账（" + report_link(data, spec_ledger["path"]) + "，不改变设计规格 basis 结论）：", "",
                      "| 条目 | 动态状态 | 依据 / 证据 | 说明 |", "|---|---|---|---|"])
        for entry in spec_ledger["entries"]:
            lines.append("| " + " | ".join((_text(entry["id"]), _text(entry["status"]),
                         _text(entry.get("evidence") or entry.get("source") or "—"),
                         _text(entry.get("note") or "—"))) + " |")
    tier_summary = data.get("tier_summary")
    if isinstance(tier_summary, dict) and tier_summary:
        lines.extend(["", "### 分层测试矩阵（L0 → L3）", "",
                      "| 层级 | 场景数 | 计划单元 | PASS | FAIL | UNCERTAIN | MISSING |", "|---|---:|---:|---:|---:|---:|---:|"])
        for tier in ("L0", "L1", "L2", "L3"):
            if tier in tier_summary:
                row = tier_summary[tier]
                lines.append(f"| {tier} | {row['scenarios']} | {row['cells']} | {row['PASS']} | {row['FAIL']} | "
                             f"{row['UNCERTAIN']} | {row['MISSING']} |")
    op_summary = data.get("operation_summary")
    if isinstance(op_summary, list) and op_summary:
        lines.extend(["", "业务操作覆盖：" + "；".join(
            f"{_text(row['id'])}({row['cells']} 单元)" for row in op_summary) + "。"])
    hz_summary = data.get("hazard_summary")
    if isinstance(hz_summary, list) and hz_summary:
        lines.extend(["", "并发与例外矩阵覆盖：" + "；".join(
            f"{_text(row['id'])}[{_text(row['status'])}]({row['cells']} 单元)" for row in hz_summary) + "。"])
    contract_checks = data.get("contract_checks")
    if isinstance(contract_checks, dict) and contract_checks:
        lines.extend(["", "### 不变量与通道契约检查", "",
                      "| 标识 | 类型 | 必验 | 结果 | 节点 |", "|---|---|---|---|---|"])
        for key, entry in sorted(contract_checks.items()):
            nodes = case_refs(sorted(entry["results"])) if entry.get("results") else "—"
            required = "是" if entry.get("required") else "否"
            lines.append(f"| {_text(key)} | {_text(entry['kind'])} | {required} | {_text(entry['status'])} | {nodes} |")
    lemmas = data.get('lemma_results', {})
    if lemmas:
        lines.extend(['', '### 约束引理核验', '', '| 引理 | 处置 | 本轮结果 | 目标或移交原因 | 节点 | 失败 CASE |',
                      '|---|---|---|---|---|---|'])
        for key, result in sorted(lemmas.items()):
            detail = result.get('evidence') or '—'
            if card := result.get('card'):
                key = f"{key}@{card['version']} ({card['pack']}@{card['pack_version']})"
                detail = {target: {ck: result['checkpoints'][ck] for ck in ids}
                          for target, ids in result['targets'].items()}
            nodes = case_refs(result['nodeids']) if result.get('nodeids') else '—'
            related = ', '.join(report_link(data, reports[c], c) for c in result.get('cases', ()))
            lines.append(f"| {_text(key)} | {result['disposition']} | {result['status']} | {_text(detail)} | {nodes} | {related or '—'} |")
    matrix_gaps = data.get("matrix_gaps", [])
    if matrix_gaps:
        lines.append("- 必须比较但仍缺失的矩阵项：" + _text(matrix_gaps))
    if data["unregistered_cases"]:
        lines.append("- 缺少原生 DUT 登记的用例：" + case_refs(data["unregistered_cases"]))
    if (not gaps and not matrix_gaps and not data["unregistered_cases"]
            and not any(v['disposition'] == 'APPLIES' and v['status'] != 'PASS' for v in lemmas.values())):
        lines.append("未发现未覆盖场景、未解决的范围问题或登记问题。")
    native = data["native_coverage"]
    score = f"{coverage['coverage']:.2f}%" if coverage.get('coverage') is not None else '—'
    lines.extend(["", f"Toffee 功能覆盖率：{score}。覆盖检查达标：{_text(coverage['covered'])}。"
                  f"原生覆盖是否必需：{_text(native['required'])}；审阅状态：{_text(native['review']['state'])}。",
                   "", "| 原生指标 | 采集状态 | 命中 / 总数 | 零命中点 | 原始覆盖率 | 有效覆盖率 | 有依据排除 | 可选缺口 | 目标 |",
                   "|---|---|---:|---:|---:|---:|---:|---:|---|"])
    for metric in ("line", "branch", "toggle"):
        row = native[metric]
        policy = native["targets"][metric]
        raw, effective = row["coverage"], policy["effective_coverage"]
        threshold = policy["threshold"]
        goal = "—" if threshold is None else f"{threshold:g}% ({_text(policy['state'])})"
        metric_name = {"line": "行覆盖", "branch": "分支覆盖", "toggle": "翻转覆盖"}[metric]
        lines.append("| " + " | ".join((metric_name, _text(row["state"]), f"{row['hit']} / {row['found']}",
                     str(row["found"] - row["hit"]), f"{raw:.2f}%" if raw is not None else "—",
                     f"{effective:.2f}%" if effective is not None else "—", str(policy["justified_points"]),
                     str(policy["optional_points"]), goal)) + " |")
    artifacts = dict.fromkeys([*data["coverage_artifacts"], *native.get("artifacts", [])])
    if artifacts:
        lines.extend(["", "覆盖率产物：" + "；".join(report_link(data, path) for path in artifacts)])
    lines.extend(["", "### 场景与用例追溯", "",
                  "每行对应一个计划合同。关联项是带场景标签且 call 阶段通过或失败的非自检用例，并不证明 DUT 已原生执行或检查了每个字段。原始用例结果不等于需求结论，同一用例可关联多个场景。", "",
                  "维护中的合同：" + report_link(data, contracts["design_path"], "设计规格") + "；"
                  + report_link(data, contracts["verification_path"], "验证计划") + "；"
                  + report_link(data, "docs/reviews/", "人工审阅") + "。", "",
                  "| 场景 | 需求 / 依据 | 来源 | 范围 / 原因 | call 阶段用例 | 原始结果 |",
                  "|---|---|---|---|---|---|"])
    for scenario, contract in sorted(contracts["scenarios"].items()):
        observed = data["scenarios"][scenario]
        requirement = contracts['requirements'].get(contract.get('requirement'))
        scope = _text(contract["status"])
        if contract.get("reason"):
            scope += " / " + _text(contract["reason"])
        if requirement:
            basis = requirement['basis'] + (f" / {requirement['epistemic']}" if requirement.get('epistemic') else '')
            subject, source = contract['requirement'], report_link(data, requirement['source'], workspace=True)
        else:
            subject = contract['checkpoint']
            point = data['checkpoints'][subject]
            basis, source = point['lemma'], _text(point['target'])
        lines.append("| " + " | ".join((_text(scenario), _text(subject) + " / " + _text(basis), source, scope,
                     case_refs(observed["nodeids"]) if observed["nodeids"] else "没有记录到匹配的 call 阶段候选用例",
                     _text(observed["outcomes"]))) + " |")
    lines.extend(["", "### Bug 与逐例问题记录", "",
                  f"失败用例数：{len(data['failing_nodes'])}；本轮问题记录数：{len(issues)}。"])
    if issues:
        lines.extend(["", "BUG 编号用于归组疑似相关用例，共用 BUG 编号不代表根因已经确认，也不能作为独立根因数量。当前每个失败节点 ID 都对应一份 open CASE 报告。", "",
                      "| 问题报告 | BUG / CASE | 分类 | 状态 | 来源需求 | 用例 |",
                      "|---|---|---|---|---|---|"])
        for issue in issues:
            identity = " / ".join(value for value in (issue.get("bug"), issue.get("case")) if value) or "—"
            lines.append("| " + " | ".join((report_link(data, issue["path"]), _text(identity),
                         _text(issue["classification"]), _text(issue["state"]),
                         _text(issue.get('checkpoint') or issue.get('requirement')), case_refs(issue["nodeids"]))) + " |")
    if issue_problems:
        lines.extend(["", "失败用例的问题报告诊断（分诊与交付验收仍受阻）：", ""])
        lines.extend("- " + _text(problem) for problem in issue_problems)
    if data["unclassified_failures"]:
        lines.extend(["", "尚未归因的失败用例：" + case_refs(data["unclassified_failures"])])
    conflicts = data.get("targeted_conflicts", [])
    if conflicts:
        lines.extend(["", "与全量结果冲突的定向运行：下列定向结果与全量运行使用相同源码、原生构建和种子。它不计入全量统计，在新的全量结果覆盖相同选择之前会阻止 PASS。", ""])
        lines.extend("- " + _text(row["nodeid"]) + " — " + _text(row["status"]) + " in "
                     + report_link(data, row["run"]) + "；全量 " + _text(row["full_status"]) + " 来自 "
                     + report_link(data, row["full_run"]) for row in conflicts)
    if data['rca_warnings']:
        lines.extend(['', '已忽略的根因分析标注：' + _text(data['rca_warnings'][:12])])
    if data['rca']:
        lines.extend(['', '### 跨 CASE 假设（可选根因分析）', '',
                      '| 编号 | 关联 CASE | 失败检查点 | 假设 | 证据与限制 | 下一项实验 |',
                      '|---|---|---|---|---|---|'])
        for key, row in sorted(data['rca'].items()):
            links = ', '.join(report_link(data, reports[c], c) for c in row['related_cases'])
            lines.append('| ' + ' | '.join((_text(key), links, _text(row['failed_checks']), _text(row['hypothesis']),
                                             _text(row['evidence']), _text(row['next_action']))) + ' |')
    lines.extend(["", "### 逐例运行详情", "",
                  "按精确 nodeid 在 " + report_link(data, data['run'] + '/cases.json', 'cases.json')
                  + " 中查看完整阶段字段、采集文本和截断计数。场景标签引用上方计划合同。本轮回执不证明实现状态、判据独立性、激励已接受或逐 UID 义务已完成。采集消息不会被解析为比较、完成状态或有效种子证据。波形链接也不证明波形已分析或文件仍可用。", ""])
    for node, index in case_ids.items():
        case = cases[node]
        lines.extend([f'<a id="case-{index}"></a>', "",
                      f"<details><summary>C{index} · {_text(case['status'])} · {_text(node)}</summary>", "",
                      f"- 设施自检：{_text(case['selftest'])}；角色：{_text(case.get('roles'))}；"
                      f"场景标签：{_text(case['scenarios'])}",
                      "- 声明的原生种子：" + _text(case.get("declared_native_seed"))
                      + "；回执未证明实际生效的原生种子。"])
        for identity in case.get("native_duts", []):
            builds = [build["build_id"] for build in provenance["native_builds"] if identity in build["native_duts"]]
            lines.append("- 原生 DUT：" + _text(identity) + "；匹配的构建 ID：" + _text(builds))
        if not case.get("native_duts"):
            lines.append("- 未登记原生 DUT，不推定该用例获得原生执行证明。")
        for wave in case.get("waveforms", []):
            lines.append("- 波形：" + report_link(data, wave["path"]) + "；DUT：" + _text(wave["native_dut"]))
        if case.get("waveform_errors"):
            lines.append("- 波形采集诊断：" + _text(case["waveform_errors"]))
        associated = [report_link(data, issue["path"]) for issue in issues if node in issue["nodeids"]]
        if associated:
            lines.append("- 关联问题：" + "；".join(associated))
        lines.extend(["", "| 阶段 | 结果 | 耗时（秒） | wasxfail |", "|---|---|---:|---|"])
        for phase in ("setup", "call", "teardown"):
            row = case["phases"].get(phase, {})
            lines.append("| " + " | ".join(_text(value) for value in (
                phase, row.get("outcome"), row.get("duration"), row.get("wasxfail"))) + " |")
        for phase in ("setup", "call", "teardown"):
            row = case["phases"].get(phase, {})
            if row.get("failure"):
                lines.extend(["", f"**{_text(phase)} 阶段失败：**" + _excerpt(row["failure"], 600)])
            if row.get("uncertain"):
                lines.extend(["", f"**{_text(phase)} 阶段结论不确定：**" + _text(row["uncertain"])])
            if "captured_diagnostics" in row:
                capture = row["captured_diagnostics"]
                sections = capture["sections"]
                lines.extend(["", f"**{_text(phase)} 阶段运行时采集诊断，不构成独立证明：**"
                              f"保留 {len(sections)} 个片段；省略片段数：{_text(capture['omitted_sections'])}；"
                              f"省略字符数：{_text(capture['omitted_chars'])}。"])
                if sections:
                    part = sections[0]
                    lines.append("首个片段（" + _text(part['name']) + "；保留/原始字符数："
                                 + _text(part['retained_chars']) + "/" + _text(part['original_chars'])
                                 + "；采集时截断：" + _text(part['truncated']) + "）：" + _excerpt(part['text'], 320))
        lines.extend(["", "</details>", ""])
    lines.extend(["### 运行来源与原始产物", "",
                  "- 记录的运行环境：" + _text(provenance["runtime"]),
                  "- 记录的用例选择：" + _text(provenance["selection"]),
                  f"- 记录的退出码：{_text(provenance['returncode'])}（不是硬件验收结论）",
                  "- 源码映射身份：" + _text(provenance["source_identity"]), "",
                  "回执和清单保留源码哈希与构建身份。请求种子或声明种子相同，不能证明不同版本的原生激励完全相同。", ""])
    lines.extend("- " + report_link(data, path) for path in provenance["raw_artifacts"])
    lines.extend(["", SUMMARY_END])
    return "\n".join(lines)
