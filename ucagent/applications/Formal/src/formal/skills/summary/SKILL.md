---
name: summary
description: 通过脚本把最终总结写入 .formal_records.yaml 的 summary 字段，并由系统自动渲染 05 总结文档。
---

# Formal Summary

Markdown 排版契约：本技能生成、维护或展示的任何 Markdown 中，每个 `#` 到 `######` 标题前后各保留一个空行；标题前置空行没有例外：文件开头的标题、Markdown 示例围栏内首个标题和 `<a id="..."></a>` 锚点后的目标标题都必须有前置空行。标题前不得直接连接正文、列表、表格、下一级标题、代码围栏或锚点；字段标题后的规范机器标记（例如 `<BUG-*>`、`<ROOT-*>` 和 `<RELATED-BUGS>`）可以继续与标题紧邻。

本技能用于维护 `.formal_records.yaml` 中的 `summary` 字段。

核对本次 `tests/avis.log`、`tests/avis/fanin.rep` 和 `.formal_records.yaml` 中的规格及缺陷记录，按 `guide_doc/formal_summary.md` 填写结论。

核心规则：
1. 禁止直接编辑 `05_{DUT}_formal_summary.md`
2. 用 `RunSkillScript` 调用 `update_summary.py`，或用文本工具修改 `{OUT}/.formal_records.yaml` 的 `summary` 子树
3. `Check` 检查总结字段并渲染 `05_{DUT}_formal_summary.md`；请自行核对总结与运行结果、COI 报告和 `bugs` 一致

常用命令：

```python
RunSkillScript(commands=[["ext/formal/summary", "update_summary.py", "-action show"]])
RunSkillScript(commands=[["ext/formal/summary", "update_summary.py", "-action set -path acceptance_conclusion -value '当前存在高严重度 RTL Bug，不建议验收' "]])
RunSkillScript(commands=[["ext/formal/summary", "update_summary.py", "-action append -path severe_bugs -value '{bug_id: BG-FORMAL-001, bug_type: RTL_BUG, desc: 位宽错误, checker_link: A_CK_SUM_WIDTH}'"]])
```

字段清单：

- `core_function`：对 DUT 核心功能的总结
- `overall_result`：整体验证结果结论
- `coi_assessment.unreachable_notes[]`：COI 或不可达逻辑说明
- `completeness.safety`：安全性检查覆盖说明
- `completeness.liveness`：活性检查覆盖说明
- `completeness.cover`：cover 完整性说明
- `severe_bugs[]`：高严重度问题列表，每项包含 `bug_id/bug_type/desc/checker_link`
- `acceptance_conclusion`：是否建议验收及理由

最小骨架：

```yaml
summary:
  core_function: ""
  overall_result: ""
  coi_assessment:
    unreachable_notes: []
  completeness:
    safety: ""
    liveness: ""
    cover: ""
  severe_bugs: []
  acceptance_conclusion: ""
```

推荐填写顺序：

1. 先根据 `run_results`、`bugs` 和 `tests/avis/fanin.rep` 写 `overall_result`。
2. 再总结 `core_function` 与 `completeness`，交代本次形式化覆盖了什么、还缺什么。
3. 如存在高严重度问题，逐条写入 `severe_bugs[]`，并补齐 `checker_link`。
4. 最后写 `acceptance_conclusion`，明确是否可验收。

写入约束：

- `summary` 填写判断、局限与高严重度缺陷；属性数量、证明结果和 COI 数值由工作流从当前规格与工具报告中提取。证据缺失或过期时，先重新完成证明、分析和覆盖率检查。
- `severe_bugs[]` 中每项 `HIGH` 缺陷各写一次，`bug_id` 和 `checker_link` 分别填写 `bugs` 中对应的 `id` 和 `property`。没有高严重度缺陷时填 `[]`。
