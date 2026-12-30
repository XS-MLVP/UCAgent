# 功能覆盖率实现规范

`testplan.yaml` 定义需要覆盖的场景，SystemVerilog 覆盖组定义如何从仿真观测中识别这些场景。每个 coverpoint 要说明何时采样和统计什么，每个 bin 要有与计划一致的取值、范围或组合条件。输出正确性由 Scoreboard、断言或用例检查判断。计划把某个输出值作为场景条件时，覆盖率也应按该值采样。

## 采样如何到达覆盖组

生成的 Env 把各 Agent 的 Monitor 分析端口连到 Coverage。一次 Monitor 发布触发相应的 `write_<Agent实例名>()`，它把事务及其来源包装成 `coverage_event_t`，再调用所有已登记覆盖组的 `sample(observed)`。

```text
Monitor.publish(item) -> write_<Agent>() -> sample_all(observed)
                                       -> 各 covergroup.sample(observed)
```

`observed.source` 标识来源。一次事件只有该来源对应的 `observed.<Agent实例名>_item` 携带事务，其他句柄为 `null`。同一套 Agent 的各个实例各有来源常量和字段。以 `.uniuvm/preview/env/<项目名>_coverage.svh` 中的 `coverage_event_t` 和 `COV_FROM_<Agent实例名>` 为准。

`env.coverage.groups.<group_id>` 指向组填充文件。它被引入对应的 `covergroup ... with function sample(coverage_event_t observed);` 内部。填充文件写 `option`、coverpoint 和 bins。生成器提供覆盖组外壳、构造及采样回调，并在覆盖组上方列出计划中的采样说明和 bin 条件。

## 从计划条件确定观测

| 要确定的内容 | 实现方法 |
| --- | --- |
| 采样来源 | 从 `env.agents.<实例>.spec` 找到 `agent.yaml`、事务定义和 `agent.monitor.collect_trans`。事务定义给出字段及位宽，Monitor 实现给出采样相位、字段有效条件和 `publish()` 时机。 |
| 统计事件 | 从计划的 `sample` 确定事件，例如输入握手、寄存器读回有效、仲裁选择或包首拍。Monitor 每拍发布时，用 `iff` 过滤到目标事件。 |
| bin 证据 | 从计划的 `condition` 确定实际字段或可复现的推导过程。例如 FIFO 可写余量使用有效状态读回值，仲裁候选集合使用选通时的请求位。`ready` 表示能否接收，获选通道 ID 表示选择结果，各自只能支撑相应的场景。 |
| 跨拍或跨接口条件 | 在发布前按协议关联观测，再把原始字段、快照或派生标记放进一笔事务。定义关联键、同拍数据的先后关系和复位时的清理方法。 |

例如，统计等待授权期间遇到复位，需要保留复位前最后一拍的请求与授权状态，再在复位事件上发布分类结果。统计多个通道同时参与仲裁，需要记录仲裁选通时的请求掩码。若同一个场景需要请求掩码、获选通道和优先级，先把它们对齐到同一次仲裁，再采样该事件。

优先利用现有接口和协议可推导的状态。需要补充观测时，在相应 Agent 的事务与 Monitor 中实现，并核对既有消费者依赖的字段、采样相位和发布条件。需要 RTL 内部信号作证据时，通过 `tb.top_fill` 提供只读观测，并记录具体信号和用途。覆盖组仍通过 Monitor 事务接收这些数据，便于核对它们何时有效。

## SystemVerilog 写法

### 采样值和采样条件

在组填充中给 coverpoint 声明采样表达式，并在表达式之后用 `iff` 指定哪些事件可以计数。每次 `sample(observed)` 调用提供一次采样机会。`iff` 为真时，采样值才会进入该 point 的 bin 匹配。比如 FIFO 余量的 point 取读回数据中的余量字段，`iff` 则限定来源、读命令及读回有效的时点。

- 用 `observed.source` 确定来源，用当前来源的 `*_item` 取值。采样表达式和 `iff` 中每处解引用都要有空句柄保护。可以用 `item == null ? 回退值 : item.field` 取值，并用 `iff` 屏蔽回退路径。
- 并列的覆盖点可以有各自的 `iff`，例如在相同总线事务上分别统计读地址和写数据。只有个别 bin 还需要额外条件时，可以在该 bin 的值集合之后写 `iff (condition)`。同一 point 的共同条件统一放在 point 的 `iff`。
- 算术、字段拼接和强制类型转换要保持规格要求的位宽和符号属性。若只统计已知值，在确认句柄有效后用 `$isunknown()` 过滤对应字段。

