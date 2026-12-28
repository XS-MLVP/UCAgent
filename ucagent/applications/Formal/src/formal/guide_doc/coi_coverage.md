

# COI 覆盖率分析与优化指南

## 什么是 COI

COI（Cone of Influence）覆盖率是一个**静态/结构性指标**——它衡量的是："设计中有多少信号至少落入了某个 assertion/assume/cover 属性的扇入锥？"

**关键认知**：
- COI **不关心属性是 PASS 还是 FALSE**。即使一个 assert 因为 RTL BUG 而失败，它引用的信号仍然会被计入已覆盖集合。
- 若 COI 不达标，先确认本次 `fanin.rep` 已生成且格式、层次和配置正确，再核对未覆盖逻辑和属性集合。
- COI 不等于功能覆盖率。100% COI 不意味着所有功能均已验证。

## fanin.rep 的格式与解读

读取 `{OUT}/tests/avis/fanin.rep`。下面是可用于解读四类指标和未覆盖信号的完整简化示例：

```
Coverage Metrics:
  Inputs  : 4/4 100.0%
  Outputs : 2/2 100.0%
  Dffs    : 9/10 90.0%
  Nets    : 18/20 90.0%

Uncovered signals:
  - u_dut.pending_q
  - u_dut.masked_event
  - u_dut.retry_enable
```

### 各指标含义

- **Inputs（输入端口）** 与 **Outputs（输出端口）**：结合接口用途核对未覆盖项，不为提高比例而添加无依据的输入约束。
- **Dffs（寄存器）**：未覆盖的 Dff 意味着某些寄存器状态从未被任何时序断言的扇入锥触及。通常需要新增 `(Style: Seq)` 断言。
- **Nets（组合逻辑）**：未覆盖的 Net 通常是中间组合逻辑或子模块输出。需要新增 `(Style: Comb)` 或 `(Style: Seq)` 断言。
- **Uncovered signals 列表**：优先补充能检验未覆盖逻辑行为的属性，确实不可达或不在范围内时记录原因。

## 信号类型 → 断言策略映射

| 未覆盖信号类型 | 推荐断言 Style | 典型断言模式 |
|---|---|---|
| 寄存器/触发器 (Dff) | `(Style: Seq)` | 验证寄存器更新后的值符合预期 |
| 组合逻辑输出 (Net) | `(Style: Comb)` | 验证其布尔关系：`output == f(inputs)` |
| 状态机状态 (FSM) | `(Style: Seq)` + `(Style: Cover)` | 验证转移条件 + Cover 可达性 |
| 控制信号 (Flag/Enable) | `(Style: Seq)` | 验证其激活/去激活条件 |
| 内部子模块输出 | `(Style: Comb)` 或 `(Style: Seq)` | 需要在 wrapper.sv 中导出为白盒信号 |

## Cover vs Assert 的 COI 贡献差异

Cover 观察场景是否可达；Assert 检验行为预期。即使两者都触及同一个信号，也不能用 Cover 命中替代逻辑正确性的断言。

❌ **错误做法**（用 cover 水 COI）：
```systemverilog
// 这只是检查 timer_count 能否 >= threshold，几乎不增加 COI
cover property (@(posedge clk) timer_count >= short_timer_value);
```

✅ **正确做法**（用 assert 验证行为）：
```systemverilog
// 验证 timer_count 的递增逻辑，每一位都进入 COI
property CK_TIMER_COUNT_INC;
  @(posedge clk) disable iff (!rst_n)
  (!start_timer && timer_state != 0) |=> (timer_count == $past(timer_count) + 1);
endproperty
A_CK_TIMER_COUNT_INC: assert property (CK_TIMER_COUNT_INC);
```

对确有验证义务的未覆盖逻辑补充 assert。

## UNREACHABLE 标记规则

有时候某些信号逻辑在当前配置下确实无法触及。

### 判断依据

1. 信号被死参数化（如 `if (PARAM == 0)` 分支，但 PARAM 恒为 1）
2. 或信号被强制下拉/上拉的输入管脚传播
3. 范围外的模块接口（如 DFT、JTAG）另写明排除理由；排除验证范围并不等于物理不可达。

⚠️ **不能滥用 UNREACHABLE**：如果你不确定信号是否可达，先尝试写一个 `cover property` 来验证可达性，而不是直接标记。

操作步骤：
在 `{OUT}/.formal_records.yaml` 的 `summary.coi_assessment.unreachable_notes` 记录有依据的 `[UNREACHABLE]` 和覆盖缺口，供总结使用。若某个 CK 的说明需更新，修改 `spec` 中的对应条目；不要编辑渲染后的 Markdown。

## COI 优化迭代流程

覆盖率优化是一个迭代过程，应遵循以下流程避免引入新问题：

### 迭代优先级

1. **先 Dff（寄存器），后 Net（组合逻辑）**：Dff 未覆盖通常意味着核心状态逻辑没被验证，影响更大。
2. **先高扇出信号，后低扇出信号**：一个高扇出信号的 assert 可以同时覆盖多个下游 Net。
3. **先功能相关信号，后辅助信号**：优先覆盖与 DUT 核心功能直接相关的信号。

### 每轮迭代规模

- **每轮最多补 5–10 个断言**，避免一次性引入过多属性导致新的 TRIVIALLY_TRUE 或 FALSE。
- 在 YAML 更新检测点后，用 `Check` 查看重建产物和覆盖结果；必要时通过 `ext/formal/sva-opt` 的运行脚本请求重跑。对照最新属性结果，确认约束或接口问题已修复。
- 对新增的 `FALSE` 或 `TRIVIALLY_TRUE` 按 `guide_doc/env_analysis.md` 归因；保留实际发现的 RTL 缺陷。

### 停止条件

当前工作流要求 **Nets COI ≥ 90%**。按已覆盖数除以总数的实际比例判断。例如 8996/10000 显示为 90.0% 时，实际只有 89.96%，仍须补充验证。

报告须有一行 Nets，总数大于零。每类指标只能出现一次，已覆盖数不得超过总数，百分比须按显示精度与计数相符。遇到缺项、格式错误或矛盾数据时，核对本次设计和工具输出，重新生成报告后再调用 `Check`。请勿手工修改 `fanin.rep`。

Dff 比例和未覆盖清单帮助定位缺口；`[UNREACHABLE]`、范围外说明和后续计划都不会放行低于阈值的结果。缺失报告或达不到阈值时登记原因，按 `Check` 结果继续处理。
