---
name: bug-report
description: 从 analysis 中提取 RTL_BUG 属性，LLM 通过脚本将 Bug 详细信息写入 .formal_records.yaml。
---

# Bug 报告生成工作流 (Bug Report)

Markdown 排版契约：本技能生成、维护或展示的任何 Markdown 中，每个 `#` 到 `######` 标题前后各保留一个空行；标题前置空行没有例外：文件开头的标题、Markdown 示例围栏内首个标题和 `<a id="..."></a>` 锚点后的目标标题都必须有前置空行。标题前不得直接连接正文、列表、表格、下一级标题、代码围栏或锚点；字段标题后的规范机器标记（例如 `<BUG-*>`、`<ROOT-*>` 和 `<RELATED-BUGS>`）可以继续与标题紧邻。

本技能指导如何从验证分析中提取 RTL Bug 并通过 **脚本** 将报告写入 `.formal_records.yaml`。

先核对当前证明和环境分析，再用实际反例更新 `.formal_records.yaml.bugs`。输入变化后逐条复核标为 `[LLM-TODO]` 的描述和关联信息。

> **文档格式与归因方法参见 `guide_doc/bug_report.md`**

`04_{DUT}_bug_report.md` 是派生产物；用脚本或文本工具更新 `{OUT}/.formal_records.yaml` 的 `bugs`。

## 步骤

### 1. 生成 Bug 骨架

调用 `Check`，根据 `analysis.fa_entries` 中标记为 `RTL_BUG` 的属性生成 Bug 骨架。

### 2. 查看待填写条目

```python
RunSkillScript(commands=[["ext/formal/bug-report", "update_bug.py", "-action show"]])
```

### 3. 填写 Bug 详情

使用实际的 BG、FG、FC 和反例填写记录。以下示例给出脚本参数；也可用文本工具填写相同 YAML 字段：

```python
RunSkillScript(commands=[[
    "ext/formal/bug-report", "update_bug.py",
    "-id BG-FORMAL-001 -fg_id FG-ARITHMETIC -fc_id FC-ADD "
    "-rtl_file Adder/Adder.v -rtl_line 9 -description '算术结果位宽不足' "
    "-root_cause 'sum 声明少一位' -trigger 'a=2^63-1, b=0, cin=1' "
    "-expected 'sum=2^63, cout=0' -actual 'sum=0, cout=1' "
    "-fix '把 sum 改为 [WIDTH-1:0] 并重验' -severity HIGH -confidence HIGH",
]])
```

**severity 枚举值：** `HIGH` / `MEDIUM` / `LOW`
**confidence 枚举值：** `HIGH` / `MEDIUM` / `LOW`

### 4. 完成后调用 Check

检查条目是否覆盖所有确认的 `RTL_BUG`，确认报告的定位、归因、预期和实测值完整。存在 `RTL_BUG` 时通过后渲染 `04_{DUT}_bug_report.md`。

## 核心规则

1. 每个 `RTL_BUG` 属性都必须有对应的 bug 条目
2. 若无 RTL_BUG，`bugs` 设为空数组 `[]`
3. `fg_id`、`fc_id` 必须来自 `spec` 中的标签
4. 多个 bug 若共享根因，必须在各自条目中注明关联