### 声明计划中的 bin

每个计划 Point 对应一个 `cp_<point_id>`，每个计划 bin 对应一个普通命名 bin `bin_<bin_id>`。为每个 bin 写出能区分场景的具体条件。

| 计划条件 | SV 写法 | 统计含义 |
| --- | --- | --- |
| 一个指定值 | `bins bin_empty = {6'd32};` | 余量等于 32 时命中。 |
| 一组等价取值 | `bins bin_long_packet = {[3'd3:3'd7]};` | 长包编码 3 到 7 共同计入一个 bin，区间含两端。 |
| 若干离散值 | `bins bin_selected = {3'd0, 3'd2, 3'd7};` | 任一列出的值命中同一个 bin。 |
| 多字段联合场景 | 采样 `{cmd, addr}`，在同一 point 中声明整个组合值 | 一次观测同时满足命令和地址才命中。 |
| 可同时发生的标志 | `wildcard bins bin_delayed = {3'b??1};` | 将其他两位视为可变值，使这个 bin 关注低位标志。需要完整已知的采样值时，在 `iff` 中过滤未知位。 |

`bins name[]` 会产生多个仿真 bin。计划若要求每个值分别验收，就为各计划 ID 写出独立的命名 bin。计划场景用显式值和范围表达。同一个 point 最多可声明一个 `default` bin，用于记录其他值。约定互斥的 bin 应核对取值是否重叠，允许同时发生的场景可以命中多个 bin。

`option.per_instance = 1;` 用于保留每个 covergroup 实例的覆盖统计。一个组接收多个 Agent 来源时，各来源仍由 `observed.source` 区分。当前工作流按显式计划 bin 的命中次数判断是否已命中。需要验证最少命中 N 次时，单独核对实际计数。

### 组合采样示例

下面假设计划中 `access_ctrl0` 要覆盖地址 `0x00` 的读和写。MCDF 的 `regbus` Monitor 在一条事务中提供 2 位命令和 8 位地址，拼成 10 位值后用普通 bin 表达联合条件。

```systemverilog
cp_access_ctrl0: coverpoint (
  observed.regbus_item == null ? 10'b0 :
    {observed.regbus_item.cmd, observed.regbus_item.addr}
) iff (
  observed.source == COV_FROM_regbus &&
  (observed.regbus_item == null ? 1'b0 :
    (observed.regbus_item.rstn === 1'b1 &&
     !$isunknown({observed.regbus_item.cmd, observed.regbus_item.addr})))
) {
  bins bin_read_ctrl0  = {{2'b01, 8'h00}};
  bins bin_write_ctrl0 = {{2'b10, 8'h00}};
}
```

联合条件涉及多个时点时，例如从提出请求到获得授权的拍数，可在 Monitor 中关联请求和授权，在授权事件里发布等待拍数，再由普通 bin 统计不同区间。这样 bin 的取值和复位后重新开始观察的时机都可以直接追溯到事务。

### Adder 的数学和边界

Adder Monitor 在结果稳定后发布两个操作数和结果。要区分数学和小于、等于或大于 `2^32`，先将两个操作数各扩展到 33 位。空句柄的回退值由 `iff` 屏蔽。

```systemverilog
option.per_instance = 1;

cp_sum_range: coverpoint (
  observed.agent_item == null ? 33'b0 :
  ({1'b0, observed.agent_item.a} + {1'b0, observed.agent_item.b})
) iff (
  observed.source == COV_FROM_agent &&
  (observed.agent_item == null ? 1'b0 :
    !$isunknown({observed.agent_item.a, observed.agent_item.b}))
) {
  bins bin_below_limit = {[33'h0_0000_0000:33'h0_ffff_ffff]};
  bins bin_at_limit    = {33'h1_0000_0000};
  bins bin_above_limit = {[33'h1_0000_0001:33'h1_ffff_fffe]};
}
```

## 校验覆盖率实现

静态校验从生成的 covergroup 和组填充中的 SV 声明提取覆盖路径，并与计划逐项核对。缺失、多余或重复的 coverpoint、普通 bin 都会被报告。组注释用于对照计划，实际路径来自 SV 声明。

复核时，从每个 bin 的取值回溯到事件、事务字段和 Monitor 的采样点。代码还应明确哪些事件会被屏蔽，以及预期场景由什么条件命中。覆盖率命中和可达性由仿真数据确认。
