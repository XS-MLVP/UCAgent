# Agent Driver 和 Monitor 编写规范

Driver 按接口协议执行 Sequence 提交的请求，可以把响应交回发起请求的 Sequence。Monitor 从接口上实际发生的事件重建观测事务，供 Scoreboard 和 Coverage 使用。两者共用 Agent 的接口定义，根据各自的职责决定读写哪些信号。

组件的数据流和生命周期见 [UVM 基本思想与代码职责](uvm-principles.md)。选择采样相位、并发观察线程或超时写法时，参照 [SystemVerilog 验证编写指南](sv-verification.md)。

## 定位填充位置

从 `testbench.yaml` 的 `env.agents.*.spec` 打开 `agent.yaml`，按 spec 去重。多个实例可共享一份 Agent 定义。填充路径相对于 `agent.yaml` 所在目录。

| 配置字段 | 实际编辑的内容 | 预览中的上下文 |
| --- | --- | --- |
| `agent.driver.drive_trans` | 执行一笔请求的任务体 | `<name>_driver.svh` 中的 `drive_trans()` |
| `agent.monitor.collect_trans` | 观察并发布事务的任务体 | `<name>_monitor.svh` 中的 `collect_trans()` |

预览位于 Agent 的 `preview/`，也可在项目的 `.uniuvm/preview/agents/<name>_agent/` 查看。先沿预览中的 include 找到填充位置，再核对同一 Agent 的 `interface.declarations`、`transaction.definition` 和响应类型配置。预览展示已有的类型别名和任务签名。字段或信号名有变化时，以当前 `agent.yaml` 和它引用的定义填充为准。

生成器提供外层 class、任务声明和 `endtask`。填充从任务体内的局部声明和语句写起。基类已从 Config DB 取得 `vif`，按当前接口中的字段、时钟或事件名访问，例如 `@(posedge vif.clk);` 或 `@(vif.sample_done);`。

## 按协议确定完成和发布条件

先从 DUT 规格和时序图确定发起方、信号方向、采样点和事务边界。再用 `testplan.yaml` 核对需要观察成功传输、等待、空闲、复位或错误中的哪些事件。

| 协议 | Driver 何时返回 | Monitor 何时发布 |
| --- | --- | --- |
| 组合运算，如 Adder | 建立输入并到达约定的稳定采样点。 | 在约定的采样事件上记录稳定的输入和输出。 |
| `valid/ready`，如 MCDF Channel | 保持待发送的数据和 `valid`，在约定采样沿确认握手后完成该拍。 | 传输检查使用已接受的数据。覆盖反压和空闲时，也采集对应的状态快照。 |
| 定时读回，如 MCDF Register | 发出命令，在协议规定的时刻读回数据。若 Sequence 等待结果，返回与当前命令配对的响应。 | 记录实测命令和地址，在读回有效时补入数据后发布。 |
| 响应型 `req/grant`，如 MCDF Formatter | 观察 DUT 的 `req`，按事务指定的时机驱动 `grant`，在约定的响应完成点返回。 | 观察请求等待和授权，并按首拍、末拍识别数据窗口。计划需要逐拍证据时，在窗口内发布所有数据拍。 |


实现 Driver 或 Monitor 时，按具体协议和测试计划补齐事务定义。例如 Formatter 需要每笔请求指定授权延迟时，可在请求事务增加等待拍数字段；Channel 需要发布复位观察时，可在观测事务加复位状态。字段维护在 `transaction.definition` 或 `response_transaction.definition` 指向的文件中，相关类型或路径有变化时同步登记到 `agent.yaml`。依照 [Agent 接口和事务编写规范](uvm-agent-definitions.md) 更新字段和 UVM 注册，并核对该 Agent 的所有实例和已有 Sequence、Scoreboard、Coverage 对这些字段的使用。

## Driver 实现单笔请求

