# SystemVerilog 验证编写指南

编写 fill 前，先打开对应的 `.uniuvm/preview/` 源码，确认填充位置、可用类型和接口句柄。涉及驱动或采集时，先从协议确定信号归属、握手条件、采样相位和复位行为。本文按声明、数据、接口、时序和场景的顺序组织。

## 填充位置和声明

| 填充位置 | 常见内容 |
| --- | --- |
| `module` 或 `interface` 内 | 信号和事件声明、`assign`、`initial`、clocking block、并发断言。 |
| `class` 内 | `typedef`、成员变量、构造函数、`function`、`task`、covergroup。 |
| `function` 或 `task` 体内 | 局部变量、赋值、条件和循环。事件等待和延时放在 task 中。 |
| 已生成的 `covergroup` 体内 | `coverpoint`、`bins` 和采样条件。采样参数和声明范围以生成的代码为准。 |

- 填写已有方法的函数体时，沿用外层声明。覆盖基类方法时，使用预览中的方法名、返回类型和参数声明。
- 局部变量写在所在块的执行语句之前。需要中途引入变量时，可新建一个 `begin : label ... end` 块，并在块首声明。常量用 `localparam`，来自其他包的类型可用 `pkg::type_name`。
- 向调用者写回结果时可用 `output` 参数。返回前需要等待时钟或请求时，用 `task`。UVM 的 `write()`、`publish()` 等 function 回调在当前仿真时刻完成，等待工作交给任务线程。
- 在语句位置使用 UVM 日志宏时，给 `if` 和 `else` 分支写完整的 `begin ... end`，让宏展开后的语句归属清楚。

## 数据类型、位宽和比较

| 需求 | 常用写法 |
| --- | --- |
| 保留 DUT 的 `X/Z` | 用 `logic` 保存原始采样。只需要 `0/1` 的激励或标志可以用 `bit`。 |
| 判断握手确实有效 | 用 `valid === 1'b1 && ready === 1'b1`。普通的 `==` 或 `!=` 遇到未知位时可能得到 `X`。 |
| 检查输出中的未知值 | 用 `$isunknown(actual)` 单独报错。期望值已知时，`actual !== expected` 也会把实际值中的 `X/Z` 判为不匹配。 |
| 控制运算位宽和符号 | 给掩码、地址等常量写明位宽，例如 `8'h04`。无符号运算可显式补零，有符号运算先确认操作数的位宽和 signed 属性，再使用有符号类型或 `$signed(...)`。 |
| 组合、截取位域 | `{hi, lo}` 拼接位向量。`data[byte_idx*8 +: 8]` 从指定位置向高位取固定宽度的 8 位。 |
| 表达协议状态和布局 | `typedef enum logic [1:0] {IDLE, ACTIVE, DONE} state_e;` 定义有类型的状态。`struct packed` 适合表示位宽固定的报文头或寄存器布局。 |

例如 32 位 Adder 的参考计算可以保留第 33 位，再分别取得 DUT 应输出的低 32 位和数学和的进位。

```systemverilog
logic [32:0] full_sum;
logic [31:0] expected_sum;
logic carry;

full_sum = {1'b0, a} + {1'b0, b};
expected_sum = full_sum[31:0];
carry = full_sum[32];
```

## 事务句柄和集合

`saved = observed;` 复制的是句柄，两者引用同一个对象。Monitor 发布前为每笔完成的观测创建新事务，发布后保持对象内容稳定。订阅者需要自行修改或需要防止原对象被改动时，可用 `$cast(snapshot, observed.clone())` 获得有正确类型的副本，检查转换结果，并确认事务的字段注册或 `do_copy()` 包含需要保留的内容。

| 集合 | 常见用途 |
| --- | --- |
| `byte unsigned payload[];` | 动态数组，存放长度随事务变化的载荷。用 `payload = new[length];` 分配，再用 `foreach (payload[i])` 逐项处理。 |
| `item_t pending[$];` | 队列，按到达顺序保存待检查事务。用 `push_back()` 追加，确认 `size() > 0` 后再 `pop_front()`。 |
| `item_t pending_by_id[id_t];` | 关联数组，按 ID 匹配乱序返回。取出前用 `exists(id)` 判断，匹配后用 `delete(id)` 清理。同一个 ID 能同时挂多条请求时，需要为该 ID 保留队列。 |

