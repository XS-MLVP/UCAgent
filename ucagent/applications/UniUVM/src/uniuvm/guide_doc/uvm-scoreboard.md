# Scoreboard 与参考模型编写规范

Scoreboard 根据 `testplan.yaml` 的 `dut_behaviors` 和用例的 `check` 实现可跨用例复用的检查。Monitor 提供 DUT 实际接受的输入、配置和产生的输出，参考模型按规格生成预期结果，Scoreboard 按协议配对、比较并报告差异。用例负责激励与场景完成条件，Coverage 记录目标场景是否发生。

```text
输入与配置的观测 -> 参考模型 -> 预期结果 --+
                                           +-> Scoreboard 配对并比较
DUT 输出的观测 ----------------------------+
```

比较粒度取决于规格和接口可观测的行为。以存储器为例，可以按地址维护写入后的预期值，再检查读回。对分拍传输的包，可以分别检查长度和数据完整性，也可以先将输入拍组装为预期包，再与输出 Monitor 重建的实际包比较。输入和输出事务类型不同时，先将两者转换成可比较的表示。

## 明确每项检查的输入与判定

| 要确定的内容 | 实现要求 |
| --- | --- |
| 输入和配置 | 记录来源 Agent、事务字段、采样点和接受条件。以协议实际接受的请求、有效写入和复位事件推进模型。Sequence 的请求和 Driver 的响应各有用途，端到端检查使用 Monitor 对接口活动的观察。 |
| 预期结果 | 从规格和已接受的输入计算应有的值、顺序或允许结果集合。模型只保留影响检查的状态，例如地址映射、寄存器配置、每通道队列或当前包的位置。模型所检查的规则应能追溯到规格与计划条目。 |
| 实际结果 | 定义哪条 Monitor 事务携带待比较的输出，以及哪个字段或事件证明输出有效。规范允许的延迟范围、未定义字段和保留位分别按规格处理。检查四态数据时保留 `logic`，并明确对 `X/Z` 的判定。 |
| 配对和结束 | 明确每次请求对应几个结果、如何识别这些结果、何时算超时，以及复位时如何处理在途事务。缺少关键信号、配置或关联标识时，记录受影响的检查和需要补齐的观测。 |

预期状态应有独立来源。以 CSR 读回为例，可以用观察到的有效写入更新软件镜像，再用 DUT 的读回值做比较。若使用 RAL，先确认镜像的更新时机和适用的访问语义，避免用本次读回先更新镜像再拿同一值比较。模型可以按事务更新。只有规格要求核对固定延迟、同拍优先级或中断生效时机时，才为这些规则保留周期和事件信息。

## 选择参考模型的实现

| 情况 | 常见写法 |
| --- | --- |
| 一条观测已经包含输入和输出 | 在 `checks` 中用函数计算预期值并立即比较。例如组合 Adder 对同一次稳定采样的 `a`、`b`、`sum` 做比较。 |
| 结果依赖历史状态或跨接口输入 | 用 SystemVerilog 类或函数维护映射、队列和配置，按已接受的事务更新状态。若多项检查共享预测逻辑，可把模型提取到单独的 `reference_model` 头文件。 |
| 有独立维护的算法或架构模型 | 在 SV 侧准备模型所需的操作、数据和配置，调用外部模型并取得可对齐的预期结果。C/C++ 模型可通过 DPI-C 接入，处理器模型也可通过专门的接口接入。外部模型的编译、链接和运行由项目的构建配置负责。 |

