# YAML 格式说明

[English](YAML.md)

| 文件 | 描述内容 |
| --- | --- |
| [`agent.yaml`](#agentyaml) | Agent 的接口、事务类型、Driver、Monitor 和扁平 Sequence |
| [`testbench.yaml`](#testbenchyaml) | 单个验证环境的 DUT 连线、Agent 实例和实现文件路径 |
| [`testplan.yaml`](#testplanyaml) | DUT 预期行为、测试用例和功能覆盖计划 |

每个映射内的键使用唯一的字符串，缩进使用空格。对 `"on"` 这类可能被 YAML 解析成布尔值或数字的文本加引号。`agent.yaml` 和 `testbench.yaml` 中的路径分别相对于该文件所在的目录。SystemVerilog 实现写到路径指向的 fill 文件里。

## agent.yaml

| 字段 | 填写规则 |
| --- | --- |
| `name` | 必填。SystemVerilog 标识符，用作生成类型和 package 的前缀。 |
| `interface.declarations` | 必填。插入 interface 体内的 SV 填充文件。 |
| `interface.drives` | 必填。列出 Agent 为 active 时 Driver 驱动的接口信号。只观察信号的 Agent 填 `[]`。 |
| `transaction.definition` 或 `item_type` | 二选一。`transaction.definition` 指向生成请求事务的填充文件。`item_type` 引用已有 SV 类型，例如 `bus_pkg::request_t`。 |
| `response_transaction` | 可选。用 `definition` 生成响应事务，或用 `item_type` 引用已有类型。省略时响应与请求使用同一类型。 |
| `agent.driver.drive_trans`、`agent.monitor.collect_trans` | 必填。分别指向驱动任务和采样任务的 SV 任务体填充文件。 |
| `sequences` | 可选。以操作名为键、扁平 Sequence 填充路径为值。省略或填 `{}` 时不生成可复用 Sequence。填充放在对应的 Sequence 类体里，可以定义参数和 `body()`。 |

Adder Agent 驱动 `a` 和 `b`，Monitor 采样 `sum`。`add` 操作生成 `adder_add_seq` 类。 [Adder Agent 示例](../examples/adder/agents/adder_agent/agent.yaml)

```yaml
name: adder
interface:
  declarations: fills/adder_if_declarations.svh
  drives:
  - a
  - b
transaction:
  definition: fills/adder_txn_definition.svh
sequences:
  add: fills/sequences/adder_add_seq.svh
agent:
  driver:
    drive_trans: fills/adder_drive_trans.svh
  monitor:
    collect_trans: fills/adder_collect_trans.svh
```

## testbench.yaml

| 字段 | 填写规则 |
| --- | --- |
| `name` | 必填。生成的 Env、Test 和 package 名称以此为前缀。 |
| `work_dir` | 可选。设置项目内的相对工作目录，默认为当前目录。用于定位本地 Agent、预览和新填充的默认路径。显式路径仍相对于 `testbench.yaml`，最终源码默认写入 `tb/`。 |
| `tb.dut.module`、`tb.dut.filelist` | 完整生成时必填。填写 RTL 顶层模块名和 RTL 文件清单的相对路径。 |
| `tb.dut.ports` | 完整生成时必填。键是 `<Agent实例>.<接口信号>`，值是 DUT 端口名。没有 Agent 端点连接到 DUT 时填 `{}`。位宽从 RTL 读取。 |
| `tb.dut.unconnected` | 可选。以接口端点为键，以无需连接的理由为值。每个接口信号都要列入 `ports` 或 `unconnected`，接口内部的 SystemVerilog event 可以省略。 |
| `tb.dut.clock` | 可选。由 TB Top 驱动公共时钟时填写单比特 DUT 输入 `port` 和以 ns 为单位的正整数 `period_ns`。 |
| `tb.dut.reset` | 可选，依赖 `clock`。填写另一个单比特 DUT 输入 `port`、布尔值 `active_low` 和以时钟拍为单位的正整数 `cycles`。 |
| `tb.top_fill` | 可选。SV 填充插入 TB Top 的 DUT 实例和自动连线之后。 |
| `env.agents` | 必填映射，可以为空。每个实例填写指向已存在的 `agent.yaml` 的 `spec` 和取值为 `active` 或 `passive` 的 `mode`。Active 实例驱动 Agent 在 `interface.drives` 中声明的信号，Passive 实例采样接口。 |
| `env.scoreboards` | 必填映射，可以为空。每个条目以 Scoreboard 实例名为键，填写 `checks` 的 SV 填充路径，可选填 `reference_model` 头文件。生成器在 Scoreboard 类体内先 include 模型，再加入检查实现。路径相对于 `testbench.yaml`。 |
| `env.coverage` | 可选。`groups` 将计划中的覆盖组 ID 映射到 SV 填充路径。初始化时使用空映射 `{}`。 |
| `tests` | 可选。配置后须同时包含 `cases` 和 `hierarchical_sequences`。前者将计划中的 case ID 映射到 Virtual Sequence 的 `body()` 填充路径，后者指向项目共用的 Sequence 填充。初始化时使用 `{}`。 |

多个 Agent 实例可以引用同一份 Agent 定义，也可以采样同一个 DUT 信号。每个 DUT 输入由一个组件驱动。由 TB Top 驱动时钟或复位时，对应的 Agent 端点以采样方式接入。 [Adder Testbench 示例](../examples/adder/testbench.yaml)

```yaml
name: adder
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
      spec: agents/adder_agent/agent.yaml
      mode: active
  scoreboards:
    scoreboard:
      checks: fills/scoreboard_checks.svh
      # reference_model: fills/reference_model.svh
  coverage:
    groups:
      addition_cg: fills/coverage/addition_cg.svh
tests:
  cases:
    wrap_to_zero: fills/tests/wrap_to_zero_body.svh
    adder_smoke: fills/tests/adder_smoke_body.svh
  hierarchical_sequences: fills/tests/hierarchical_sequences.svh
```

## testplan.yaml

| 区块 | 字段 |
| --- | --- |
| `dut_behaviors` | 每条预期行为填写 `id`、`name`、`desc`。 |
| `testpoints` | 每个 testpoint 填写 `id`、`name`、`desc`、`cases`。每个 case 填写全局唯一的 `id`，以及 `name`、`stimulus`、`check`、`behavior_refs` 和 `coverage_refs`。 |
| `covergroups` | 每个覆盖组填写 `id`、`name`、`desc`、`coverpoints`。每个覆盖点填写 `id`、`name`、`sample`、`bins`。每个 bin 填写 `id`、`name`、`condition`。采样方式和 bin 条件用自然语言描述。 |

完整的 UCAgent 计划中，`id` 用小写下划线格式，`name` 含中文。`behavior_refs` 引用行为 ID，`coverage_refs` 引用三段式路径 `<组ID>.<点ID>.<bin ID>`。UCAgent 检查每条行为、每个 bin 均有用例对应，每个用例至少引用一条行为。`ucuvmgen` 从 `covergroups` 读取覆盖组 ID，从 `testpoints[].cases[]` 读取测试用例 ID。 [Adder 测试计划示例](../examples/adder/testplan.yaml)

```yaml
dut_behaviors:
- id: unsigned_add_modulo
  name: 无符号加法低位结果
  desc: 两个已知 32 位输入稳定后，sum 等于数学和的低 32 位。
testpoints:
- id: arithmetic_result
  name: 算术结果检查
  desc: 检查普通加法和 32 位边界处的回绕。
  cases:
  - id: wrap_to_zero
    name: 加法回绕到零
    stimulus: 发送 0xFFFF_FFFF + 1。
    check: Scoreboard 在稳定采样后检查 sum 等于 0。
    behavior_refs:
    - unsigned_add_modulo
    coverage_refs:
    - addition_cg.sum_range.at_limit
  - id: adder_smoke
    name: 三类算术和冒烟测试
    stimulus: 依次发送 2 + 3、0xFFFF_FFFF + 1 和 0xFFFF_FFFF + 2。
    check: Scoreboard 检查稳定后的三个结果依次为 5、0 和 1。
    behavior_refs:
    - unsigned_add_modulo
    coverage_refs:
    - addition_cg.sum_range.below_limit
    - addition_cg.sum_range.at_limit
    - addition_cg.sum_range.above_limit
covergroups:
- id: addition_cg
  name: 加法结果范围
  desc: 覆盖数学和相对于 32 位边界的三个范围。
  coverpoints:
  - id: sum_range
    name: 完整数学和
    sample: 从 Monitor 的事务读取两个操作数，零扩展到 33 位后相加。
    bins:
    - id: below_limit
      name: 低于回绕边界
      condition: 数学和小于 2^32。
    - id: at_limit
      name: 恰好回绕到零
      condition: 数学和等于 2^32。
    - id: above_limit
      name: 高于回绕边界
      condition: 数学和大于 2^32。
```

同步时用 `--testplan` 指定计划文件。这个参数中的相对路径以执行命令的目录为基准。`testbench.yaml` 保存登记的 ID 和填充路径，计划文件的路径通过命令传入。完整生成时也可以传 `--testplan`，用同一份计划补充描述注释并校验登记项。

从 `ucuvmgen` 包目录复制示例后，再执行同步命令。

```bash
mkdir -p output
project="$(mktemp -d "$PWD/output/adder-sync-XXXXXX")"
cp -R examples/adder/. "$project/"
ucuvmgen testbench coverage -s "$project/testbench.yaml" --testplan "$project/testplan.yaml"
ucuvmgen testbench tests -s "$project/testbench.yaml" --testplan "$project/testplan.yaml"
```
