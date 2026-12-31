# Adder Agent

这套 Agent 面向两个 32 位操作数的组合加法器。`adder_if` 的 `a`、`b`
连到 DUT 的输入，`sum` 连到输出。Driver 驱动操作数，待输出稳定后调用
`vif.notify_sample()`，由接口函数触发 `sample_done` 事件。Monitor 通过
`@(vif.sample_done)` 等待通知，每笔事务发布一次快照，即使相邻两笔的操作数相同。

## 源码与生成

[agent.yaml](agent.yaml) 声明接口、事务、Sequence 和 Agent。顶层 `name: adder`
作为生成类型和 package 的共同名前缀，例如 `adder_if`、`adder_txn` 和 `adder_add_seq`。
`fills/`
存放信号、事务字段与 UVM 注册宏，以及驱动和采样实现。`fills/sequences/`
存放可复用 Sequence 的实现，例如 [adder_add_seq.svh](fills/sequences/adder_add_seq.svh)。
生成器将填充内容展开到生成文件里，并用 `BEGIN fill` 和 `END fill` 标明来源。

Testbench 的预览中可以在 `preview/agents/adder_agent/` 查看各个 fill 的插入位置。在 `ucuvmgen` 包目录执行以下命令可单独生成 Agent 的完整源码。

```bash
ucuvmgen agent generate examples/adder/agents/adder_agent/agent.yaml -o output/adder-agent
```

编译时先加载 Accellera UVM 1.2 和 `uc_agent_base_pkg`，再编译生成的
`adder_if.sv`、`adder_txn_pkg.sv`、`sequence/adder_seq_pkg.sv` 和
`adder_agent_pkg.sv`。Agent package 引入 Driver、Monitor、Sequencer 和 Agent 类。
[Adder 环境](../../README.md) 会按同样的方式组装这些文件。

## 接入测试平台

在 [testbench.yaml](../../testbench.yaml) 的 `env.agents.<实例名>.spec`
引用 `agents/adder_agent/agent.yaml`，由 Env 创建 `adder_agent_pkg::adder_agent`。
把实例配置为 active 时，调用者可以通过 `get_sequencer()` 取得激励入口；
Scoreboard 和 Coverage 从 `analysis_port` 接收 Monitor 发布的事务。

`adder_seq_pkg::adder_add_seq` 接收两个操作数 `a` 和 `b`，每次
`start(sequencer)` 发送一笔 `adder_txn`。它在 Driver 驱动并完成该请求后返回。

## 可选响应类型

需要单独定义响应时，在 `agent.yaml` 顶层声明 `response_transaction`。

```yaml
response_transaction:
  definition: fills/adder_rsp_definition.svh
```

生成器会生成 `adder_rsp_pkg::adder_rsp`，并接入 Sequence、Sequencer 和 Driver。
编译时将响应 package 放在 Sequence 和 Agent package 之前。已有响应类型也可以通过
`response_transaction.item_type` 引用。

Driver 与 Sequence 填充中，`item_t` 表示请求类型，`response_t` 表示响应类型。
省略这个区块时，两者指向同一个事务类型。Driver 可以按操作返回响应，Sequence 按需调用
`get_response()`。示例的 Monitor 仍发布 `adder_txn`，供 Scoreboard 和 Coverage 使用。