生成的任务签名为 `protected virtual task drive_trans(item_t item, output response_t response)`。任务体可使用请求 `item`、响应参数 `response` 和虚接口 `vif`。

`uc_driver_base.svh` 的调用顺序如下。

```systemverilog
forever begin
  seq_item_port.get_next_item(item);
  response = null;
  drive_trans(item, response);
  if (response != null) begin
    response.set_id_info(item);
  end
  seq_item_port.item_done(response);
end
```

- 基类每次取得一笔请求就调用一次 `drive_trans()`。任务体驱动这一笔请求，按协议等待握手或完成条件后返回。Sequencer 握手和响应 ID 由基类负责。
- 在 DUT 的采样沿前建立激励。可在另一条时钟沿驱动，或使用接口中已定义的 clocking block。按协议在等待期间保持数据和控制信号，完成后恢复空闲值或交接给下一笔请求。在 `interface.drives` 之外的 DUT 端点只读。
- 需要立即授权、延迟授权或插入空闲时，用请求字段或已有 Agent 配置表达测试意图，Driver 负责把它转换成协议时序。基类等到 Sequencer 提供 item 才进入 `drive_trans()`。需要在首笔请求前或复位期间维持信号空闲值时，先确认已有的初始化或复位处理由谁驱动。
- 测试计划包含背靠背传输时，对照接口时序，确认上一笔完成后返回与下一笔开始驱动之间是否额外消耗一拍。需要连续发出的场景应从 Monitor 的采样或波形确认连续发生。例如 MCDF Register 支持连续读写，单笔读回示例只说明串行读回路径。
- 无需返回结果时赋 `response = null;`。需要返回时，可用 `response_t::type_id::create("response")` 创建已注册的事务对象，再填入该类型实际声明的字段。寄存器读回应在协议规定的采样时刻取得，并与当前请求关联。
- 按事务契约处理等待、复位和超时。用例要观察若干拍反压后继续执行时，核对哪条路径负责解除反压。中途复位时按协议中止、重试或报错，成功响应只对应已经完成的请求。若协议允许多笔在途，先明确请求接受点、响应关联和 Driver 基类所能表达的完成条件。
- 仅供被动观察的 Agent 在 Driver 被误用时，应明确报告该调用无效，例如用 UVM 错误报告说明该 Agent 只支持观察。

## Monitor 定义观察与发布

生成的任务签名为 `protected virtual task collect_trans()`。任务体可通过 `vif` 采样，用 `item_t` 创建事务，再用 `publish(snapshot)` 发布。Monitor 的 active 和 passive 模式使用同一套观察逻辑。

`uc_monitor_base.svh` 在 `run_phase()` 中调用一次采集任务。

```systemverilog
virtual task run_phase(uvm_phase phase);
  super.run_phase(phase);
  collect_trans();
endtask
```

`collect_trans()` 返回时，当前 Monitor 的 `run_phase()` 随即结束。需要在整个运行期观察多次事件时，在任务体里循环等待；只需观察一次时，采集结束即可返回。循环每次迭代应等待时钟、事件或协议变化。

从测试计划反推发布条件。先确定 Scoreboard 或 Coverage 要看到的事件，再确定观察事务的粒度和字段。请求、握手和结果从接口上的实际活动重建，使 Monitor 在独立于 Driver 的情况下也能工作。