OpenTitan UART 在 Scoreboard 中用分析 FIFO 接收总线和串口观测，并维护发送、接收及发送中的队列状态。FIFO 余量和水位检查需要在规格规定的时刻更新预期，即使字节值本身可以按顺序比较。[UART DV 文档](https://opentitan.org/book/hw/ip/uart/dv/index.html#scoreboard) · [UART Scoreboard 源码](https://github.com/lowRISC/opentitan/blob/master/hw/ip/uart/dv/env/uart_scoreboard.sv)

OpenTitan AES 在观察到完整操作后调用 C 或 OpenSSL/BoringSSL 模型，将预测结果和硬件输出比较。CORE-V 的 Step and Compare 以指令退休为比较点，用退休顺序关联 DUT 和模型的结果，并比较 PC、寄存器与相关 CSR。这两种用法都需要明确比较的事务粒度和可见状态。[AES DV 文档](https://opentitan.org/book/hw/ip/aes/dv/index.html#scoreboard) · [CORE-V Scoreboard 文档](https://docs.openhwfoundation.org/projects/core-v-verif/en/latest/cv32_env.html#core-scoreboard)

## 事务配对与仿真收尾

- **顺序有保证时用队列。** 按协议的顺序域保存预期结果，例如每个通道各维护一个队列。乱序结果按协议 ID、通道或地址等字段关联。一个键可有多笔在途事务时，按协议保留必要的次序或子标识。
- **按协议事件处理并发。** 多个 Monitor 在同一仿真时刻发布的顺序不代表 DUT 的业务顺序。若这个顺序影响预测，例如多通道设计中同拍发生入队和选通，使用观测中的周期或事件标识进行归并，再按规格规定的先后更新。资料不足时说明该检查缺少哪类事件。
- **区分未决和失败。** 如果实际结果可能先被发布，可分别缓存预期与实际，待双方到齐再比对。按规格规定的窗口报告超时。值不一致、重复结果、无来源结果和到期缺失应有可区分的诊断。报告至少给出预期值、实际值和足以定位事务的通道、地址、ID 或包内拍号。
- **在可观测的复位点对齐状态。** 按复位语义恢复模型默认值，清除被取消的事务，避免把复位前的结果与复位后的请求配对。用例在结束前等待应完成的结果，`check_phase()` 检查仍须完成的待配对事务。对预期会发生比较的用例，确认相关比较确实执行过。

以多通道数据传输的端到端检查为例，模型可以按下面的事件推进状态。

1. Register Monitor 观察到有效配置写入时，更新该通道的使能、优先级和包长编码。按规格规定的生效时点使用这些配置。
2. Channel Monitor 观察到 `valid && ready` 时，将接受的数据写入对应通道的预期队列。若检查仲裁，模型要根据选通时刻的候选通道和优先级独立预测通道 ID。
3. Formatter Monitor 根据接口协议重建实际包，Scoreboard 比较通道 ID、包长及逐拍数据。若检查范围只涉及选中通道的数据顺序，可以用 DUT 报出的通道 ID 定位队列，检查结论限于该通道的数据与顺序。

## 使用生成的 Scoreboard

1. 从 `testbench.yaml` 的 `env.scoreboards.<实例>.checks` 定位实现，从 `.uniuvm/preview/env/<项目>_<实例>.svh` 确认填充位置和完整的事务类型。生成器创建 Scoreboard 实例，将各 Agent 的分析端口连接到相应的 `uvm_analysis_imp_<实例>`。在具体类的填充中沿用模板签名，重写所需的 `write_<Agent实例名>()`。
2. `write_*()` 是 Monitor 发布事务时同步调用的函数。即时比较、更新模型和入队可以在这里完成。需要等待时，在 `build_phase()` 创建 `uvm_tlm_analysis_fifo`，由 `write_*()` 调用 `fifo.write(item)`，在 `run_phase()` 中用 `fifo.get(item)` 取出处理。FIFO 传递对象句柄。需要跨回调保留内容时，保存必要字段的快照，或使用发布后保持稳定的事务。需要修改对象时使用自己的副本。
3. `reference_model` 可选，路径相对于 `testbench.yaml`。生成器把该文件 include 到具体 Scoreboard 类体，再展开 `checks`。模型可以是嵌套的普通 SV 类，由 `checks` 在 `build_phase()` 创建并调用，外层组件定义及分析端口由生成器提供。

```yaml
env:
  scoreboards:
    scoreboard:
      reference_model: .uniuvm/fills/adder_ref_model.svh
      checks: .uniuvm/fills/scoreboard_checks.svh
```

## Adder 示例

`.uniuvm/fills/adder_ref_model.svh` 定义按 32 位截断的预期结果。这个无状态模型也可以直接写为 `checks` 中的函数。

```systemverilog
class adder_ref_model;
  function logic [31:0] predict(logic [31:0] a, logic [31:0] b);
    return a + b;
  endfunction
endclass
```

`.uniuvm/fills/scoreboard_checks.svh` 接收稳定采样后的观测，以 `sum` 作为实际结果。

```systemverilog
adder_ref_model ref_model;

virtual function void build_phase(uvm_phase phase);
  super.build_phase(phase);
  ref_model = new();
endfunction

virtual function void write_agent(adder_txn_pkg::adder_txn item);
  logic [31:0] expected;
  expected = ref_model.predict(item.a, item.b);

  if ($isunknown({item.a, item.b, item.sum}) || item.sum !== expected) begin
    `uvm_error("ADDER_MISMATCH",
      $sformatf("a=%08h b=%08h expected=%08h actual=%08h",
                item.a, item.b, expected, item.sum))
  end
endfunction
```
