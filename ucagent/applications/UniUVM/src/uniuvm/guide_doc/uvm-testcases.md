# UVM 测试用例实现规范

用例把验证计划中的场景落实为一段可执行的激励，并在明确的时点判断结果。每个 case 由生成器创建一个 UVM Test 和一个 Virtual Sequence。Test 创建 Env、管理仿真 phase，并将 Virtual Sequence 启动在 Env 的 Virtual Sequencer 上。用例填充负责场景本身。

## 将计划转成可执行场景

| 计划内容 | 实现时要确定的事项 |
| --- | --- |
| `stimulus` | 建立初始状态，确定每步操作使用的 Agent、参数、先后关系与并发条件。需要先观察某个事件才能发起下一步时，把这个依赖写进用例。 |
| `check` 和 `behavior_refs` | 逐项确定在哪观察到结果、用哪个预期值比较、何时可以报告通过或失败。共享的数据和协议检查由 Scoreboard 或断言负责。用例负责场景特有的条件，例如只有一次响应、静默若干拍或复位后完成第一次传输。 |
| `coverage_refs` | 确认输入能触发对应 bin 的实际采样条件。对照 Monitor 的发布时点、覆盖组的 `iff` 和 bin 表达式，安排相关的握手、响应或状态转换。 |

定向激励适合复位、错误注入和精确边界。约束随机适合在已建立的场景内变化地址、数据、长度或延迟。先确定必须满足的条件，再随机化可变参数，并检查求解结果。用例的名称和失败信息应能定位正在执行的操作，随机运行的 seed 由运行配置记录，便于复现。 对象随机化、内联条件和分布权重见 [SystemVerilog 随机化激励与约束](sv-verification.md#随机化激励与约束)。

## 选择 Sequence 层次

| 层次 | 挂载位置 | 编写位置与职责 |
| --- | --- | --- |
| Flat Sequence | 对应 Agent 的底层 Sequencer | 放在 Agent 的 `sequences` 填充中。直接创建并发送该 Agent 的事务，例如读一个地址或发送多个数据字。把可复用的地址、数据、长度和等待策略作为参数。 |
| Hierarchical Sequence | 同一个底层 Sequencer | 可选，项目共享定义写在 `tests.hierarchical_sequences` 指向的文件中。组合该接口上的多个子 Sequence，例如先写配置再读回。对子 Sequence 调用 `child.start(get_sequencer(), this)`，以便组合可以运行在同型 Agent 的不同实例上。 |
| Virtual Sequence | Env 的 Virtual Sequencer | 每个 case 对应的填充位于 `tests.cases.<case_id>`。通过 `p_sequencer.<实例名>_seqr` 启动各接口的子 Sequence，协调先后、并发和场景完成条件。事务由子 Sequence 交给底层 Sequencer。 |

同一条 Flat Sequence 可以发送多笔事务。是否需要 Hierarchical Sequence，取决于多个用例是否要复用由现有操作组成的一段流程。Virtual Sequence 即便只用一个接口，也可以直接启动这个接口的 Flat Sequence。

从 `.uniuvm/preview/tests/<case_id>.svh` 查看计划注释、生成类和 `body()` 的填充位置。该填充写任务体语句。共享 Hierarchical Sequence 文件写完整类和 `body()`，通过 Factory 创建时登记其实际类型。可用底层 Sequencer 以 `.uniuvm/preview/env/<项目名>_vseqr.svh` 为准。生成的 `get_<Agent实例名>_vif()` 位于 `.uniuvm/preview/tests/base/<项目名>_vseq_base.svh`。

### 管理 Agent 的 Flat Sequence

从 `env.agents.<实例>.spec` 找到 `agent.yaml`，查看 `sequences` 和已有 fill。已有操作直接复用，需要调整参数或行为时编辑登记的 fill。

新增操作时调用 `AddUvmAgentSequence`。`spec` 取自 Agent 的配置，是相对于 `testbench.yaml` 的路径。以下参数为 Adder Agent 新增 `add_boundary`。

```json
{"spec": ".uniuvm/agents/adder_agent/agent.yaml", "operation": "add_boundary"}
```

工具登记操作、创建缺失的 `fills/sequences/<agent>_<操作名>_seq.svh` 并刷新 Agent 预览。按 `agent.yaml` 的 `sequences.<操作名>` 找到 fill，在其中声明操作参数并实现 `virtual task body()`。生成的类已提供 Factory 注册、构造函数、`item_t` 和 `response_t`。从 `preview/sequence/<agent>_seq_pkg.sv` 核对实际类名。

## 常用 UVM 写法

| 操作 | 写法和使用位置 |
| --- | --- |
| 声明共享 Sequence | 在 `tests.hierarchical_sequences` 对应的文件中，继承 `uc_agent_base_pkg::uc_sequence_base #(REQ_T, RSP_T)`，并实现 `virtual task body()`。两种事务类型相同时可省略第二个类型参数。 |
| 注册并创建对象 | 自定义类用 `uvm_object_utils(类名)` 注册，再用 `类名::type_id::create("实例名")` 创建。用于 `create()` 的 Sequence 构造函数形如 `function new(string name = "类名")`，并调用 `super.new(name)`。生成的 Flat 和 Virtual Sequence 已包含这些定义。 |
| 启动子 Sequence | 用 `child.start(seqr, this)`，第一个参数是实际运行的 Sequencer，第二个参数是当前父 Sequence。先设置参数，或显式调用 `seq.randomize()` 并检查返回值，再启动子 Sequence。`start()` 会执行 Sequence 的生命周期和任务体。 |
| 选择 Sequencer | Virtual Sequence 通过生成的 `p_sequencer.<实例名>_seqr` 取得 active Agent 的 Sequencer，`p_sequencer` 的类型由基类中的 `uvm_declare_p_sequencer` 提供。单接口的 Hierarchical Sequence 可用 `get_sequencer()` 将子 Sequence 启动在同一个 Sequencer 上。 |
| 报告结果 | `uvm_info("ID", message, UVM_LOW)` 记录阶段或事务信息，`uvm_error("ID", message)` 报告检查失败，`uvm_fatal("ID", message)` 用于缺少必要配置、随机化失败或其他无法继续的情形。 |

宏调用前写反引号，下面的注册代码和已有用例的日志宏都采用这一写法。

遇到已有代码中的 `uvm_do` 或 `uvm_do_on` 普通用法时，可以按创建、随机化和执行这几个步骤阅读。`uvm_do_on` 显式指定目标 Sequencer。新填充优先用 `type_id::create()`、`start()` 和显式的事务交接，便于核对参数、约束和目标接口。

### 同一接口上组合两个操作

以下类写入 `tests.hierarchical_sequences` 指向的共享填充。它复用 Agent 的 `add` 操作，在当前 Sequencer 上依次执行回绕到零和回绕至一。

```systemverilog
class adder_wrap_pair_seq extends uc_agent_base_pkg::uc_sequence_base #(
  adder_txn_pkg::adder_txn
);
  `uvm_object_utils(adder_wrap_pair_seq)

  function new(string name = "adder_wrap_pair_seq");
    super.new(name);
  endfunction

  virtual task body();
    adder_seq_pkg::adder_add_seq add;
    add = adder_seq_pkg::adder_add_seq::type_id::create("add");
    add.a = 32'hffff_ffff;
    for (int unsigned offset = 1; offset <= 2; offset++) begin
      add.b = offset;
      add.start(get_sequencer(), this);
    end
  endtask
endclass
```

用例的 `body()` 填充只需要实例化并启动这条共享 Sequence。

```systemverilog
adder_wrap_pair_seq seq;

seq = adder_wrap_pair_seq::type_id::create("wrap_pair");
seq.start(p_sequencer.agent_seqr, this);
```

## 发送事务和接收响应

一次驱动交接从创建事务开始。`start_item(req)` 等待该事务获得 Sequencer 授权，随后可以设置字段或进行无延时随机化。`finish_item(req)` 提交事务并等待 Driver 完成交接。等待下一拍、等待握手或引入协议延迟由 Driver 或场景在这段交接之外组织。

当 Driver 明确为某类请求返回响应时，在发起请求的 Sequence 中调用 `get_response(rsp)`。请求与响应类型以该 Agent 的 `item_t` 和 `response_t` 为准。生成基类会为 Driver 返回的响应关联请求 ID。发送多笔带响应的请求时及时消费响应。存在多个未完成请求时，按照协议和响应 ID 关联结果。

例如，MCDF 寄存器 Agent 的 Driver 对读命令返回读回数据。下例放在该 Agent 的 Flat Sequence fill 中。`readback` 供调用方检查此次操作的结果，共用的寄存器功能检查仍由 Scoreboard 根据 Monitor 的观测完成。

```systemverilog
logic [7:0] addr;
logic [31:0] readback;

virtual task body();
  item_t req;
  response_t rsp;

  req = item_t::type_id::create("read_req");
  start_item(req);
  req.cmd = 2'b01;
  req.addr = addr;
  req.data = '0;
  finish_item(req);
  get_response(rsp);
  readback = rsp.data_out;
endtask
```

## 组织并结束场景

- **明确先后与并发。** `start()` 会等待子 Sequence 返回，顺序调用适合有依赖的操作。多个独立接口需要同时推进时，为每个分支使用各自的 Sequence 对象，明确各自什么时候启动、退出。并发 Sequence 如果使用同一个底层 Sequencer，其 item 按 Sequencer 的仲裁规则交错。需要固定顺序的场景应显式安排提交顺序。
- **以观测作为完成条件。** Driver 的事务交接、收到响应、DUT 输出有效、Scoreboard 开始或完成比较可能处于不同的时点。需要只读观察接口时，调用 `get_<Agent实例名>_vif()`，按协议时钟、clocking block 或有效事件采样。若要等一个可能在激励过程中发生的脉冲，先建立观察，或读取记录已发生事件的计数与状态。
- **给等待明确的边界。** 等待响应或完成事件时，按规格设置有限拍数或时间上限。超时消息包含等待的事件、接口与当前观测。要验证静默时，检查整个规定窗口。并发分支在正常结束时应结束各自的操作，失败收尾要保持 Driver 与 Sequencer 的请求交接一致。
- **对齐复位和 phase 生命周期。** 配置 `tb.dut.reset` 时，生成的 Test 先应用复位再启动场景。需要运行中复位时可使用 `p_sequencer.clk_rst_vif.apply_reset()`。复位由项目自定义顶层控制时，沿用该入口。生成的 Test 在 Virtual Sequence 运行期间持有 objection，`body()` 返回前应等到场景所需的检查完成。时序和线程写法见 [SystemVerilog 验证编写指南](sv-verification.md)。

在 MCDF 整包场景中，可先由寄存器接口写包长配置，再启动通道发送和 Formatter 应答。输入发送完成后，用例继续等待输出侧的包结束。如果 Scoreboard 异步处理 Monitor 事务，等待相应检查完成，或核对已完成的比较计数，再结束用例。

## Adder 用例示例

`wrap_to_zero` 启动 Agent 已提供的 `add` 操作。此项目的 Driver 在输入稳定且 Monitor 已有采样机会后才完成交接，Scoreboard 检查观测到的和。

```systemverilog
adder_seq_pkg::adder_add_seq seq;

seq = adder_seq_pkg::adder_add_seq::type_id::create("add");
seq.a = 32'hffff_ffff;
seq.b = 32'd1;
seq.start(p_sequencer.agent_seqr, this);
```

同一个 Flat Sequence 也可用于带约束的场景。这里把 `a` 固定为最大值，再有限地改变 `b`，使每次成功求解的向量都能触发回绕且结果非零。

```systemverilog
adder_seq_pkg::adder_add_seq seq;
bit [31:0] a, b;

if (!std::randomize(a, b) with {
  a == 32'hffff_ffff;
  b inside {[32'd2:32'd16]};
}) begin
  `uvm_fatal("ADDER_RANDOMIZE", "Could not select operands for a nonzero wrap")
end

seq = adder_seq_pkg::adder_add_seq::type_id::create("add");
seq.a = a;
seq.b = b;
seq.start(p_sequencer.agent_seqr, this);
```

## 改动现有环境

用例需要的协议操作或观测入口不足时，可以按需补齐现有 Agent、顶层连线、Scoreboard 或 Coverage 的填充及对应配置。保留测试计划和 Agent 实例名集合。共享 Agent 调整字段、响应或 Sequence 时，核对该 Agent 的所有实例、驱动与观察方向及已有消费者。共用 SV 代码放在相应 Agent 或项目共享填充中，由生成器纳入编译。
