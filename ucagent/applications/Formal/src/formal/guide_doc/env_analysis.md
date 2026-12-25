

# 环境分析领域知识参考

> **本文档是环境调试阶段（environment_debugging_iteration）的领域知识参考。**
>
> - **数据写入**：先调用 `Check`，工作流按最近一次运行结果在 `{OUT}/.formal_records.yaml` 的 `analysis` 中补齐骨架。用文本工具或 `ext/formal/sva-audit` 的 `update_analysis.py` 填写。
> - **证据**：结合实际 `avis.log`、反例、生成的属性、输入约束和 RTL；用 `run_results` 对照当前记录。不能用分类标记代替证据。
> - **完整性**：本次日志须包含每条断言和覆盖属性各一个明确结果。遇到未决、缺项、重复或黑盒时，检查当前输入和约束后再运行 `Check`。属性、RTL 或生成脚本变化后，使用重跑结果重新核对归因。
> - **复核**：保留自动分配的 `TT-NNN`、`FA-NNN`、属性名、`sva_code` 和 `proof_id`。同一属性在每类记录中只出现一次。若 `analysis` 标有 `[LLM-TODO]`，重新核对本次属性与反例，写出当前依据。当前仍为 TRIVIALLY_TRUE 时只能在有充分理由时填 `ACCEPTED`，修正并重跑后已解除才填 `FIXED`。
> - **输出**：检查通过后渲染 `07_{DUT}_env_analysis.md`。

---

## TRIVIALLY_TRUE 根因分类

`TRIVIALLY_TRUE` 需判断属性是否因前提不可达、信号为常量、连接错误或设计特性而平凡成立，并说明对验证范围的影响。为每个 TT 属性选择根因：

| 根因 | 含义 | 典型场景 |
|------|------|----------|
| `ASSUME_TOO_STRONG` | assume 约束过强，排除了合法输入组合 | `assume (input == 0)` 导致依赖 input 的断言永真 |
| `SIGNAL_CONSTANT` | 信号在给定约束下被常量折叠 | `$isunknown` 检查对无 X 态信号永远为假，取反后永真 |
| `WRAPPER_ERROR` | wrapper.sv 信号映射错误导致常量传播 | 端口未连接、信号名拼写错误导致默认值 0 |
| `DESIGN_EXPECTED` | 设计预期行为，属性本身即应永真 | 需充分论证为何验证仍然有效 |

### 修复动作

| 动作 | 含义 |
|------|------|
| `FIXED` | 已修改 assume/wrapper/checker，属性不再为 TRIVIALLY_TRUE |
| `ACCEPTED` | 经分析确认为设计预期或不影响验证完整性，标注原因后放行 |

当前 `formal:formal` 把 `ACCEPTED` 比例上限设为 100%。即使检查允许，也只在有证据的情况下接受，并说明未覆盖的场景；优先处置可修复的过约束。

---

## FALSE 属性判定决策树

对每个 FALSE 属性（包括 assert fail 和 cover fail），必须按以下决策树判定解决状态：

```
FALSE 属性
  │
  ├─ 属性类型是 cover 且 fail？
  │   └─ 检查是否因过约束导致状态不可达
  │       ├─ 是 → 修复 assume 后改为 ENV_FIXED
  │       └─ 否（该状态确实在设计中不可达）→ COVER_EXPECTED_FAIL
  │
  └─ 属性类型是 assert 且 fail？
      └─ 检查反例中的输入激励是否是合法的输入组合
          ├─ 输入不合法（现实中不可能出现的输入组合）
          │   └─ 说明 assume 约束不足 → ENV_PENDING
          │       → 按独立协议修正 YAML 中的 assume → 重建与重跑 → ENV_FIXED
          │
          └─ 输入合法（现实场景可能出现）
              └─ 检查 RTL 输出是否符合独立规格
                  ├─ RTL 输出错误 → RTL_BUG
                  └─ RTL 输出正确（断言本身写错了）→ 修改断言 → 重跑
```

### 解决状态枚举

| 状态 | 含义 | 后续动作 |
|------|------|----------|
| `RTL_BUG` | RTL 设计缺陷 | 进入 bug-report 阶段 |
| `ENV_FIXED` | 环境问题已修复 | 重跑验证确认属性状态变化 |
| `ENV_PENDING` | 环境问题已定位但未修复 | **阻止工作流推进**，必须修复 |
| `COVER_EXPECTED_FAIL` | cover 属性失败是预期的 | 需论证该状态确实不可达 |

### 判断"输入是否合法"的方法

- 查看反例中的输入信号值，问自己：在真实硬件运行中，这组输入能同时出现吗？
- 如果涉及协议（如 AXI），检查是否违反了协议时序约束。
- 如果不确定，用 Cover 检查该输入是否可达，并核对结论是否依赖当前约束或求解预算；Cover 未命中本身不证明不可达。

## 完整报告示例

以下以 Adder 的构造数据展示输出形态；本次归因与统计以实际运行与 YAML 为准。

```markdown

# Adder 形式化验证环境分析报告

> 本文档由 `.formal_records.yaml` 自动生成，请勿手动编辑。

---

## 1. 验证结果概览

此表用于环境异常分析；核对完整属性结果及工具诊断请见 `tests/avis.log`。

| 类型 | 数量 |
|------|------|
| Assert Pass | 0 |
| Assert TRIVIALLY_TRUE | 0 |
| Assert Fail | 1 |
| Cover Pass | 0 |
| Cover Fail | 0 |

---

## 2. TRIVIALLY_TRUE 属性分析

> 共 0 个 TRIVIALLY_TRUE 属性需要分析。

---

## 3. FALSE 属性分析

> 共 1 个 FALSE 属性需要分析。

### <FA-001> A_CK_SUM_WIDTH

- **属性名**: A_CK_SUM_WIDTH
- **属性类型**: assert
- **解决状态**: RTL_BUG
- **反例/分析**: 默认 WIDTH=64 时，a=2^63-1、b=0、cin=1。规格的 64 位结果为 2^63，当前 63 位 sum 输出 0。
- **修复说明**: 建议扩展 sum 到 WIDTH 位，重新核对低位结果及独立进位。
```