可在 `write_*()` 回调中保存快照、更新队列或立即比较。需要阻塞等待时，在任务线程中处理。复位时按协议决定哪些未完成事务可以用 `pending.delete()` 清理。跨端口配对还需约定同一拍上的先后顺序和未配对项的处理。

## 接口连接与驱动归属

`interface` 实例承载实际信号，`virtual interface` 句柄让 Driver 和 Monitor 在类中访问该实例。填充代码使用生成的 `vif`。接口声明已有 `modport` 时，按选定的角色及其方向访问。物理端口映射写在 `testbench.yaml`，编写规则见 [testbench.yaml 编写规范](uvm-testbench.md)。

- TB Top 的连续连线常用 `assign`。`initial` 或 Driver 的 task 用于按协议在仿真过程中改变信号。每个需要驱动的信号应有明确的驱动者。
- 由模板创建的时钟和复位，在接口中作为观察条件读取。额外的顶层时序行为放到 TB Top 的 fill，并检查有没有重复驱动。
- Monitor 读取实际接口值，条件满足时再组装事务。需要通过层次路径观察内部信号时，在 TB Top 集中连接到明确的观察信号，由对应 Monitor 发布。

## 时序、赋值与采样相位

| 写法 | 语义和用途 |
| --- | --- |
| `@(posedge vif.clk);` | 等待下一次上升沿。读取时仍需区分 DUT 在该沿采到的值和该沿更新后的值。 |
| `@(posedge vif.clk iff (vif.rstn === 1'b1));` | 只响应复位已释放时的上升沿。需要观察复位期间的信号时，保留采样沿，在任务体内区分状态。 |
| `wait (vif.req === 1'b1);` | 等待电平条件成立。调用时条件已成立就立即继续。在循环中需等待下一次协议事件，避免重复处理同一请求。 |
| `repeat (cycles) @(posedge vif.clk);` | 等待指定拍数。先确定从哪条边沿开始计数。 |
| `@(vif.sample_done);` | 等待显式的 SV event。触发方调用 `vif.notify_sample();`，由 interface 内的函数执行 `-> sample_done;`。观察方须先建立等待。需要保留的数据放入事务或队列。 |

在时钟接口中，clocking block 可以明确采样和驱动相位。下面的 `input #1step` 取得时钟事件发生前的值，适合判断 DUT 在该沿看到的握手。输出方向从测试平台的视角定义。

```systemverilog
clocking mon_cb @(posedge clk);
  default input #1step;
  input valid, ready, data;
endclocking

clocking drive_cb @(negedge clk);
  default output #0;
  output valid, data;
endclocking
```

Monitor 通过 `@(vif.mon_cb);` 等待采样，再读取 `vif.mon_cb.valid` 等采样值。Driver 可通过 `@(vif.drive_cb);` 和 `vif.drive_cb.valid <= item.valid;` 在下降沿驱动，为下一次上升沿建立输入。这个相位适用于示例的上升沿握手协议，实际接口以规格为准。

Scoreboard 的局部运算和 Monitor 的快照赋值通常使用阻塞赋值 `=`。直接在 `@(posedge clk)` 返回后读取 DUT 寄存器，可能早于该沿的非阻塞赋值 `<=` 生效。对读响应或同步状态，使用协议约定的数据有效时点采集。组合接口则在输入建立后按测试平台约定等待稳定，再通知 Monitor。需要实时间隔的延时写明单位，例如 `#1ns`，并确认仿真的精度设置。

## 并发、复位与超时

每次观察循环至少要有一个能等待新事件的操作。用 `forever` 持续处理总线，只有等待条件或生命周期确实独立时，再拆分线程。时钟采样和异步复位需要共享半包、计数器或待配对请求时，明确哪个线程更新状态，以及同时发生时的优先级。

| 写法 | 行为 |
| --- | --- |
| `fork ... join` | 等所有分支结束。用于并行采集多个独立事件或并发完成多个任务。 |
| `fork ... join_any` | 任一分支结束后父线程继续，其他分支仍在运行。用于响应和超时竞争时，必须收尾。 |
| `fork ... join_none` | 父线程直接继续。父线程阻塞或结束后子线程才开始执行，需要明确后续的等待和退出条件。 |

在循环中用 `fork ... join_none` 派发工作时，可在 fork 块的声明区写 `automatic int lane = i;`，为每次派发保存独立的索引。module 或 interface 里的辅助 task 若会被并发调用，可用 `task automatic` 让每次调用持有独立的局部变量。

