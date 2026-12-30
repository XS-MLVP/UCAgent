# UVM 基本思想与代码职责

UVM 用事务描述一次操作或一次观测，用组件组织驱动、采集、比较和覆盖。在 UnityChip 的环境中，`testbench.yaml` 和 `agent.yaml` 描述组成和连接，生成器提供类、实例和回调，填充文件实现各组件在当前协议或设计中的行为。

## 激励与观测怎样流动

```text
Test → Virtual Sequence → Sequence → Sequencer → Driver → DUT
DUT  → Monitor → Scoreboard、Coverage
```

| 组件或对象 | 负责什么 |
| --- | --- |
| Transaction | 定义一次请求或观测的数据、约束和必要的控制字段，例如地址、数据或授权延迟。 |
| Test、Virtual Sequence | 组织一个场景。协调各 Agent 的启动、复位、执行顺序和完成条件。 |
| Sequence、Sequencer | Sequence 定义要发送的事务或子 Sequence。Sequencer 调度事务并与 Driver 交接。 |
| Driver | 将每笔请求转成符合接口协议的时序操作，需要时将对应响应返回 Sequence。 |
| Monitor | 按接口上实际发生的事件重建观测事务，并通过分析端口发布。保持独立于 Driver 的请求对象和内部状态。 |
| Scoreboard、Coverage | Scoreboard 根据规格和观察证据比较预期与实际，Coverage 统计计划中的场景是否发生。作用域跨 Agent 的关联可以在 Env 层完成。 |
| Agent、Env | Agent 组织一个协议端点。Active 模式拥有驱动路径和采集路径，Passive 模式保留采集路径。Env 实例化组件并连接事务通路。 |

## 组件生命周期和配置

- 在 `build_phase()` 创建子组件和 FIFO 等资源、读取配置，在 `connect_phase()` 连接端口，在 `run_phase()` 执行带时序的驱动、等待或采集。扩展 phase 方法时保留所需的基类调用。
- Component 属于组件层次，使用 Factory 创建时传入实例名和父组件，如 `foo::type_id::create("foo", this)`。Transaction 和 Sequence 属于 Object，通常用 `foo::type_id::create("foo")`。注册宏使用生成或声明的实际类名。
- TB Top 和 Env 会按 `testbench.yaml` 将正确的 virtual interface 放到 Config DB，基类按类型、层级作用域和配置键取得它。填写任务体时使用基类已有的 `vif`。需要新增配置时，先确认配置由谁设置、何时设置，以及接收端使用的类型和键。
- 生成的 Test 会 raise objection、执行已配置的启动复位、启动该用例的 Virtual Sequence，然后在 Sequence 返回时 drop objection。用例需要观察响应、确认比较发生或等待协议收尾时，在场景完成条件中明确等待。长期运行的 Monitor 随 phase 结束。

## 请求、响应和观测

- 单接口 Sequence 可用 `start_item(req)`、设置字段或随机化、`finish_item(req)` 交付请求。需要读回结果时，先确认该 Driver 会为这一请求回送响应，再按事务契约调用 `get_response(rsp)`。这是 Sequence 和 Driver 的请求响应通路。
- 生成的 Driver 基类已有 `get_next_item()`、响应 ID 关联和 `item_done()`。填充负责接口时序及响应内容。完成条件要对应实际握手、读回或协议约定的结果。
- 环境的观察通路从 Monitor 的 `publish()` 开始。一笔操作可以同时产生给 Sequence 的响应和给 Scoreboard、Coverage 的观察事务。Monitor 从信号取值，例如读命令被采样时记下地址，在回读有效后补齐观测结果。
- 分析端口把同一条观测的对象句柄传给各个订阅者。每次发布使用新的快照，订阅者修改数据时操作自己的副本。关联需要等待的处理可以由内部任务线程完成，分析回调在当前时刻返回。相关 SV 写法见 [SystemVerilog 验证编写指南](sv-verification.md)。

## 复用和场景边界

- 复用 Agent 时，可以一并复用事务类型及直接产生该事务的 Flat Sequence。每次使用仍需核对当前 Agent 的协议角色、接口和事务类型。
- Hierarchical Sequence 适合在同一底层 Sequencer 上组合可复用的多步操作。Virtual Sequence 负责协调一个具体场景所需的接口，例如先配置 MCDF 寄存器，再向 Channel 送数据，最后安排 Formatter 授权。
- Scoreboard 从规格与观察到的输入计算预期结果，处理跨周期或跨接口的匹配。Coverage 记录已经发生的采样条件。只有测试实际触发了计划里的行为，相关观察和检查才有证据。
- 按 `testplan.yaml` 的 `stimulus`、`check` 和覆盖目标追踪每个场景。先确定激励由谁发、结果在哪里观察、由谁判定，再把代码写到对应的 fill。
