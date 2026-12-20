

# Bug 报告领域知识参考

> **本文档是 RTL 缺陷分析与报告阶段的领域知识参考。**
>
> - **数据写入方式**：调用 `Check` 为 `analysis.fa_entries` 中 `resolution: RTL_BUG` 的属性生成 `bugs` 骨架。用文本工具或 `ext/formal/bug-report` 的 `update_bug.py` 逐条填写 `{OUT}/.formal_records.yaml`。
> - **文档自动生成**：填写通过后渲染 `{OUT}/04_{DUT}_bug_report.md`。无 `RTL_BUG` 时保留空 `bugs: []`，此阶段无需生成报告。

---

## BG 标识

使用骨架分配的 `BG-FORMAL-*` 标识，保留生成的 `proof_id`。输入变化时，先复核环境分析，再按本次反例重写带 `[LLM-TODO]` 的描述并核对其余字段。无已确认缺陷时，将旧报告移到输出目录外。每条记录关联一个确认的失败属性及其 CK、FC、FG；共享根因时在分析中引用相关 BG 条目，仍为每个属性保留自己的触发和观察结果。

---

## Bug 条目必需字段

以下字段在骨架中需要填写；`id`、`property`、`ck_id` 由待分析属性确定：

| 字段 | 说明 |
|------|------|
| `fg_id` | 功能组标签（来自 spec） |
| `fc_id` | 功能点标签（来自 spec） |
| `rtl_file` | 本次选用的 RTL 文件相对工作区的路径，如 `Adder/Adder.sv` |
| `rtl_line` | 该文件中的实际行号，从 1 开始的整数 |
| `description` | 问题描述：什么条件下触发了错误 |
| `root_cause` | 根本原因：RTL 代码中的逻辑错误分析 |
| `trigger` | 触发条件：输入组合或状态序列 |
| `expected` | 预期行为：规格要求的正确表现 |
| `actual` | 实际行为：当前 RTL 的错误表现 |
| `fix` | 修复建议：具体的逻辑修改方案 |
| `severity` | 严重度：`HIGH` / `MEDIUM` / `LOW` |
| `confidence` | 置信度：`HIGH` / `MEDIUM` / `LOW` |

---

## 故障归因与聚类

在实际 formal 项目中，一个 RTL 缺陷经常导致**多个属性同时 FALSE**（例如一个位宽错误影响所有用到该信号的断言）。不要逐条独立分析，应先做归因聚类：

### 归因步骤

1. **列出所有 RTL_BUG 属性的失败信号**：检查每个反例中，最终导致断言违反的信号是什么。
2. **按共同原因核对**：多个属性可能观察同一信号，但仅在反例与 RTL 因果一致时归为同一根因。
3. **选一个代表属性做详细分析**：写清反例波形、根因、修复建议。
4. **其余同组属性引用代表分析**：在自己的 `root_cause` 中注明关联 BG，仍写明本属性的触发、预期与实际表现。

## 完整报告示例

以下为 Adder 位宽问题的产物示例，数值用于说明记录格式。实际报告应依据本次反例和信号观察。

```markdown

# Adder 形式化验证缺陷报告

> 本文档由 `.formal_records.yaml` 自动生成，请勿手动编辑。

本报告记录了 1 个 RTL 缺陷。

---

## Failed Property: `A_CK_SUM_WIDTH`

### <FG-ARITHMETIC> 关联的功能组

### <FC-ADD> 关联的功能点

### <BG-FORMAL-001> 算术结果位宽不足

<CK-SUM-WIDTH>

**FILE-RTL文件路径**: Adder/Adder.v:9
**问题描述**: 算术结果位宽不足
**根本原因**: sum 声明宽度为 WIDTH-1，而规格要求 WIDTH。
**触发条件**: a=2^63-1, b=0, cin=1，默认 WIDTH=64。
**预期行为**: sum=2^63，cout=0。
**实际行为**: sum=0，cout=1。
**修复建议**: 将 sum 声明改为 [WIDTH-1:0]，再检查完整和与进位。
**严重度**: HIGH
**置信度**: HIGH

---
```
