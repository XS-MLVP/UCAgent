# MCDF 示例

本例演示多接口 UVM 环境的生成和仿真。MCDF 包含三路输入、寄存器总线和 Formatter 输出。三路输入各有一个 Agent 实例，共用一份 Channel Agent。寄存器 Agent 演示带响应事务的读操作，Formatter Agent 驱动授权并监测输出包。

| 输入 | 内容 |
| --- | --- |
| [testbench.yaml](testbench.yaml) | 时钟与复位、DUT 端口映射、五个 Agent 实例及各组件的填充路径 |
| [testplan.yaml](testplan.yaml) | DUT 预期行为、定向用例和功能覆盖定义 |
| [agents/](agents/) | Channel、Register Bus 和 Formatter 的接口、事务、Driver、Monitor 和 Flat Sequence |
| [fills/](fills/) | Scoreboard、覆盖组、测试激励、层次化 Sequence 和仲裁观测 |
| [rtl/mcdf.f](rtl/mcdf.f) | MCDF RTL 编译清单，路径相对于清单所在目录 |

## 用 VCS 运行

按[安装与依赖](../../README.zh-CN.md#安装与依赖)安装 `ucuvmgen`。在同一个 shell 中激活 Python 环境并配置 VCS 和 URG，然后从 `packages/ucuvmgen/` 运行：

```bash
bash examples/mcdf/run_vcs.sh
```

脚本把示例复制到当前目录下的 `output/mcdf-example-*`，依次调用生成器刷新预览、校验和生成完整源码。它使用生成器随包提供的 Accellera UVM 1.2 和 UnityChip 基类，编译一次，再分别运行五条用例。仿真直接由 VCS 执行。

| 用例 | 检查内容 |
| --- | --- |
| `reg_reset_and_read_timing_test` | 控制和状态寄存器的复位读值，以及读值保持 |
| `reg_write_fields_and_reserved_test` | 控制字段写入和读回，以及保留位屏蔽 |
| `packet_length_all_codes_test` | 8 种包长编码对应的输出长度、拍数和数据 |
| `arbitration_priority_order_and_tie_test` | 三路并发时的优先级规则和同优先级决胜 |
| `output_handshake_and_idle_gap_test` | 不同授权延迟下的请求保持、输出包和包间空闲拍 |

`preview/` 显示平台结构和填充位置。编译日志、逐用例仿真日志和合并后的功能覆盖率报告 `coverage-urg/grpinfo.txt` 位于 `tb/`。每条用例应报告 0 个 `UVM_ERROR` 和 0 个 `UVM_FATAL`。五条用例合并后应命中全部 37 个计划 bin，包括寄存器访问 17 个、输出包 17 个和仲裁 3 个。

## 环境连接与检查

- TB Top 生成公共时钟和低有效复位。三路输入 Agent、寄存器 Agent 和 Formatter Agent 各连接自己的接口实例。
- Scoreboard 从输入 Monitor 接收已握手的数据，按通道排队，再与 Formatter Monitor 观察到的输出逐拍比对。它还检查寄存器读回、输出包边界和仲裁结果。
- [TB Top 填充](fills/tb_top.svh) 将 DUT 内部的仲裁候选请求位和锁存后的获胜通道对齐，供 Scoreboard 与覆盖组使用。
- 覆盖组从 Monitor 发布的事务采样，分别统计寄存器访问、多通道竞争获胜和输出包场景。
