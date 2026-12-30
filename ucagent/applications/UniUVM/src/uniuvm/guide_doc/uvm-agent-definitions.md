# Agent 接口和事务编写规范

`agent.yaml` 描述一个协议端点的接口、事务和代码填充位置。接口定义 Driver 可以驱动、Monitor 可以观察的信号。事务定义一次操作或一次观测要交给 Sequencer、Scoreboard 和 Coverage 的数据。协议与角色相同的多个实例可共享一份 Agent 定义。

## 定位填充位置

从 `testbench.yaml` 的 `env.agents.*.spec` 找到 `agent.yaml`。填充路径相对于该 Agent 描述所在目录。优先使用其中已经登记的路径。

| 配置字段 | 填充或引用内容 | 预览中的上下文 |
| --- | --- | --- |
| `interface.declarations` | 接口体内的信号、时钟块或内部事件声明 | `<name>_if.sv` |
| `transaction.definition` | 本地请求和观测事务的字段与 UVM 注册 | `<name>_txn_pkg.sv` 中的 `<name>_txn` |
| `response_transaction.definition` | 本地响应事务的字段与 UVM 注册 | `<name>_rsp_pkg.sv` 中的 `<name>_rsp` |
| `item_type`、`response_transaction.item_type` | 引用已有事务类型，例如 `bus_pkg::request_t` | 在 Agent、Driver 或 Monitor 预览中查找生成器使用的类型名 |

预览位于 Agent 的 `preview/` 或项目的 `.uniuvm/preview/agents/<name>_agent/`。沿预览里的 include 位置查看填充所在的 interface 或 class，并使用模板中的类型名。维护 `agent.yaml` 和填充文件，预览与正式生成源码由生成器维护。

## 接口声明与驱动归属

- 按单个协议端点声明信号。依据 DUT 规格和 RTL 核对数据、地址、标志和握手信号的位宽与方向。共享 Agent 的接口仍描述一个实例，例如三路相同 Channel 共用一份单路声明。
- 声明 Driver 和 Monitor 实际要用的信号。按 DUT 规格和 RTL 的时序要求提供采样时钟、复位或时钟块。若 `testbench.yaml` 已配置公共时钟和复位，接口声明也应与该配置一致。组合 DUT 可以用内部 event 表示采样时机。
- 使用合法的 SystemVerilog 标识符。遇到 RTL 端口语义与关键字重合时，接口可以选用 `packet_end` 之类的名称。实际对应关系由 `tb.dut.ports` 表达。
- 在 `interface.drives` 中列出 Agent 为 active 时由 Driver 驱动并连接到 DUT 的接口信号。每个名字应在接口中声明一次。DUT 输出、由公共时钟与复位模板提供的输入，以及内部采样事件留在列表之外。只采样的 Agent 使用 `[]`。

### 接口填充语法

`interface.declarations` 的内容直接展开在生成的 `interface <name>_if;` 与 `endinterface` 之间。填充中写接口体内的声明，外层 interface 由模板提供。

- 单比特用 `logic valid;`，多比特用 `logic [31:0] data;`。向量位宽写在信号名之前，根据 RTL 保留位宽和符号属性，例如 `logic signed [15:0] sample;`。
- Driver 通过过程赋值驱动的信号声明为变量，例如 `logic data_valid;`。接口体内的普通信号用变量或网线声明，驱动归属用 `interface.drives` 表达。时钟块内的 `input` 和 `output` 从 testbench 的采样和驱动视角描述。
- 用 `event sample_done;` 声明内部同步事件。需要映射到 DUT 的端点声明在 interface 顶层。时钟块引用这些声明，`interface.drives` 使用顶层信号名，例如 `data`，路径 `drive_cb.data` 用于访问时钟块成员。
- 标识符以字母或下划线开头，后续可用字母、数字、下划线和 `$`。保留字需要换名，例如将 `end` 改为 `packet_end`，再用端口映射连接。

需要明确采样和驱动相位时，可以声明时钟块。有关时钟事件与采样偏移的说明，见 [SystemVerilog 验证编写指南](sv-verification.md)。

```systemverilog
logic clk;
logic [31:0] data;
logic valid;
logic ready;

clocking drive_cb @(posedge clk);
  default input #1step output #0;
  output data, valid;
  input ready;
endclocking
```

## 请求、观测与响应事务

