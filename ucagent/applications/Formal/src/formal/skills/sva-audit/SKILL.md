---
name: sva-audit
description: 从形式化运行结果分析环境问题，并记录异常属性的证据、分类与复验结果。
---

# 环境分析工作流 (Environment Analysis)

Markdown 排版契约：本技能生成、维护或展示的任何 Markdown 中，每个 `#` 到 `######` 标题前后各保留一个空行；标题前置空行没有例外：文件开头的标题、Markdown 示例围栏内首个标题和 `<a id="..."></a>` 锚点后的目标标题都必须有前置空行。标题前不得直接连接正文、列表、表格、下一级标题、代码围栏或锚点；字段标题后的规范机器标记（例如 `<BUG-*>`、`<ROOT-*>` 和 `<RELATED-BUGS>`）可以继续与标题紧邻。

先调用本阶段的 `Check`，从当前运行结果为异常属性补齐 `{OUT}/.formal_records.yaml` 中 `analysis` 的待填条目。按 `guide_doc/env_analysis.md` 核对 `avis.log`、反例和独立规格，再用 `RunSkillScript` 调用 `update_analysis.py`，或用文本工具填写同一字段。需要修正环境时更新相应的 `spec`；保留派生的分析报告与 SV 文件供复核。

## 步骤

先调用 `Check` 获取本轮待复核条目。保留已生成的 ID 与属性代码，按实际证据改写标有 `[LLM-TODO]` 的分析。当前仍为 TRIVIALLY_TRUE 时说明接受依据并填 `ACCEPTED`，重跑确认消除后才填 `FIXED`。

### 1. 查看待填写条目

向 `RunSkillScript` 传入以下参数，查看仍需填写的条目：

```json
{"commands": [["ext/formal/sva-audit", "update_analysis.py", "-action show"]]}
```

### 2. 填写 TRIVIALLY_TRUE 分析

例如，已确认是环境约束过强，且重跑验证确认属性恢复有效时：

```json
{
  "commands": [
    ["ext/formal/sva-audit", "update_analysis.py", "-type tt -id TT-001 -root_cause ASSUME_TOO_STRONG -related_assume M_CK_API_INPUT_KNOWN -analysis '输入约束排除了属性前提' -action_val FIXED -action_detail '按协议修正约束后复验，前提可达'"]
  ]
}
```

**root_cause 枚举值：** `ASSUME_TOO_STRONG` / `SIGNAL_CONSTANT` / `WRAPPER_ERROR` / `DESIGN_EXPECTED`
**action 枚举值：** `FIXED` / `ACCEPTED`

### 3. 填写 FALSE 属性分析

对于 `FALSE` 属性，按 `guide_doc/env_analysis.md` 的「FALSE 属性判定决策树」分类。以已确认的 Adder 位宽偏差为例：

```json
{
  "commands": [
    ["ext/formal/sva-audit", "update_analysis.py", "-type fa -id FA-001 -resolution RTL_BUG -analysis 'WIDTH=64，a=2^63-1、b=0、cin=1 时预期 sum=2^63，实际 sum=0' -action_detail '建议把 sum 扩到 WIDTH 位，复核低位结果与独立进位'"]
  ]
}
```

**resolution 枚举值：** `RTL_BUG` / `ENV_FIXED` / `ENV_PENDING` / `COVER_EXPECTED_FAIL`

### 4. 增量更新 (可选)

重跑形式化验证后，`Check` 可追加新异常的条目。也可用下列调用从当前 `avis.log` 补齐分析条目：

```json
{"commands": [["ext/formal/sva-audit", "env_analysis.py", "-mode update"]]}
```

### 5. 完成后调用 Complete/Check

Checker 会验证所有条目是否已填写完整（无 `[LLM-TODO]`），通过后自动重建 `07_{DUT}_env_analysis.md` 文档。

## 常见环境错误修复指南 (Troubleshooting)

如果在运行 EDA 工具时遇到语法错误（Syntax Error），请按以下优先级修复：

### 1. 缺失参数 (如 `WIDTH` 未定义)

用 `update_spec.py` 设置参数，随后从最新记录重建环境。例如：

```json
{
  "commands": [
    ["ext/formal/func-spec", "update_spec.py", "-action set_param -id WIDTH -value 64"],
    ["ext/formal/sva-gen", "generate_formal_env.py", "--mode full"]
  ]
}
```

核对 `{OUT}/tests/{DUT}_checker.sv` 和 `{OUT}/tests/{DUT}_wrapper.sv` 的实际更新，再调用本阶段的 `Check`，用新运行结果复验。该阶段的 `Check` 使用已生成的 SV/Tcl 环境。

### 2. 信号位宽错误或缺失内部信号

将上例中的 `update_spec.py` 参数换成 `-action add_signal -desc 'logic [WIDTH-1:0] my_internal_sig'`，按相同步骤重建环境并复验。检查声明、实际信号连接和位宽。

## 核心规则

1. 按 `guide_doc/env_analysis.md` 记录真实异常和复验证据。
2. 在 YAML 中记录 `WIDTH` 等环境参数，并从记录重新生成 SV 文件。
3. **ACCEPTED 比例限制**：标记为 `ACCEPTED` 的 TRIVIALLY_TRUE 比例不应过高，优先尝试通过修改约束来修复 (`FIXED`)。
4. **阻塞规则**：`ENV_PENDING` 状态的属性会阻止工作流推进，必须修复环境后改为 `ENV_FIXED`。
