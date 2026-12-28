---
name: env-config
description: 基于 basic_info.clock_reset 与 extra_config.tcl 渲染 wrapper/checker/formal.tcl。
---

# Formal Environment Config

本技能用于验证脚本校验阶段。用 `ReadTextFile` 打开 `{OUT}/.formal_records.yaml`，核对实际输入和以下字段：

- `.formal_records.yaml.basic_info.clock_reset`：DUT 的真实时钟/复位定义
- `.formal_records.yaml.extra_config.tcl`：FormalMC 运行参数

用 `ReplaceStringInFile` 定点更新 YAML，保留无关字段。`Check` 会按该配置重建 `tests/` 中的 Tcl、wrapper 与 checker，然后调用验证工具检查结果；修改应回写 YAML。若执行环境不可用，把工具诊断交给操作者。

字段清单：

- `clock_reset.clock_signal`：DUT 实际时钟端口名；无时钟设计填空字符串
- `clock_reset.clock_count`：时钟个数；组合逻辑可填 `0`
- `clock_reset.clock_type`：单时钟、多时钟或无时钟
- `clock_reset.reset_signal`：DUT 实际复位端口名；无复位设计填空字符串
- `clock_reset.reset_type`：同步/异步 + 高/低有效描述
- `tcl.timeout`：传给生成脚本 `set_opt -time` 的正整数；`Check` 的调用超时单独设置
- `tcl.extra_commands[]`：附加 TCL 命令

例如，一个 `clk` 上升沿采样、低有效同步复位的 DUT 使用以下字段：

```yaml
basic_info:
  clock_reset:
    clock_signal: clk
    clock_count: 1
    clock_type: 单时钟
    reset_signal: rst_n
    reset_type: 同步低有效
extra_config:
  tcl:
    timeout: 300
    extra_commands: []
```

推荐填写顺序：

1. 先确认 `basic_info.clock_reset` 已经完整填写 DUT 真实时钟/复位事实。
2. 再设置 `tcl.timeout`，保证运行预算与设计复杂度匹配。
3. 只有在默认模板不够时，才补 `tcl.extra_commands[]`。

写入约束：

- Stage 5 不再推断时钟/复位信号；`clock_reset.clock_signal` 与 `clock_reset.reset_signal` 必须来自 Stage 2 的明确填写。
- 若 DUT 无时钟或无复位，就保持对应字段为空；渲染器会自动省略 `def_clk`、`def_rst`、`default clocking` 或 `disable iff`。
- 生成环境使用 `clk` 和 `rst_n`；若 DUT 端口的名称或极性不同，核对生成的别名和连接。若映射不符合实际 RTL，报告诊断，不改写设计事实迁就模板。
- `tcl.extra_commands[]` 只放补充命令，不要重复模板默认已经生成的基础 setup。
- 修改 `clock_reset` 或 `extra_config.tcl` 后，应以 full refresh 生成出的 `formal.tcl`、`wrapper.sv`、`checker.sv` 为准。