下面的代码等待响应边沿或超时。外层 fork 把 `disable fork` 的作用范围限定在本次等待。此写法要求在响应边沿到来前启动等待。若响应恰好在超时边界时也必须按确定的顺序处理，可以改为在同一采样循环先检查响应，再判断剩余拍数。

```systemverilog
bit response_seen;

response_seen = 0;
fork
  begin
    fork
      begin
        @(posedge vif.done);
        response_seen = 1;
      end
      begin
        #(timeout);
      end
    join_any
    disable fork;
  end
join
```

## 接口断言

接口局部的时序规则可以在 `interface` 或 TB Top 写并发断言。例如出现反压后，下一个时钟沿仍需保持 `valid` 和数据。跨事务的功能结果及顺序检查见 [UVM Scoreboard 编写规范](uvm-scoreboard.md)。

```systemverilog
assert property (@(posedge clk) disable iff (rstn !== 1'b1)
                 (valid && !ready) |=> (valid && $stable(data)))
  else $error("Data changed before the transfer completed");
```

- 对这里使用的单拍条件，`|->` 从触发拍开始检查后件，`|=>` 从下一拍开始检查后件。
- `$stable(signal)` 比较当前样本与上一个样本。使用 `$past(signal)` 时，先确定复位释放后是否已有可用的历史样本。
- task 或 function 内检查当前计算结果时，可以用立即断言 `assert (condition) else ...`。Testplan 中按事务统计的 covergroup 写法见 [UVM 功能覆盖率编写规范](uvm-coverage.md)。

## 随机化激励与约束

先确定用例必须到达的场景，再选择可以变化的参数。例如要在 FIFO 满时验证反压，先通过协议操作让 FIFO 到达满状态，再随机化后续输入数据和发送间隔。关键边界需要稳定触发时，可以直接指定值或把边界写入用例约束。实际激励是否命中场景仍由相应的观测条件确认。

| 需求 | 写法 |
| --- | --- |
| 随机化事务字段 | 用 `rand` 声明参与求解的字段，通过 `obj.randomize()` 求解对象的约束。响应字段和 Monitor 采样字段由各自的实现赋值。 |
| 为一次调用增加条件 | 用 `obj.randomize() with { ... }`。类约束和本次的内联硬约束一起求解。内联约束引用同名的调用方变量时，用 `local::变量名`。 |
| 随机化局部参数 | 用 `std::randomize(var1, var2) with { ... }`，适用于场景自己的数据、延迟或次数。求解范围由传入的变量与约束明确给出。 |
| 调整出现权重 | 用 `dist`。`value := weight` 给该值指定权重，`[lo:hi] := weight` 给区间里的每个值同样权重，`[lo:hi] :/ weight` 将权重分配给整个区间。权重控制随机倾向，关键场景需要稳定命中时用明确约束。 |

### 对象约束和用例约束

复用对象表达协议允许的取值，用例再限制本次要执行的场景。下面的示例用地址集合和读操作约束定义合法请求。

```systemverilog
class reg_request;
  rand bit [7:0] addr;
  rand bit [31:0] data;
  rand bit write;

  constraint legal_access {
    addr inside {8'h00, 8'h04, 8'h08};
    if (write == 1'b0) data == '0;
  }
endclass
```

在任务体中，选择对指定地址执行一次写操作，同时让写入数据保持随机。

```systemverilog
reg_request req;
bit [7:0] addr = 8'h04;

req = new();
if (!req.randomize() with {
  addr == local::addr;
  write == 1'b1;
}) begin
  $fatal(1, "Could not randomize a write to address %h", addr);
end
```

### 带权重的场景参数

下面随机选择等待拍数。关键场景要求先等待时，可以改用 `wait_cycles inside {[1:4]};`，明确排除零拍。

```systemverilog
int unsigned wait_cycles;

if (!std::randomize(wait_cycles) with {
  wait_cycles dist {0 := 4, [1:4] :/ 6};
}) begin
  $fatal(1, "Could not randomize the wait interval");
end
```

检查每次求解的返回值。求解失败时报告场景和关键参数，并结束该次测试，避免继续使用未成功求解的对象。把协议硬约束放在事务定义，把只适用于当前用例的约束放在 Sequence 或调用处。随机 seed 由仿真启动配置统一记录，日志中保留足以复现问题的关键输入。
