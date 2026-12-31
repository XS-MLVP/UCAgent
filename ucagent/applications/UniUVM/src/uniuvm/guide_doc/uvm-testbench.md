# testbench.yaml 编写规范

`testbench.yaml` 描述验证环境的组成、DUT 连线和 SystemVerilog 填充文件。用 `name`、`tb`、`env` 和 `tests` 表达结构，把驱动、采样和检查的实现写在对应的 fill 文件中。每份 `agent.yaml` 定义一种 Agent 的接口、事务、Driver、Monitor 和可复用的 Flat Sequence。

编辑 YAML 和 fill 文件。`.uniuvm/preview/` 用于查看待填位置和环境结构，可用于查看尚未完成实现和连线的环境。`tb/` 默认存放供编译、仿真使用的完整源码。两者由生成器维护。

## 文件格式与路径

- 保留初始化工具设置的 `work_dir: .uniuvm`。该目录存放本地 Agent、平台填充与预览。最终源码输出到项目根目录下的 `tb/`。
- 同一映射中的键保持唯一，使用空格缩进。将注释中的示例改为有效配置时，替换对应的空映射 `{}`。
- `testbench.yaml` 中的文件路径相对于该文件所在目录。`agent.yaml` 内部的路径以该 Agent 描述所在目录为基准。
- `name` 是验证项目名，用于派生 Env、Test 和 package 的名称。项目名与 Agent、Scoreboard 实例名使用 SystemVerilog 标识符。Env 内各组件的实例名保持唯一，避开 `new`、`vseqr`、`build_phase`、`connect_phase` 等生成器保留名称。

## DUT 和 TB Top

| 字段 | 填写规则 |
| --- | --- |
| `tb.dut.module` | 完整生成时必填。填写 RTL 顶层模块名。 |
| `tb.dut.filelist` | 完整生成时必填。填写现有 RTL 文件清单的相对路径。 |
| `tb.dut.ports` | 完整生成时必填。键是 `<Agent实例>.<接口信号>`，值是 DUT 端口名。没有 Agent 端点连接到 DUT 时填 `{}`。 |
| `tb.dut.unconnected` | 可选。键是无需连接 DUT 的接口端点，值是非空的原因说明。 |
| `tb.dut.clock` | 可选。由模板驱动公共时钟时，填写单比特 DUT 输入 `port` 和以 ns 为单位的正整数 `period_ns`。 |
| `tb.dut.reset` | 可选，依赖 `clock`。填写另一个单比特 DUT 输入 `port`、布尔值 `active_low` 和以时钟拍为单位的正整数 `cycles`。 |
| `tb.top_fill` | 可选。指向 SV 填充文件。代码插入 DUT 实例和自动连线之后，可以引用 `dut_<端口名>`、`<Agent实例>_bus` 和 `dut`。 |

### 端口映射

从 `tb.dut.filelist` 和 `tb.dut.module` 定位 RTL 顶层，通过各实例的 `spec` 查阅 `interface.declarations` 和 `interface.drives`。对照声明核对信号位宽和方向，结合 Driver 与 Monitor 的实现确认实际使用的端点。

- 映射键的实例名取自 `env.agents`，信号名取自 Agent interface 的顶层声明。多个实例使用同一份 Agent 时，各实例的端点分别登记。生成器从 RTL 读取端口位宽，并为每个 DUT 端口生成一个 `dut_<端口名>` 信号。
- 每个 interface 顶层信号登记一次。接 DUT 的信号写入 `ports`，无需接 DUT 的信号写入 `unconnected` 并说明用途或留空原因。interface 内部的 SystemVerilog `event` 可以省略。
- Active Agent 的 `interface.drives` 声明从 Agent 驱动到 DUT 的端点。其他端点与 passive Agent 的端点用于采样。多个 Agent 可以各自映射到同一个 DUT 端口进行采样。
- 每个 DUT 输入应有一个驱动源。配置了 `tb.dut.clock` 或 `tb.dut.reset` 时，由模板驱动对应端口，并通过 `ports` 将信号送到各 Agent。特殊时序可由 `tb.top_fill` 驱动对应的 `dut_<端口名>`，该输入由这一处提供驱动。

## Agent 定义与实例

`agent.yaml` 的 `name` 决定生成的类型名，`testbench.yaml` 中 `env.agents` 的键决定实例名。例如，`name: channel` 对应 `channel_agent` 类型，`ch0_input` 和 `ch1_input` 可以分别实例化该类型。