- 先确定一次事务的粒度，例如一次寄存器访问、一次输入握手，或一次有效的数据拍。通过协议和测试计划的激励、检查、采样需求来选择字段。
- 请求和 Monitor 发布的观察使用同一个 `item_t`。保留 Sequence 要设置的输入字段，以及 Scoreboard 或 Coverage 从该端点实际需要的观测字段。用 `rand` 标记允许激励随机化的字段，采样结果和 DUT 返回字段由采集逻辑填写。
- 本地事务通过 `transaction.definition` 定义。生成器提供 package、class、基类和构造函数。填充文件直接写类成员、约束和 UVM 注册，注册宏使用生成的具体类名。
- 复用已有类型时用 `item_type`，并确认该类型的源码已纳入编译，生成的 Agent package 可以解析该类型，且字段满足请求和观察的契约。请求只配置 `item_type` 或 `transaction.definition` 其中一项。
- Driver 需要给 Sequence 返回结果时，可以复用请求类型。需要独立响应类型时，用 `response_transaction.definition` 生成本地响应，或用 `response_transaction.item_type` 引用已有类型。独立响应类型用于 Driver 返回对应请求的结果，Monitor 的发布类型仍由请求侧配置决定。

Transaction、Sequence、Driver 与 Monitor 之间的职责关系见 [UVM 基本思想与代码职责](uvm-principles.md)。

### 事务填充语法

`transaction.definition` 和 `response_transaction.definition` 都填在生成的 class 体内。由模板提供 package、class、基类和 `new()`。填充中声明类成员、约束并进行一次 UVM Factory 注册。

- 字段声明以分号结束。随机字段用 `rand logic [7:0] addr;` 这样的写法，采样值用普通字段，例如 `logic [31:0] read_data;`。
- 枚举可以在类内用 `typedef enum ...` 定义。约束写成 `constraint 名称 { 表达式; }`，表达描述允许的随机取值。约束体内的表达式以分号结束。
- 只需要 Factory 注册时使用 `` `uvm_object_utils(<生成的类名>) ``。需要 UVM 字段自动化时使用配对的 `` `uvm_object_utils_begin(...) `` 和 `` `uvm_object_utils_end ``。位向量用 `` `uvm_field_int(...) ``，枚举用 `` `uvm_field_enum(...) ``。同一个类选择一种注册写法。

下面的片段假定预览中的类名为 `reg_bus_txn`。

```systemverilog
typedef enum logic [1:0] {READ, WRITE} command_e;

rand command_e command;
rand logic [7:0] addr;
logic [31:0] read_data;

constraint address_c {
  addr inside {[8'h00:8'h3f]};
}

`uvm_object_utils_begin(reg_bus_txn)
  `uvm_field_enum(command_e, command, UVM_DEFAULT)
  `uvm_field_int(addr, UVM_DEFAULT)
  `uvm_field_int(read_data, UVM_DEFAULT)
`uvm_object_utils_end
```

在 YAML 中，`transaction.definition` 和 `response_transaction.definition` 都填写相对路径。引用外部类型时将字段写成 `item_type: "bus_pkg::request_t"`，或在 `response_transaction` 下填写 `item_type: "bus_pkg::response_t"`。同一事务的本地定义和外部引用二选一。

## MCDF 单路 Channel 示例

这份 Agent 接收一个时钟和低有效复位，Driver 驱动 `data`、`valid`，Monitor 可以观察 `ready`。示例只展示 `agent.yaml` 的接口和事务部分，Agent 的 Driver 与 Monitor 路径仍按该 Agent 的现有配置保留。

```yaml
name: channel
interface:
  declarations: fills/channel_if_declarations.svh
  drives: [data, valid]
transaction:
  definition: fills/channel_txn_definition.svh
```

`fills/channel_if_declarations.svh`

```systemverilog
logic clk;
logic rstn;
logic [31:0] data;
logic valid;
logic ready;
```

`fills/channel_txn_definition.svh`

```systemverilog
rand logic [31:0] data;

`uvm_object_utils_begin(channel_txn)
  `uvm_field_int(data, UVM_DEFAULT)
`uvm_object_utils_end
```

这个事务示例对应一次已接受的数据传输，Monitor 在有效握手时记录 `data`。如果计划还要覆盖等待或空闲状态，再按所需的观察事件和字段扩充事务契约。
