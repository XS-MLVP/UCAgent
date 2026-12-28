---
name: plan
description: 通过脚本把验证规划写入 .formal_records.yaml 的 planning 字段，并由系统自动渲染 01 规划文档。
---

# Formal Planning

Markdown 排版契约：本技能生成、维护或展示的任何 Markdown 中，每个 `#` 到 `######` 标题前后各保留一个空行；标题前置空行没有例外：文件开头的标题、Markdown 示例围栏内首个标题和 `<a id="..."></a>` 锚点后的目标标题都必须有前置空行。标题前不得直接连接正文、列表、表格、下一级标题、代码围栏或锚点；字段标题后的规范机器标记（例如 `<BUG-*>`、`<ROOT-*>` 和 `<RELATED-BUGS>`）可以继续与标题紧邻。

本技能用于维护 `.formal_records.yaml` 中的 `planning` 字段。

本阶段的唯一事实来源是 `.formal_records.yaml.planning`。

核心规则：
1. 禁止直接编辑 `01_{DUT}_verification_needs_and_plan.md`
2. 用 `RunSkillScript` 调用 `update_plan.py`，或用文本工具修改 `{OUT}/.formal_records.yaml` 的 `planning` 子树
3. `01_{DUT}_verification_needs_and_plan.md` 是派生产物，Checker 通过后系统会自动重建

常用命令：

```python
RunSkillScript(commands=[["ext/formal/plan", "update_plan.py", "-action show"]])
RunSkillScript(commands=[["ext/formal/plan", "update_plan.py", "-action set -path project_overview -value '这是一个组合加法器。'"]])
RunSkillScript(commands=[["ext/formal/plan", "update_plan.py", "-action append -path assumptions -value '采样时输入为已知值。'"]])
```

字段清单：

- `project_overview`：项目概述，字符串
- `design_spec_analysis.parameters[]`：参数列表，每项包含 `name/default/range/note`
- `design_spec_analysis.interfaces[]`：接口列表，每项包含 `name/direction/width/note`
- `complexity.state_space`：状态空间复杂度，字符串
- `complexity.arithmetic_complexity`：算术复杂度，字符串
- `complexity.storage_complexity`：存储复杂度，字符串
- `complexity.parameterization`：参数化影响，字符串
- `verification_scope.included[]`：纳入验证范围的目标
- `verification_scope.excluded[]`：暂不覆盖范围及原因
- `assumptions[]`：形式化环境假设
- `strategy[]`：验证策略、分层方法、关键检查方向
- `deliverables[]`：预期交付物
- `risks[]`：风险列表，每项包含 `risk/mitigation`
- `initial_bug_suspicions[]`：初步缺陷线索

最小骨架：

```yaml
planning:
  project_overview: ""
  design_spec_analysis:
    parameters: []
    interfaces: []
  complexity:
    state_space: ""
    arithmetic_complexity: ""
    storage_complexity: ""
    parameterization: ""
  verification_scope:
    included: []
    excluded: []
  assumptions: []
  strategy: []
  deliverables: []
  risks: []
  initial_bug_suspicions: []
```

推荐填写顺序：

1. 先写 `project_overview`，用 2 到 4 句说明 DUT 作用、输入输出和验证目标。
2. 再补 `design_spec_analysis` 与 `complexity`，这些字段决定规划文档的技术上下文。
3. 明确 `verification_scope`、`assumptions`、`strategy`，避免后续 SVA 方向发散。
4. 最后补 `deliverables`、`risks`、`initial_bug_suspicions`，用于收束执行计划。

写入约束：

- `parameters` 与 `interfaces` 必须写成对象数组，不要写自由文本段落。
- `verification_scope.included` 与 `verification_scope.excluded` 必须分别列出，不能混写。
- `risks[]` 的每一项都必须同时包含 `risk` 和 `mitigation`。
- 完成前填写 `project_overview`、`verification_scope.included`、`strategy`、`deliverables` 和 `risks`；尚不明确的环境前提应记录为风险或待确认项，不当作已知假设。