- `env.agents` 是以实例名为键的映射，可填 `{}`。每个独立的协议端点使用一个 Agent，同一端点的请求、响应和握手放在一起。
- 每个实例填写 `spec` 和 `mode`。`spec` 指向已存在的 `agent.yaml`，项目本地 Agent 使用 `.uniuvm/agents/<name>_agent/agent.yaml`。协议、角色和观察能力匹配的多个端点，可以引用同一份 Agent 定义。
- `mode` 取 `active` 或 `passive`。负责驱动任一协议输入的实例使用 `active`，包括向 DUT 发送 `ready` 或 `grant`。只观察接口的实例使用 `passive`。

## Scoreboard、Coverage 和测试

| 字段 | 填写规则 |
| --- | --- |
| `env.scoreboards` | 必填映射，可填 `{}`。每个键是 Scoreboard 实例名，条目中的 `checks` 指向插入该 Scoreboard 类体的 SV 文件。可选的 `reference_model` 指向相对于 `testbench.yaml` 的 SV 头文件，由生成器在同一类体内先于 `checks` include。初始化模板默认登记 `scoreboard`，并创建 `.uniuvm/fills/scoreboard_checks.svh`。 |
| `env.coverage` | 可选，可填 `{}`。`groups` 将计划中的覆盖组 ID 映射到各组的 SV 填充文件。生成器提供 covergroup 外壳和采样入口，填充文件提供组内的 coverpoint 和 bin 实现。 |
| `tests` | 可选，可填 `{}`。登记用例时同时填写 `cases` 和 `hierarchical_sequences`。`cases` 将计划中的 case ID 映射到对应 Virtual Sequence 的 `body()` 填充文件。`hierarchical_sequences` 指向项目共享的层次 Sequence 定义。 |

覆盖率和用例的登记以 `testplan.yaml` 的 ID 为准。同步命令通过 `--testplan` 接收计划文件路径，`testbench.yaml` 只保存 ID 和对应填充路径。完整生成可通过 `--testplan` 指定计划，省略时查找 `testbench.yaml` 同目录的 `testplan.yaml`。

## Adder 完整配置示例

Adder 是组合逻辑。Agent 驱动 `a` 和 `b`，Monitor 观察 `sum`。示例中的路径以 `testbench.yaml` 所在目录为基准。

```yaml
name: adder
work_dir: .uniuvm
tb:
  dut:
    module: Adder
    filelist: rtl/adder.f
    ports:
      agent.a: a
      agent.b: b
      agent.sum: sum
env:
  agents:
    agent:
      spec: .uniuvm/agents/adder_agent/agent.yaml
      mode: active
  scoreboards:
    scoreboard:
      checks: .uniuvm/fills/scoreboard_checks.svh
  coverage:
    groups:
      addition_cg: .uniuvm/fills/coverage/addition_cg.svh
tests:
  cases:
    wrap_to_zero: .uniuvm/fills/tests/wrap_to_zero_body.svh
    adder_smoke: .uniuvm/fills/tests/adder_smoke_body.svh
  hierarchical_sequences: .uniuvm/fills/tests/hierarchical_sequences.svh
```

## 多通道端口映射示例

下面摘录两个输入通道和寄存器总线的配置。输入通道复用同一份 Agent 定义，每个实例保有自己的数据和握手信号。各 Agent 的 `clk` 和 `rstn` 都接到模板驱动的公共时钟和复位。完整配置中，第三个输入通道和 Formatter 也需要登记各自的接口端点。

```yaml
tb:
  dut:
    module: packet_router
    filelist: ../packet_router/rtl/packet_router.f
    clock: {port: clk_i, period_ns: 10}
    reset: {port: rstn_i, active_low: true, cycles: 4}
    ports:
      ch0_input.clk: clk_i
      ch0_input.rstn: rstn_i
      ch0_input.data: ch0_data_i
      ch0_input.valid: ch0_vld_i
      ch0_input.ready: ch0_ready_o
      ch1_input.clk: clk_i
      ch1_input.rstn: rstn_i
      ch1_input.data: ch1_data_i
      ch1_input.valid: ch1_vld_i
      ch1_input.ready: ch1_ready_o
      reg_cmd.clk: clk_i
      reg_cmd.rstn: rstn_i
      reg_cmd.cmd: cmd_i
      reg_cmd.addr: cmd_addr_i
      reg_cmd.data: cmd_data_i
      reg_cmd.data_out: cmd_data_o
```

输入通道 Agent 的 `interface.drives` 包含 `data` 和 `valid`。以 `ch0_input` 为例，Driver 经 interface 驱动 `ch0_data_i` 和 `ch0_vld_i`，Agent 从同一 interface 读取 DUT 返回的 `ch0_ready_o`。