- Channel 的数据顺序检查需要成功握手的数据。若还要覆盖反压和空闲，Monitor 也应发布对应观察，例如每拍发布包含 `valid`、`ready`、`accepted` 的快照。只发布成功握手会丢掉这些覆盖证据。
- Formatter 的包内中间拍和包间空闲可能都没有首尾标志。需要检查逐拍数据和包间隔时，应跟踪首拍到末拍的发送状态，并让下游能识别有效发送窗口。
- 若计划需要观察复位、寄存器读回或跨接口关联，先核对真实采样源和时刻。采样字段从接口或已明确的观察机制取得。缺少证据时先定位缺少的信号或事务字段。
- 每次发布前创建新的对象并填好观察字段。基类的 `publish()` 直接把对象句柄交给订阅者，发布后复用同一个对象会改写下游保存的旧快照。
- 协议局部检查可以和采集共用同一份接口快照，例如检查反压期间数据保持稳定。跨接口的功能比较留给 Env 层 Scoreboard。
- 可复用的 Agent Monitor 从本协议接口采集。计划确实需要观测 DUT 内部状态时，明确相关信号、采样时刻和使用者，由设计专用的观察组件提供。例如 MCDF 实际参与仲裁的请求路数要看仲裁器入口的三路请求，Formatter 的 `chid` 只记录选择结果。

### 使用单个采样循环或独立线程

同一个采样点上的采集和检测优先共用一个快照。例如每拍同时采集 `valid/ready/data`，并检查反压期间数据是否保持稳定。对于等待不同事件的观察，可以在 `collect_trans()` 内使用 `fork ... join`。例如一个分支按时钟采样，另一个分支捕获两个时钟沿之间的异步复位。

为每个线程确定采样源和发布条件。需要维护半包、待回读请求等共同状态时，由一个线程负责更新，其他线程传递事件。复位时明确何时丢弃未完成事务，并约定复位沿与正常采样沿重合时采用哪条路径。长期观察线程的等待和退出方式见 [SystemVerilog 验证编写指南](sv-verification.md)。

## MCDF 单路 Channel 示例

示例使用接口信号 `clk`、`rstn`、`data`、`valid`、`ready`，以及事务字段 `data`、`valid`、`ready`、`accepted`。实际名称取自当前 Agent。Driver 示例覆盖复位释放后的普通发送和一拍空闲请求，发送中复位时撤销 `valid`。等待受阻的超时和复位中止的结果由用例或协议契约规定。

`agent.driver.drive_trans` 指向的任务体。

```systemverilog
response = null;

@(negedge vif.clk);
while (vif.rstn !== 1'b1) begin
  vif.valid <= 1'b0;
  @(negedge vif.clk);
end

vif.data <= item.data;
vif.valid <= item.valid;
do begin
  @(posedge vif.clk);
end while (vif.rstn === 1'b1 && item.valid === 1'b1 && vif.ready !== 1'b1);

@(negedge vif.clk);
vif.valid <= 1'b0;
```

`agent.monitor.collect_trans` 指向的任务体。这个例子在复位释放后逐拍发布，可以分辨成功握手、反压和空闲。复位覆盖需要单独规定观测来源。

```systemverilog
item_t snapshot;

forever begin
  @(posedge vif.clk);
  if (vif.rstn !== 1'b1) continue;

  snapshot = item_t::type_id::create("observed");
  snapshot.data = vif.data;
  snapshot.valid = vif.valid;
  snapshot.ready = vif.ready;
  snapshot.accepted = (vif.valid === 1'b1 && vif.ready === 1'b1);
  publish(snapshot);
end
```

## MCDF Register 读回采样片段

下面假定复位已释放，发出一笔读命令后串行等待读回。Driver 在下降沿建立地址和命令，DUT 在下一次上升沿用非阻塞赋值更新输出。示例在随后下降沿取得稳定读回值，再将命令恢复为空闲。

```systemverilog
@(negedge vif.clk);
vif.cmd <= item.cmd;
vif.addr <= item.addr;

@(posedge vif.clk);
@(negedge vif.clk);
response = response_t::type_id::create("read_response");
response.cmd = item.cmd;
response.addr = item.addr;
response.data_out = vif.data_out;
vif.cmd <= 2'b00;
```

Monitor 从接口的命令接受沿记录 `cmd` 和 `addr`，在读回稳定后填上 `data_out` 并发布。这样 Driver 可以给 Sequence 返回结果，Scoreboard 也能独立检查实际观察到的命令和结果。
