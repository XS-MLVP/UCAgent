
# CtrlBlock 设计文档

> 模板结构版本：v14.0.0

配套文档：[验证计划](CtrlBlock_verification_plan_zh.md)。

## 产品概述

**模块职责**：接住前端指令，将微操作交给发射队列，并在错误路径出现时协调后端撤销和前端重新取指。

**输入与输出**：前端指令、写回与 CSR/访存反馈进入控制块；对外提供发射、队列分配、退休通知和重定向。

**关键延迟与容量**：入口接收、发射接受、退休不可混为一谈；容量提示不等于已退休。普通提交通知比其 ROB 条件晚一拍，ROB 异常重定向另有五拍路径。

### 职责与边界

CtrlBlock 集成译码、重命名、派发、重排序缓冲区（ROB）及重定向协调。整数/浮点/向量执行结果来自外部，访存数据本身由访存侧处理。FTQ 是前端取指目标队列；解析、提交和重定向是它接收的三种不同消息。

#### 系统上下文

```mermaid
flowchart LR
  FE[前端指令组] -->|指令槽与有效位| CTRL[CtrlBlock]
  CTRL -->|派发微操作| IQ[发射队列]
  CTRL -->|重定向通知| FTQ[前端取指目标队列]
```

FIG-BOUNDARY｜普通指令从哪里进入，派发和重定向又分别送到哪里？｜条件：DefaultConfig 单核实例，仅画前端输入、发射请求与 FTQ 重定向的载荷方向｜结论：发射队列接收微操作，FTQ 接收重定向，两处的有效条件分别判断｜依据：P-INPUT, P-DISPATCH, P-REDIRECT, E-SRC-INPUT, E-ISSUE-OUT, E-SRC-REDIRECT

## 功能说明

### 事务模型

前端以槽位产生指令；接受后可能暂存而非立即译码。微操作经过重命名、派发，只有对应发射队列握手才算该边界传输。写回可能被较老的重定向筛掉；最终由 ROB 退休，满足额外条件才通知 FTQ。冲刷取消受影响的年轻指令，不回滚已经记账的其他存活事务。

### 数据与控制通路

#### 主数据路径

```mermaid
flowchart LR
  FE[前端指令组] -->|有效前缀| DEC[暂存与译码]
  DEC -->|译码结果| REN[重命名]
  REN -->|微操作| DISP[派发]
  DISP -->|选中队列| IQ[发射队列]
```

FIG-DISPATCH｜前端指令怎样到达发射队列？｜条件：DefaultConfig 下未被冲刷的普通发射路径｜结论：前端接收和发射队列接受是不同事件，箭头不代表固定拍数｜依据：P-INPUT, P-DISPATCH, E-SRC-INPUT, E-SRC-DISPATCH, E-PIPE-DISPATCH, E-ISSUE-OUT

#### 逻辑接口与事务约束

| 逻辑接口 | 接口用途 | 生产者 / 消费者 | 方向 | 事务阶段 | 有效与背压约束 |
| --- | --- | --- | --- | --- | --- |
| 时钟 | 为同步逻辑提供采样时钟 | 集成方 / CtrlBlock | 输入 | 采样 | 同步逻辑以上升沿为基准 |
| 复位 | 初始化控制逻辑的有效状态 | 集成方 / CtrlBlock | 输入 | 初始化 | 高有效；先建立复位历史，再采样有效载荷 |
| 核标识 | 标识当前核实例 | 顶层 / CtrlBlock | 输入 | 实例标识 | 为该核提供 hart 标识 |
| 顶层反馈 | 向顶层反馈核的 WFI 状态 | 顶层 / CtrlBlock | 输出 | WFI | 顶层 cpuWfi 是延迟后的状态，不是前端 WFI 握手 |
| 前端交换 | 交换取指输入、解析、提交及重定向反馈 | 前端 / FTQ / CtrlBlock | 输入、输出 | 送指令与反馈 | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 |
| 分支解析输入 | 接收分支执行结果 | 分支执行单元 / CtrlBlock | 输入 | 分支解析 | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 |
| CSR 输入 | 提供单步、融合与异常上下文 | CSR 模块 / CtrlBlock | 输入 | 运行时配置 | 单步、融合使能和异常信息不构成 MMIO 总线 |
| 发射队列 | 向发射队列派发微操作并通知冲刷 | CtrlBlock / 整数、浮点和向量发射队列 | 输入、输出 | 派发 / 冲刷 | 按通道检查 valid，按队列检查 ready，两者同沿有效才记接受；flush 是独立通知 |
| 访存队列反馈 | 返回访存队列释放与恢复信息 | 加载 / 存储队列 / CtrlBlock | 输入 | 出队和恢复 | 分别解释 LQ/SQ 出队、恢复指针和 stall |
| 访存控制 | 与访存侧交换分配与 WFI 信息 | 访存侧 / CtrlBlock | 输入、输出 | 队列分配与 WFI | 分配、WFI 与实际访存返回是不同事件 |
| 派发反馈 | 提供派发所需的资源反馈 | 调度与执行侧 / CtrlBlock | 输入 | 资源可用性 | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 |
| 数据通路冲刷 | 向数据通路传递冲刷事件 | 后端数据通路 / CtrlBlock | 输入、输出 | 撤销 | 采用再寄存的重定向，不与发射侧强制对齐 |
| CSR 反馈 | 向 CSR 提供异常指令信息 | CSR 模块 / CtrlBlock | 输出 | 异常指令反馈 | 按 trapInstInfo 的有效限定解释指令信息 |
| 写回输入 | 接收写回结果与重定向候选 | 执行 / 写回侧 / CtrlBlock | 输入 | 写回及重定向候选 | 按通道 valid、ROB 标识与冲刷条件解释数据 |
| 后端重定向 | 向后端通知撤销与恢复 | 后端消费者 / CtrlBlock | 输出 | 撤销与恢复 | valid 限定指针等载荷，不存在统一的接收 ready |
| 访存反馈 | 接收重放及训练反馈 | 访存侧 / CtrlBlock | 输入 | 重放或训练 | 有效指示区分重放和预测器训练，不将载荷常值视为事件 |
| CSR 控制 | 提供 CSR 运行时控制 | CSR 模块 / CtrlBlock | 输入 | 配置或控制 | 按字段语义使用，不与软件寄存器地址混淆 |
| 退休与异常 | 交换退休、异常及相关访存信息 | ROB 的芯内对端 / CtrlBlock | 输入、输出 | 退休、访存与异常反馈 | 按各子通道的有效条件区分状态、通知和指针 |
| 向量译码上下文 | 为译码提供向量上下文 | 向量与译码控制 / CtrlBlock | 输入 | 配置数据 | 名字中的 toDecode 并不意味着相对 CtrlBlock 一定为输出 |
| 向量异常输入 | 传入向量异常处理忙状态 | 向量异常处理模块 / CtrlBlock | 输入 | 忙状态 | 忙信号不是一条指令的完成脉冲 |
| 向量异常输出 | 输出向量异常相关映射信息 | 向量异常处理模块 / CtrlBlock | 输出 | 映射及异常信息 | 按有效条件解释映射与异常信息 |
| 跟踪接口 | 交换退休跟踪信息 | 跟踪编码器 / CtrlBlock | 输入、输出 | 退休跟踪 | 单独采样跟踪有效信息，不作为普通提交通知 |
| 差分观测 | 向差分环境提供观测信息 | 差分环境 / CtrlBlock | 输出 | 调试 | 仅解释当前构建导出的字段 |
| 性能观测 | 输出性能事件观测值 | 性能监视器 / CtrlBlock | 输出 | 事件计数 | 事件观测不能代替事务握手 |
| 错误通知 | 报告错误事件 | 系统错误监控 / CtrlBlock | 输出 | 报告 | 只用作错误观测，不当作请求完成 |

各组的方向均相对 CtrlBlock；双向协议拆成多个单向扁平字段，按信号说明确认。

#### 子通道与对端责任

| 逻辑接口 | 子通道 | 接受或生效条件 | 采样与载荷 | 等待或取消 | DUT 保证与对端义务 | 行为与证据 |
| --- | --- | --- | --- | --- | --- | --- |
| 前端交换 | 指令组与容量提示 | 第 0 槽及对应槽有效、旧缓冲为空且无译码重定向时，槽位可接收 | 主时钟上升沿检查有效前缀；区分入口采样与译码消费 | 旧缓冲优先；未立即译码的有效尾部可暂存；重定向清有效位 | DUT 按前缀处理；前端提供连续有效前缀，不能把容量提示单独用作接受判据 | P-INPUT、E-SRC-INPUT |
| 前端交换 | FTQ 分支解析 | 对应解析通道有效时通知 | 组合稳定后比较同槽指针、方向及目标；无附加寄存周期 | 无效时忽略载荷；解析不一定是误预测或重定向 | DUT 同槽转发；FTQ 仅在该槽有效时解释载荷 | P-RESOLVE、E-SRC-RESOLVE |
| 前端交换 | FTQ 普通提交通知 | ROB 提交、至少一个提交槽有效且当拍无 ROB 冲刷 | 与来源相隔一拍；有效时采样选中的 FTQ 指针 | 冲刷抑制新普通通知，不据此抹去前一拍已产生的通知 | DUT 按槽选择；FTQ 不将其与独立的调用/返回通知合并计数 | P-COMMIT、E-SRC-COMMIT |
| 前端交换 | FTQ 重定向通知 | FTQ 路径选中且有效时通知 | 以各来源的采样点核对目标；孤立 ROB 异常见 FIG-ROB-FLUSH | 使旧路径失效；不保证所有来源具有相同延迟 | DUT 提供选择后的目标和标志；FTQ 不把通知视作提交 | P-REDIRECT、E-SRC-REDIRECT |
| 发射队列 | 整数、浮点和向量微操作 | 本通道有效且所属队列就绪 | 逐通道核对微操作载荷和含环绕位的 ROB 标识 | 未就绪时不计接受；不假设等待拍数或通道选择固定 | DUT 提供逐通道有效位，队列提供分组就绪；跨模块竞争与稳定性边界见 OPEN-HIER | P-DISPATCH、E-ISSUE-OUT、E-REL-DISPATCH |
| 发射队列 | 后端冲刷 | 所选后端重定向有效时通知 | 独立于微操作握手观察；与数据通路的再寄存版本分开 | 取消受影响的年轻操作；不能把冲刷算作一次发射 | DUT 发出所选重定向；接收方按标识判断受影响操作 | P-REDIRECT、E-ISSUE-OUT |

### 关键资源与冲突

| 资源 | 类型 / 容量 | 写入 / 产生 | 读取 / 消费 | 冲突 / 优先级 | 观测点 |
| --- | --- | --- | --- | --- | --- |
| 译码缓冲 | 按译码宽度分槽 | 未立即消费的前端指令 | 译码前缀 | 旧缓冲优先；重定向清除有效位 | 前端交换 |
| ROB | 带环绕信息的重排序队列 | 派发请求与写回 | 按序退休 | 冲刷抑制新 FTQ 普通提交 | 退休与异常 |
| 重命名快照 | 环形快照集合 | 重命名输出真正传输且标记快照 | 重定向时选择可用快照 | 索引相同还需区分环绕及是否冲刷自身 | 后端重定向 |
| LQ/SQ 分配 | 独立指针与资源反馈 | 访存微操作 | 访存侧 | 恢复期间分别观察两个队列的反馈 | 访存控制 |

| 事务或资源关系 | 触发与比较条件 | 保证顺序或优先级 | 不应推断什么 | 行为与证据 |
| --- | --- | --- | --- | --- |
| 前端输入 / 译码缓冲 | 旧缓冲仍有有效前缀，同时前端有新指令 | 缓冲内容优先进入译码；前端输入留待缓冲可接收后处理，按前缀更新 | 容量提示不等于新指令已进入译码，也不证明所有槽均接受 | P-INPUT、E-RTL-INPUT |
| 派发 / 发射队列 | 一个或多个目标通道出现有效微操作 | 各目标按各自有效且就绪的握手观察实际接受；未就绪的目标该沿不记账 | 不把不同目标的端口索引当成全局年龄顺序、同拍接受保证或完成/退休 | P-DISPATCH、E-ISSUE-OUT |
| 普通 FTQ 提交 / ROB 冲刷 | 同一采样沿有提交候选和有效 ROB 冲刷 | ROB 冲刷有效时抑制该沿发起的普通 FTQ 提交通知 | 不合并独立调用/返回通知，也不抹去前一沿已经流水化的通知 | P-COMMIT、E-SRC-COMMIT |
| ROB 冲刷 / FTQ 重定向 | 延迟的 ROB 冲刷与独立重定向路径同时有效 | 在 FTQ 输出选择点，延迟 ROB 冲刷优先 | 优先级仅限图示的 FTQ 选择点；不把单一异常的拍数推广到其他接收端 | P-REDIRECT、E-SRC-REDIRECT |

### 时序与状态

以单个、未受其他事件干扰的 ROB 冲刷为例：T0 ROB 发出冲刷；T1 发射侧见后端选择；T2 数据通路见其寄存版本；T4 取异常目标，T5 FTQ 收到最终重定向。分支正确解析则是组合反馈，不走这条五拍路径。复位后先确认有效位，再解释载荷；无效周期的旧载荷不代表事件。

```rtl-events
{"events":[
  ["T0","ROB","发起异常冲刷"],
  ["T1","发射侧","看到选择后的冲刷"],
  ["T2","数据通路","看到再寄存一拍的冲刷"],
  ["T4","异常目标路径","采样 CSR 陷阱目标"],
  ["T5","前端 FTQ","收到带目标的重定向"]
]}
```

FIG-ROB-FLUSH｜一次 ROB 异常冲刷何时到达各观察点？｜条件：DefaultConfig，孤立异常，无复位或其他重定向干扰，T0 为 ROB 发起拍｜结论：各观察点分拍生效；未列拍点不代表低电平，这是 RTL 推导而非实测波形｜依据：P-REDIRECT, E-PIPE-REDIRECT, E-SRC-REDIRECT, E-ISSUE-OUT, E-RTL-REDIRECT

| 待专家补图 | 关联开放项 | 无法可靠绘制的原因 | 缺少的输入 | 专家补齐动作与验收条件 |
| --- | --- | --- | --- | --- |
| 多路重定向竞争时的跨模块冲刷实测时序 | OPEN-HIER | 单模块 RTL 可解释孤立冲刷的输出，却不能确定多个接收端在同一次竞争中各自接受或取消的拍点 | DefaultConfig 下带 ROB、发射队列及 FTQ 的联调记录，含时钟、复位、指令标识和各端有效条件 | 专家在同一采样沿基准上跟踪一条存活指令和一条被取消指令，标出触发、各端观察和最终去向，并附可重放的激励和记录 |

```rtl-sketch
参考草图（未核验，非实测）｜OPEN-HIER｜多路重定向竞争时的跨模块冲刷实测时序
已知：ROB 冲刷请求进入重定向选择 [E-PIPE-REDIRECT] ┄?→ 待核：同时出现的候选中哪条事务最终被取消？
已知：发射侧有独立冲刷输出 [E-ISSUE-OUT] ┄?→ 待核：各发射队列在哪个采样沿丢弃同一标识？
已知：FTQ 有重定向通知 [E-SRC-REDIRECT] ┄?→ 待核：FTQ 何时采纳通知并保留哪条存活指令？
```

#### 正常与对照场景

| 场景 | 触发与观测条件 | 接受或完成判定 | 图号 | 行为与证据 |
| --- | --- | --- | --- | --- |
| 正常 | 无冲刷，单条整数操作经译码及派发，目标队列提供就绪 | 入口接受和派发接受分别记账；后者是实际满足有效且就绪的采样沿 | FIG-DISPATCH-READY | P-DISPATCH、E-PIPE-DISPATCH、E-ISSUE-OUT |
| 对照 | 保持同一类操作，先阻塞所有可选目标队列，再恢复就绪 | 未就绪时不记接受；恢复后仍等实际握手，不推断固定拍数或未证实的载荷保持 | FIG-DISPATCH-WAIT | P-DISPATCH、E-REL-DISPATCH、E-ISSUE-OUT |

```rtl-events
{"events":[["入口采样沿","前端交换","记录一条已接受的有效指令"],["选源后","译码及派发","跟踪该微操作的有效与标识"],["首次共同有效沿","目标发射队列","有效且就绪，记一次接受"]]}
```

FIG-DISPATCH-READY｜正常时哪一步才算发射队列接受？｜条件：DefaultConfig，单条非融合整数操作，无冲刷，目标队列就绪｜结论：入口和发射队列接受是独立观察点；间隔不写固定拍数，本图为 RTL 推导｜依据：P-DISPATCH, E-SRC-INPUT, E-PIPE-DISPATCH, E-ISSUE-OUT

```rtl-events
{"events":[["入口采样沿","前端交换","单独记录入口接受"],["候选队列均受阻","派发","记录等待，不计接受"],["队列恢复就绪","整数发射队列","仅有就绪仍不计接受"],["通道有效且组就绪","目标发射队列","按微操作标识记一次接受"]]}
```

FIG-DISPATCH-WAIT｜队列恢复就绪就能记为接受吗？｜条件：单条非融合整数操作，无冲刷；可选队列先受阻再恢复，不固定选路｜结论：恢复就绪时仍须检查通道有效位；两者可以同沿成立，图中事件不代表固定拍数。本图为 RTL 推导｜依据：P-DISPATCH, E-REL-DISPATCH, E-ISSUE-OUT

### P-INPUT：前端接收与暂存

**激励条件**：前端送来一组有效指令，译码只能消化部分连续槽位。

**处理过程**：先处理尚未消费的旧前缀；把本轮余下指令留在缓冲，不把前端接口的提示当作译码已完成。

**输出与状态结果**：新旧组不会按槽任意穿插；前端第 0 槽无效时，即使有缓冲项，容量提示仍可为真。

**时延与顺序**：前端接收与后续译码是两个采样点，背压使二者的间隔可变。

**边界与恢复**：复位清除缓冲有效位；重定向清除待送的旧路径指令，不要求无效时数据归零。

**配置裁剪**：槽数取当前实例，单步影响后续融合而不是这个容量提示的表达式。

**证据**：E-SRC-INPUT、E-RTL-INPUT、E-AUX-INPUT、E-CHECK-INPUT-1、E-CHECK-INPUT-2。涉及子模块整体行为的判定界限见 OPEN-HIER。

### P-DISPATCH：重命名、融合与派发

**激励条件**：译码产生有效操作并遇到下游可用或背压的发射通道。

**处理过程**：重命名和派发分别处理槽有效、融合清除与 move；派发输出按队列类型分送，不以重命名输入脉冲代替派发成功。

**输出与状态结果**：每条微操作通道分别输出有效位和载荷。派发按队列读取组内首个入队口的就绪反馈，用它判断本组是否受阻。

**时延与顺序**：本通道有效且所属队列就绪时，按该通道记一次接受。不能把一组的就绪脉冲计作一条微操作，也不能为入口到发射承诺固定延迟。

**边界与恢复**：冲刷时取消受影响的旧路径。队列阻塞可直接抑制派发输出的有效位；只观察输出有效且队列未就绪，可能漏掉在派发端等待的操作。

**配置裁剪**：单步或融合使能关闭时禁止融合；不是删除当前端口的构建时配置。

**证据**：E-SRC-DISPATCH、E-RTL-DISPATCH、E-PORT-DISPATCH、E-PORT-ISSUE-LANES、E-AUX-DISPATCH、E-REL-FUSIONDECODER、E-CHECK-DISPATCH-2、E-REL-DISPATCH、E-PIPE-DISPATCH、E-ISSUE-OUT。涉及子模块整体行为的判定界限见 OPEN-HIER。

### P-REDIRECT：重定向选择与分拍冲刷

**激励条件**：执行端最旧重定向、访存重放或 ROB 冲刷成为候选。

**处理过程**：后端相遇时优先选择寄存后的 ROB 冲刷；FTQ 使用自己的最终选择，异常目标来自 CSR，非异常路径区分重放自身与顺序下一条。

**输出与状态结果**：发射侧获得所选重定向，数据通路看到再寄存一拍的版本，FTQ 获得目标与标志。

**时延与顺序**：孤立 ROB 冲刷从 T0 到后端选择 T1、数据通路 T2，异常目标在 T4 取样，T5 通知 FTQ；不能套用到所有执行重定向。

**边界与恢复**：同拍冲突不能让较低优先级候选覆盖 ROB 结果；比较 ROB 指针时必须包括环绕信息。

**配置裁剪**：以下为 DefaultConfig 当前流水，不推出其他构建具有相同消费者或延迟。

**证据**：E-SRC-REDIRECT、E-RTL-REDIRECT、E-AUX-REDIRECT、E-CHECK-REDIRECT-1、E-REL-REDIRECTGENERATOR、E-PIPE-REDIRECT、E-ISSUE-OUT。涉及子模块整体行为的判定界限见 OPEN-HIER。

### P-COMMIT：写回过滤与 FTQ 提交

**激励条件**：ROB 处于提交且至少一个提交槽有效；另设一组同周期 ROB 冲刷对照。

**处理过程**：分开记录原始写回有效和被重定向筛过的写回有效；普通 FTQ 提交还要求当前没有 ROB 冲刷。

**输出与状态结果**：普通提交通知 valid 延后一拍，载荷为按槽次序选择的 FTQ 指针；调用/返回另有独立的逐槽通知。

**时延与顺序**：按触发沿与下一拍建立对应；不能因本拍冲刷而断言来自上一拍的通知也必须为零。

**边界与恢复**：冲刷抑制本组新通知；已在途的其他通知按各自来源比对。无效时不比较旧指针。

**配置裁剪**：观察当前构建的提交槽；未对所有 CSR/WFI 组合证明退休活性。

**证据**：E-SRC-COMMIT、E-RTL-COMMIT、E-AUX-COMMIT、E-CHECK-COMMIT-1。涉及子模块整体行为的判定界限见 OPEN-HIER。

### P-RESOLVE：分支解析直接反馈

**激励条件**：一个分支执行单元给出有效解析及 FTQ 指针、偏移、方向和目标。

**处理过程**：按 lane 将解析结果送至 FTQ，不经过普通提交选择。

**输出与状态结果**：对应 lane 的有效位与有效载荷直接反映输入；解析有效不等于一定误预测。

**时延与顺序**：这是组合转发，无附加寄存周期；在组合稳定后比较。

**边界与恢复**：valid 低时忽略载荷，不凭旧目标判断发生新解析。

**配置裁剪**：本实例有 0、1、2 三路解析输入，分别接到 FTQ 的同号输出。通道数不外推至其他配置。

**证据**：E-SRC-RESOLVE、E-RTL-RESOLVE、E-AUX-RESOLVE。涉及子模块整体行为的判定界限见 OPEN-HIER。

### P-LSQ：访存队列分配与恢复

**激励条件**：派发提出访存队列分配；访存侧返回出队数量、恢复指针或停顿。

**处理过程**：LSQ 入队控制分别连接 LQ/SQ 反馈和派发，接收所选后端重定向。

**输出与状态结果**：输出为队列分配请求和关联的微操作信息，不是加载数据或存储退休确认。

**时延与顺序**：从请求到执行结束没有此处可单独保证的固定周期；区分分配、释放、退休。

**边界与恢复**：分别检查 LQ 与 SQ 恢复停顿，不用一次取消同时推断两个队列的空满。

**配置裁剪**：观察本实例实际展开的分配槽和位宽，未测试其他队列深度。

**证据**：E-SRC-LSQ、E-RTL-LSQ、E-AUX-LSQ、E-CHECK-LSQ-1、E-REL-LSQENQCTRL、E-CHECK-LSQ-3。涉及子模块整体行为的判定界限见 OPEN-HIER。

## 参数说明

### 当前实例配置

| 参数 ID | 参数 / 派生常量 | 配置值 | 约束或裁剪 | 证据 |
| --- | --- | --- | --- | --- |
| PARAM-CORE | 香山顶层配置 | DefaultConfig / 单核 | 构建时；不由软件改写 | E-CONFIG |
| PARAM-FUSION | 融合许可 | 受单步和融合使能控制 | 运行时门控，不表示端口消失 | E-FUSION |
| PARAM-FRONT-LANES | 展开的前端指令输入槽 | 8 槽（0–7） | 来自当前 RTL 声明，不代表每拍都接受八条 | E-PORT-FRONT-LANES |
| PARAM-ISSUE-LANES | 展开的发射微操作通道 | 整数 22、浮点 8、向量 8 | 共 38 条有效位，对应 11、4、4 组就绪反馈；不代表同拍吞吐量 | E-PORT-ISSUE-LANES、E-REL-DISPATCH |

### 配置对接口的影响

| 参数 ID | 默认值或来源 | 受影响的逻辑接口 | 可观察差异 | 适用范围 | 证据 |
| --- | --- | --- | --- | --- | --- |
| PARAM-CORE | 香山顶层 DefaultConfig | 前端交换、发射队列 | 当前交付为一个核实例的端口及逻辑，不是多核汇总 | 只核对该构建 | E-CONFIG |
| PARAM-FUSION | CSR 运行时输入，不是构建默认值 | CSR 输入、发射队列 | 控制能否融合；不增删已生成的端口 | 只核对融合许可；不以此确定吞吐 | E-FUSION |
| PARAM-FRONT-LANES | 当前展开的前端信号索引 | 前端交换 | 槽 0 至 7 各有有效位；按前缀判断，不按端口数计接受 | 其他配置未展开 | E-PORT-FRONT-LANES |
| PARAM-ISSUE-LANES | 当前展开的整数、浮点和向量通道索引 | 发射队列 | 各类分别从 0 起每两路为一组，按偶数索引定位就绪反馈 | 其他配置未展开 | E-PORT-ISSUE-LANES、E-REL-DISPATCH |

## 信号说明

### 分组信号与端口索引

共 2870 个端口；Generated 表示本实例存在，不表示运行时一定有效。

**发射队列接线示例**：整数通道 0 和 1 分别使用 `io_toIssueBlock_intUops_0_valid` 与 `io_toIssueBlock_intUops_1_valid`，共同参考 `io_toIssueBlock_intUops_0_ready`。本实例没有单独的通道 1 就绪输入。监视器应先按队列分组，再按通道采样（E-PORT-DISPATCH、E-RTL-DISPATCH、E-REL-DISPATCH）。

| IO-ID | 正文逻辑接口 | 源字段 / 端口分组 | 定义位置 | 方向 / 位宽 | 配置状态 | 精确 RTL I/O | 协议 / 对端 | 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| IO-000 | 时钟 | clock | `outputs/evidence/CtrlBlock.sv:47` | I/1 | Generated | `clock` | 同步逻辑以上升沿为基准 | E-RTL-PORTS |
| IO-001 | 复位 | reset | `outputs/evidence/CtrlBlock.sv:48` | I/1 | Generated | `reset` | 高有效；先建立复位历史，再采样有效载荷 | E-RTL-PORTS |
| IO-002 | 核标识 | fromTop | `outputs/evidence/CtrlBlock.sv:49` | I/8 | Generated | `io_fromTop_hartId` | 为该核提供 hart 标识 | E-RTL-PORTS |
| IO-003 | 顶层反馈 | toTop | `outputs/evidence/CtrlBlock.sv:50` | O/1 | Generated | `io_toTop_cpuWfi` | 顶层 cpuWfi 是延迟后的状态，不是前端 WFI 握手 | E-RTL-PORTS |
| IO-004 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:51` | I/1 | Generated | `io_frontend_cfVec_0_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-005 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:52` | I/32 | Generated | `io_frontend_cfVec_0_bits_instr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-006 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:53` | I/10 | Generated | `io_frontend_cfVec_0_bits_foldpc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-007 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:54` | I/1 | Generated | `io_frontend_cfVec_0_bits_exceptionVec_20` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-008 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:55` | I/1 | Generated | `io_frontend_cfVec_0_bits_exceptionVec_19` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-009 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:56` | I/1 | Generated | `io_frontend_cfVec_0_bits_exceptionVec_12` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-010 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:57` | I/1 | Generated | `io_frontend_cfVec_0_bits_exceptionVec_2` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-011 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:58` | I/1 | Generated | `io_frontend_cfVec_0_bits_exceptionVec_1` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-012 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:59` | I/1 | Generated | `io_frontend_cfVec_0_bits_satpFlushFirstFetchFault` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-013 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:60` | I/1 | Generated | `io_frontend_cfVec_0_bits_backendException` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-014 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:61` | I/4 | Generated | `io_frontend_cfVec_0_bits_trigger` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-015 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:62` | I/1 | Generated | `io_frontend_cfVec_0_bits_isRvc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-016 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:63` | I/1 | Generated | `io_frontend_cfVec_0_bits_predTaken` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-017 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:64` | I/1 | Generated | `io_frontend_cfVec_0_bits_crossPageIPFFix` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-018 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:65` | I/1 | Generated | `io_frontend_cfVec_0_bits_ftqPtr_flag` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-019 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:66` | I/6 | Generated | `io_frontend_cfVec_0_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-020 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:67` | I/5 | Generated | `io_frontend_cfVec_0_bits_ftqOffset` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-021 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:68` | I/1 | Generated | `io_frontend_cfVec_0_bits_isLastInFtqEntry` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-022 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:69` | I/1 | Generated | `io_frontend_cfVec_0_bits_vtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-023 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:70` | I/1 | Generated | `io_frontend_cfVec_0_bits_vtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-024 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:71` | I/1 | Generated | `io_frontend_cfVec_0_bits_vtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-025 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:72` | I/3 | Generated | `io_frontend_cfVec_0_bits_vtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-026 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:73` | I/3 | Generated | `io_frontend_cfVec_0_bits_vtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-027 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:74` | I/1 | Generated | `io_frontend_cfVec_0_bits_specvtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-028 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:75` | I/1 | Generated | `io_frontend_cfVec_0_bits_specvtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-029 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:76` | I/1 | Generated | `io_frontend_cfVec_0_bits_specvtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-030 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:77` | I/3 | Generated | `io_frontend_cfVec_0_bits_specvtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-031 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:78` | I/3 | Generated | `io_frontend_cfVec_0_bits_specvtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-032 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:79` | I/1 | Generated | `io_frontend_cfVec_1_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-033 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:80` | I/32 | Generated | `io_frontend_cfVec_1_bits_instr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-034 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:81` | I/10 | Generated | `io_frontend_cfVec_1_bits_foldpc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-035 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:82` | I/1 | Generated | `io_frontend_cfVec_1_bits_exceptionVec_20` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-036 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:83` | I/1 | Generated | `io_frontend_cfVec_1_bits_exceptionVec_19` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-037 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:84` | I/1 | Generated | `io_frontend_cfVec_1_bits_exceptionVec_12` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-038 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:85` | I/1 | Generated | `io_frontend_cfVec_1_bits_exceptionVec_2` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-039 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:86` | I/1 | Generated | `io_frontend_cfVec_1_bits_exceptionVec_1` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-040 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:87` | I/1 | Generated | `io_frontend_cfVec_1_bits_satpFlushFirstFetchFault` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-041 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:88` | I/1 | Generated | `io_frontend_cfVec_1_bits_backendException` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-042 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:89` | I/4 | Generated | `io_frontend_cfVec_1_bits_trigger` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-043 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:90` | I/1 | Generated | `io_frontend_cfVec_1_bits_isRvc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-044 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:91` | I/1 | Generated | `io_frontend_cfVec_1_bits_predTaken` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-045 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:92` | I/1 | Generated | `io_frontend_cfVec_1_bits_crossPageIPFFix` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-046 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:93` | I/1 | Generated | `io_frontend_cfVec_1_bits_ftqPtr_flag` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-047 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:94` | I/6 | Generated | `io_frontend_cfVec_1_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-048 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:95` | I/5 | Generated | `io_frontend_cfVec_1_bits_ftqOffset` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-049 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:96` | I/1 | Generated | `io_frontend_cfVec_1_bits_isLastInFtqEntry` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-050 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:97` | I/1 | Generated | `io_frontend_cfVec_1_bits_vtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-051 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:98` | I/1 | Generated | `io_frontend_cfVec_1_bits_vtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-052 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:99` | I/1 | Generated | `io_frontend_cfVec_1_bits_vtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-053 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:100` | I/3 | Generated | `io_frontend_cfVec_1_bits_vtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-054 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:101` | I/3 | Generated | `io_frontend_cfVec_1_bits_vtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-055 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:102` | I/1 | Generated | `io_frontend_cfVec_1_bits_specvtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-056 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:103` | I/1 | Generated | `io_frontend_cfVec_1_bits_specvtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-057 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:104` | I/1 | Generated | `io_frontend_cfVec_1_bits_specvtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-058 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:105` | I/3 | Generated | `io_frontend_cfVec_1_bits_specvtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-059 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:106` | I/3 | Generated | `io_frontend_cfVec_1_bits_specvtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-060 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:107` | I/1 | Generated | `io_frontend_cfVec_2_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-061 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:108` | I/32 | Generated | `io_frontend_cfVec_2_bits_instr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-062 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:109` | I/10 | Generated | `io_frontend_cfVec_2_bits_foldpc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-063 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:110` | I/1 | Generated | `io_frontend_cfVec_2_bits_exceptionVec_20` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-064 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:111` | I/1 | Generated | `io_frontend_cfVec_2_bits_exceptionVec_19` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-065 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:112` | I/1 | Generated | `io_frontend_cfVec_2_bits_exceptionVec_12` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-066 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:113` | I/1 | Generated | `io_frontend_cfVec_2_bits_exceptionVec_2` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-067 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:114` | I/1 | Generated | `io_frontend_cfVec_2_bits_exceptionVec_1` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-068 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:115` | I/1 | Generated | `io_frontend_cfVec_2_bits_satpFlushFirstFetchFault` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-069 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:116` | I/1 | Generated | `io_frontend_cfVec_2_bits_backendException` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-070 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:117` | I/4 | Generated | `io_frontend_cfVec_2_bits_trigger` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-071 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:118` | I/1 | Generated | `io_frontend_cfVec_2_bits_isRvc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-072 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:119` | I/1 | Generated | `io_frontend_cfVec_2_bits_predTaken` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-073 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:120` | I/1 | Generated | `io_frontend_cfVec_2_bits_crossPageIPFFix` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-074 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:121` | I/1 | Generated | `io_frontend_cfVec_2_bits_ftqPtr_flag` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-075 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:122` | I/6 | Generated | `io_frontend_cfVec_2_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-076 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:123` | I/5 | Generated | `io_frontend_cfVec_2_bits_ftqOffset` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-077 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:124` | I/1 | Generated | `io_frontend_cfVec_2_bits_isLastInFtqEntry` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-078 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:125` | I/1 | Generated | `io_frontend_cfVec_2_bits_vtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-079 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:126` | I/1 | Generated | `io_frontend_cfVec_2_bits_vtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-080 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:127` | I/1 | Generated | `io_frontend_cfVec_2_bits_vtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-081 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:128` | I/3 | Generated | `io_frontend_cfVec_2_bits_vtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-082 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:129` | I/3 | Generated | `io_frontend_cfVec_2_bits_vtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-083 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:130` | I/1 | Generated | `io_frontend_cfVec_2_bits_specvtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-084 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:131` | I/1 | Generated | `io_frontend_cfVec_2_bits_specvtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-085 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:132` | I/1 | Generated | `io_frontend_cfVec_2_bits_specvtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-086 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:133` | I/3 | Generated | `io_frontend_cfVec_2_bits_specvtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-087 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:134` | I/3 | Generated | `io_frontend_cfVec_2_bits_specvtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-088 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:135` | I/1 | Generated | `io_frontend_cfVec_3_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-089 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:136` | I/32 | Generated | `io_frontend_cfVec_3_bits_instr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-090 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:137` | I/10 | Generated | `io_frontend_cfVec_3_bits_foldpc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-091 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:138` | I/1 | Generated | `io_frontend_cfVec_3_bits_exceptionVec_20` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-092 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:139` | I/1 | Generated | `io_frontend_cfVec_3_bits_exceptionVec_19` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-093 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:140` | I/1 | Generated | `io_frontend_cfVec_3_bits_exceptionVec_12` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-094 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:141` | I/1 | Generated | `io_frontend_cfVec_3_bits_exceptionVec_2` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-095 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:142` | I/1 | Generated | `io_frontend_cfVec_3_bits_exceptionVec_1` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-096 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:143` | I/1 | Generated | `io_frontend_cfVec_3_bits_satpFlushFirstFetchFault` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-097 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:144` | I/1 | Generated | `io_frontend_cfVec_3_bits_backendException` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-098 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:145` | I/4 | Generated | `io_frontend_cfVec_3_bits_trigger` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-099 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:146` | I/1 | Generated | `io_frontend_cfVec_3_bits_isRvc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-100 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:147` | I/1 | Generated | `io_frontend_cfVec_3_bits_predTaken` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-101 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:148` | I/1 | Generated | `io_frontend_cfVec_3_bits_crossPageIPFFix` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-102 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:149` | I/1 | Generated | `io_frontend_cfVec_3_bits_ftqPtr_flag` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-103 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:150` | I/6 | Generated | `io_frontend_cfVec_3_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-104 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:151` | I/5 | Generated | `io_frontend_cfVec_3_bits_ftqOffset` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-105 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:152` | I/1 | Generated | `io_frontend_cfVec_3_bits_isLastInFtqEntry` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-106 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:153` | I/1 | Generated | `io_frontend_cfVec_3_bits_vtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-107 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:154` | I/1 | Generated | `io_frontend_cfVec_3_bits_vtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-108 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:155` | I/1 | Generated | `io_frontend_cfVec_3_bits_vtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-109 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:156` | I/3 | Generated | `io_frontend_cfVec_3_bits_vtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-110 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:157` | I/3 | Generated | `io_frontend_cfVec_3_bits_vtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-111 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:158` | I/1 | Generated | `io_frontend_cfVec_3_bits_specvtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-112 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:159` | I/1 | Generated | `io_frontend_cfVec_3_bits_specvtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-113 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:160` | I/1 | Generated | `io_frontend_cfVec_3_bits_specvtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-114 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:161` | I/3 | Generated | `io_frontend_cfVec_3_bits_specvtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-115 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:162` | I/3 | Generated | `io_frontend_cfVec_3_bits_specvtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-116 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:163` | I/1 | Generated | `io_frontend_cfVec_4_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-117 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:164` | I/32 | Generated | `io_frontend_cfVec_4_bits_instr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-118 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:165` | I/10 | Generated | `io_frontend_cfVec_4_bits_foldpc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-119 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:166` | I/1 | Generated | `io_frontend_cfVec_4_bits_exceptionVec_20` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-120 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:167` | I/1 | Generated | `io_frontend_cfVec_4_bits_exceptionVec_19` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-121 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:168` | I/1 | Generated | `io_frontend_cfVec_4_bits_exceptionVec_12` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-122 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:169` | I/1 | Generated | `io_frontend_cfVec_4_bits_exceptionVec_2` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-123 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:170` | I/1 | Generated | `io_frontend_cfVec_4_bits_exceptionVec_1` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-124 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:171` | I/1 | Generated | `io_frontend_cfVec_4_bits_satpFlushFirstFetchFault` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-125 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:172` | I/1 | Generated | `io_frontend_cfVec_4_bits_backendException` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-126 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:173` | I/4 | Generated | `io_frontend_cfVec_4_bits_trigger` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-127 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:174` | I/1 | Generated | `io_frontend_cfVec_4_bits_isRvc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-128 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:175` | I/1 | Generated | `io_frontend_cfVec_4_bits_predTaken` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-129 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:176` | I/1 | Generated | `io_frontend_cfVec_4_bits_crossPageIPFFix` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-130 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:177` | I/1 | Generated | `io_frontend_cfVec_4_bits_ftqPtr_flag` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-131 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:178` | I/6 | Generated | `io_frontend_cfVec_4_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-132 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:179` | I/5 | Generated | `io_frontend_cfVec_4_bits_ftqOffset` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-133 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:180` | I/1 | Generated | `io_frontend_cfVec_4_bits_isLastInFtqEntry` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-134 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:181` | I/1 | Generated | `io_frontend_cfVec_4_bits_vtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-135 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:182` | I/1 | Generated | `io_frontend_cfVec_4_bits_vtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-136 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:183` | I/1 | Generated | `io_frontend_cfVec_4_bits_vtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-137 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:184` | I/3 | Generated | `io_frontend_cfVec_4_bits_vtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-138 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:185` | I/3 | Generated | `io_frontend_cfVec_4_bits_vtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-139 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:186` | I/1 | Generated | `io_frontend_cfVec_4_bits_specvtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-140 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:187` | I/1 | Generated | `io_frontend_cfVec_4_bits_specvtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-141 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:188` | I/1 | Generated | `io_frontend_cfVec_4_bits_specvtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-142 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:189` | I/3 | Generated | `io_frontend_cfVec_4_bits_specvtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-143 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:190` | I/3 | Generated | `io_frontend_cfVec_4_bits_specvtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-144 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:191` | I/1 | Generated | `io_frontend_cfVec_5_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-145 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:192` | I/32 | Generated | `io_frontend_cfVec_5_bits_instr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-146 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:193` | I/10 | Generated | `io_frontend_cfVec_5_bits_foldpc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-147 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:194` | I/1 | Generated | `io_frontend_cfVec_5_bits_exceptionVec_20` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-148 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:195` | I/1 | Generated | `io_frontend_cfVec_5_bits_exceptionVec_19` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-149 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:196` | I/1 | Generated | `io_frontend_cfVec_5_bits_exceptionVec_12` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-150 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:197` | I/1 | Generated | `io_frontend_cfVec_5_bits_exceptionVec_2` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-151 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:198` | I/1 | Generated | `io_frontend_cfVec_5_bits_exceptionVec_1` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-152 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:199` | I/1 | Generated | `io_frontend_cfVec_5_bits_satpFlushFirstFetchFault` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-153 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:200` | I/1 | Generated | `io_frontend_cfVec_5_bits_backendException` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-154 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:201` | I/4 | Generated | `io_frontend_cfVec_5_bits_trigger` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-155 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:202` | I/1 | Generated | `io_frontend_cfVec_5_bits_isRvc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-156 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:203` | I/1 | Generated | `io_frontend_cfVec_5_bits_predTaken` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-157 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:204` | I/1 | Generated | `io_frontend_cfVec_5_bits_crossPageIPFFix` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-158 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:205` | I/1 | Generated | `io_frontend_cfVec_5_bits_ftqPtr_flag` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-159 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:206` | I/6 | Generated | `io_frontend_cfVec_5_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-160 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:207` | I/5 | Generated | `io_frontend_cfVec_5_bits_ftqOffset` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-161 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:208` | I/1 | Generated | `io_frontend_cfVec_5_bits_isLastInFtqEntry` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-162 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:209` | I/1 | Generated | `io_frontend_cfVec_5_bits_vtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-163 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:210` | I/1 | Generated | `io_frontend_cfVec_5_bits_vtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-164 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:211` | I/1 | Generated | `io_frontend_cfVec_5_bits_vtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-165 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:212` | I/3 | Generated | `io_frontend_cfVec_5_bits_vtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-166 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:213` | I/3 | Generated | `io_frontend_cfVec_5_bits_vtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-167 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:214` | I/1 | Generated | `io_frontend_cfVec_5_bits_specvtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-168 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:215` | I/1 | Generated | `io_frontend_cfVec_5_bits_specvtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-169 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:216` | I/1 | Generated | `io_frontend_cfVec_5_bits_specvtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-170 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:217` | I/3 | Generated | `io_frontend_cfVec_5_bits_specvtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-171 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:218` | I/3 | Generated | `io_frontend_cfVec_5_bits_specvtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-172 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:219` | I/1 | Generated | `io_frontend_cfVec_6_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-173 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:220` | I/32 | Generated | `io_frontend_cfVec_6_bits_instr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-174 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:221` | I/10 | Generated | `io_frontend_cfVec_6_bits_foldpc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-175 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:222` | I/1 | Generated | `io_frontend_cfVec_6_bits_exceptionVec_20` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-176 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:223` | I/1 | Generated | `io_frontend_cfVec_6_bits_exceptionVec_19` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-177 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:224` | I/1 | Generated | `io_frontend_cfVec_6_bits_exceptionVec_12` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-178 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:225` | I/1 | Generated | `io_frontend_cfVec_6_bits_exceptionVec_2` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-179 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:226` | I/1 | Generated | `io_frontend_cfVec_6_bits_exceptionVec_1` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-180 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:227` | I/1 | Generated | `io_frontend_cfVec_6_bits_satpFlushFirstFetchFault` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-181 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:228` | I/1 | Generated | `io_frontend_cfVec_6_bits_backendException` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-182 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:229` | I/4 | Generated | `io_frontend_cfVec_6_bits_trigger` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-183 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:230` | I/1 | Generated | `io_frontend_cfVec_6_bits_isRvc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-184 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:231` | I/1 | Generated | `io_frontend_cfVec_6_bits_predTaken` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-185 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:232` | I/1 | Generated | `io_frontend_cfVec_6_bits_crossPageIPFFix` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-186 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:233` | I/1 | Generated | `io_frontend_cfVec_6_bits_ftqPtr_flag` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-187 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:234` | I/6 | Generated | `io_frontend_cfVec_6_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-188 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:235` | I/5 | Generated | `io_frontend_cfVec_6_bits_ftqOffset` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-189 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:236` | I/1 | Generated | `io_frontend_cfVec_6_bits_isLastInFtqEntry` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-190 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:237` | I/1 | Generated | `io_frontend_cfVec_6_bits_vtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-191 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:238` | I/1 | Generated | `io_frontend_cfVec_6_bits_vtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-192 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:239` | I/1 | Generated | `io_frontend_cfVec_6_bits_vtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-193 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:240` | I/3 | Generated | `io_frontend_cfVec_6_bits_vtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-194 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:241` | I/3 | Generated | `io_frontend_cfVec_6_bits_vtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-195 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:242` | I/1 | Generated | `io_frontend_cfVec_6_bits_specvtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-196 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:243` | I/1 | Generated | `io_frontend_cfVec_6_bits_specvtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-197 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:244` | I/1 | Generated | `io_frontend_cfVec_6_bits_specvtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-198 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:245` | I/3 | Generated | `io_frontend_cfVec_6_bits_specvtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-199 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:246` | I/3 | Generated | `io_frontend_cfVec_6_bits_specvtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-200 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:247` | I/1 | Generated | `io_frontend_cfVec_7_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-201 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:248` | I/32 | Generated | `io_frontend_cfVec_7_bits_instr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-202 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:249` | I/10 | Generated | `io_frontend_cfVec_7_bits_foldpc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-203 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:250` | I/1 | Generated | `io_frontend_cfVec_7_bits_exceptionVec_20` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-204 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:251` | I/1 | Generated | `io_frontend_cfVec_7_bits_exceptionVec_19` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-205 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:252` | I/1 | Generated | `io_frontend_cfVec_7_bits_exceptionVec_12` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-206 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:253` | I/1 | Generated | `io_frontend_cfVec_7_bits_exceptionVec_2` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-207 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:254` | I/1 | Generated | `io_frontend_cfVec_7_bits_exceptionVec_1` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-208 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:255` | I/1 | Generated | `io_frontend_cfVec_7_bits_satpFlushFirstFetchFault` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-209 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:256` | I/1 | Generated | `io_frontend_cfVec_7_bits_backendException` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-210 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:257` | I/4 | Generated | `io_frontend_cfVec_7_bits_trigger` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-211 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:258` | I/1 | Generated | `io_frontend_cfVec_7_bits_isRvc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-212 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:259` | I/1 | Generated | `io_frontend_cfVec_7_bits_predTaken` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-213 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:260` | I/1 | Generated | `io_frontend_cfVec_7_bits_crossPageIPFFix` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-214 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:261` | I/1 | Generated | `io_frontend_cfVec_7_bits_ftqPtr_flag` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-215 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:262` | I/6 | Generated | `io_frontend_cfVec_7_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-216 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:263` | I/5 | Generated | `io_frontend_cfVec_7_bits_ftqOffset` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-217 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:264` | I/1 | Generated | `io_frontend_cfVec_7_bits_isLastInFtqEntry` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-218 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:265` | I/1 | Generated | `io_frontend_cfVec_7_bits_vtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-219 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:266` | I/1 | Generated | `io_frontend_cfVec_7_bits_vtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-220 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:267` | I/1 | Generated | `io_frontend_cfVec_7_bits_vtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-221 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:268` | I/3 | Generated | `io_frontend_cfVec_7_bits_vtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-222 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:269` | I/3 | Generated | `io_frontend_cfVec_7_bits_vtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-223 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:270` | I/1 | Generated | `io_frontend_cfVec_7_bits_specvtype_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-224 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:271` | I/1 | Generated | `io_frontend_cfVec_7_bits_specvtype_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-225 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:272` | I/1 | Generated | `io_frontend_cfVec_7_bits_specvtype_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-226 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:273` | I/3 | Generated | `io_frontend_cfVec_7_bits_specvtype_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-227 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:274` | I/3 | Generated | `io_frontend_cfVec_7_bits_specvtype_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-228 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:275` | I/7 | Generated | `io_frontend_stallReason_reason_0` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-229 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:276` | I/7 | Generated | `io_frontend_stallReason_reason_1` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-230 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:277` | I/7 | Generated | `io_frontend_stallReason_reason_2` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-231 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:278` | I/7 | Generated | `io_frontend_stallReason_reason_3` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-232 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:279` | I/7 | Generated | `io_frontend_stallReason_reason_4` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-233 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:280` | I/7 | Generated | `io_frontend_stallReason_reason_5` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-234 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:281` | I/7 | Generated | `io_frontend_stallReason_reason_6` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-235 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:282` | I/7 | Generated | `io_frontend_stallReason_reason_7` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-236 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:283` | I/1 | Generated | `io_frontend_fromFtq_wen` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-237 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:284` | I/6 | Generated | `io_frontend_fromFtq_ftqIdx` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-238 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:285` | I/50 | Generated | `io_frontend_fromFtq_startPc_addr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-239 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:286` | I/1 | Generated | `io_frontend_fromIfu_gpAddrMem_wen` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-240 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:287` | I/6 | Generated | `io_frontend_fromIfu_gpAddrMem_waddr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-241 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:288` | I/56 | Generated | `io_frontend_fromIfu_gpAddrMem_wdata_gpaddr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-242 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:289` | I/1 | Generated | `io_frontend_fromIfu_gpAddrMem_wdata_isForVSnonLeafPTE` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-243 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:290` | O/1 | Generated | `io_frontend_toFtq_redirect_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-244 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:291` | O/1 | Generated | `io_frontend_toFtq_redirect_bits_ftqIdx_flag` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-245 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:292` | O/6 | Generated | `io_frontend_toFtq_redirect_bits_ftqIdx_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-246 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:293` | O/50 | Generated | `io_frontend_toFtq_redirect_bits_pc` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-247 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:294` | O/1 | Generated | `io_frontend_toFtq_redirect_bits_taken` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-248 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:295` | O/5 | Generated | `io_frontend_toFtq_redirect_bits_ftqOffset` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-249 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:296` | O/1 | Generated | `io_frontend_toFtq_redirect_bits_isRVC` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-250 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:297` | O/2 | Generated | `io_frontend_toFtq_redirect_bits_attribute_branchType` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-251 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:298` | O/2 | Generated | `io_frontend_toFtq_redirect_bits_attribute_rasAction` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-252 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:299` | O/51 | Generated | `io_frontend_toFtq_redirect_bits_target` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-253 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:300` | O/1 | Generated | `io_frontend_toFtq_redirect_bits_level` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-254 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:301` | O/1 | Generated | `io_frontend_toFtq_redirect_bits_backendIGPF` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-255 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:302` | O/1 | Generated | `io_frontend_toFtq_redirect_bits_backendIPF` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-256 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:303` | O/1 | Generated | `io_frontend_toFtq_redirect_bits_backendIAF` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-257 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:304` | O/1 | Generated | `io_frontend_toFtq_redirect_bits_satpFlush` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-258 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:305` | O/1 | Generated | `io_frontend_toFtq_redirect_bits_debugIsCtrl` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-259 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:306` | O/1 | Generated | `io_frontend_toFtq_redirect_bits_debugIsMemVio` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-260 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:307` | O/1 | Generated | `io_frontend_toFtq_ftqIdxAhead_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-261 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:308` | O/1 | Generated | `io_frontend_toFtq_ftqIdxAhead_bits_flag` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-262 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:309` | O/6 | Generated | `io_frontend_toFtq_ftqIdxAhead_bits_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-263 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:310` | O/1 | Generated | `io_frontend_toFtq_resolve_0_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-264 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:311` | O/1 | Generated | `io_frontend_toFtq_resolve_0_bits_ftqIdx_flag` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-265 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:312` | O/6 | Generated | `io_frontend_toFtq_resolve_0_bits_ftqIdx_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-266 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:313` | O/5 | Generated | `io_frontend_toFtq_resolve_0_bits_ftqOffset` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-267 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:314` | O/49 | Generated | `io_frontend_toFtq_resolve_0_bits_pc_addr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-268 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:315` | O/49 | Generated | `io_frontend_toFtq_resolve_0_bits_target_addr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-269 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:316` | O/1 | Generated | `io_frontend_toFtq_resolve_0_bits_taken` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-270 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:317` | O/1 | Generated | `io_frontend_toFtq_resolve_0_bits_mispredict` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-271 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:318` | O/2 | Generated | `io_frontend_toFtq_resolve_0_bits_attribute_branchType` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-272 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:319` | O/2 | Generated | `io_frontend_toFtq_resolve_0_bits_attribute_rasAction` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-273 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:320` | O/1 | Generated | `io_frontend_toFtq_resolve_1_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-274 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:321` | O/1 | Generated | `io_frontend_toFtq_resolve_1_bits_ftqIdx_flag` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-275 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:322` | O/6 | Generated | `io_frontend_toFtq_resolve_1_bits_ftqIdx_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-276 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:323` | O/5 | Generated | `io_frontend_toFtq_resolve_1_bits_ftqOffset` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-277 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:324` | O/49 | Generated | `io_frontend_toFtq_resolve_1_bits_pc_addr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-278 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:325` | O/49 | Generated | `io_frontend_toFtq_resolve_1_bits_target_addr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-279 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:326` | O/1 | Generated | `io_frontend_toFtq_resolve_1_bits_taken` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-280 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:327` | O/1 | Generated | `io_frontend_toFtq_resolve_1_bits_mispredict` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-281 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:328` | O/2 | Generated | `io_frontend_toFtq_resolve_1_bits_attribute_branchType` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-282 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:329` | O/2 | Generated | `io_frontend_toFtq_resolve_1_bits_attribute_rasAction` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-283 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:330` | O/1 | Generated | `io_frontend_toFtq_resolve_2_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-284 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:331` | O/1 | Generated | `io_frontend_toFtq_resolve_2_bits_ftqIdx_flag` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-285 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:332` | O/6 | Generated | `io_frontend_toFtq_resolve_2_bits_ftqIdx_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-286 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:333` | O/5 | Generated | `io_frontend_toFtq_resolve_2_bits_ftqOffset` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-287 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:334` | O/49 | Generated | `io_frontend_toFtq_resolve_2_bits_pc_addr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-288 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:335` | O/49 | Generated | `io_frontend_toFtq_resolve_2_bits_target_addr` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-289 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:336` | O/1 | Generated | `io_frontend_toFtq_resolve_2_bits_taken` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-290 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:337` | O/1 | Generated | `io_frontend_toFtq_resolve_2_bits_mispredict` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-291 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:338` | O/2 | Generated | `io_frontend_toFtq_resolve_2_bits_attribute_branchType` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-292 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:339` | O/2 | Generated | `io_frontend_toFtq_resolve_2_bits_attribute_rasAction` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-293 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:340` | O/1 | Generated | `io_frontend_toFtq_commit_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-294 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:341` | O/1 | Generated | `io_frontend_toFtq_commit_bits_flag` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-295 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:342` | O/6 | Generated | `io_frontend_toFtq_commit_bits_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-296 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:343` | O/1 | Generated | `io_frontend_toFtq_callRetCommit_0_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-297 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:344` | O/2 | Generated | `io_frontend_toFtq_callRetCommit_0_bits_rasAction` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-298 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:345` | O/6 | Generated | `io_frontend_toFtq_callRetCommit_0_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-299 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:346` | O/1 | Generated | `io_frontend_toFtq_callRetCommit_1_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-300 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:347` | O/2 | Generated | `io_frontend_toFtq_callRetCommit_1_bits_rasAction` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-301 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:348` | O/6 | Generated | `io_frontend_toFtq_callRetCommit_1_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-302 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:349` | O/1 | Generated | `io_frontend_toFtq_callRetCommit_2_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-303 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:350` | O/2 | Generated | `io_frontend_toFtq_callRetCommit_2_bits_rasAction` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-304 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:351` | O/6 | Generated | `io_frontend_toFtq_callRetCommit_2_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-305 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:352` | O/1 | Generated | `io_frontend_toFtq_callRetCommit_3_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-306 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:353` | O/2 | Generated | `io_frontend_toFtq_callRetCommit_3_bits_rasAction` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-307 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:354` | O/6 | Generated | `io_frontend_toFtq_callRetCommit_3_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-308 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:355` | O/1 | Generated | `io_frontend_toFtq_callRetCommit_4_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-309 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:356` | O/2 | Generated | `io_frontend_toFtq_callRetCommit_4_bits_rasAction` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-310 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:357` | O/6 | Generated | `io_frontend_toFtq_callRetCommit_4_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-311 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:358` | O/1 | Generated | `io_frontend_toFtq_callRetCommit_5_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-312 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:359` | O/2 | Generated | `io_frontend_toFtq_callRetCommit_5_bits_rasAction` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-313 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:360` | O/6 | Generated | `io_frontend_toFtq_callRetCommit_5_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-314 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:361` | O/1 | Generated | `io_frontend_toFtq_callRetCommit_6_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-315 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:362` | O/2 | Generated | `io_frontend_toFtq_callRetCommit_6_bits_rasAction` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-316 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:363` | O/6 | Generated | `io_frontend_toFtq_callRetCommit_6_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-317 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:364` | O/1 | Generated | `io_frontend_toFtq_callRetCommit_7_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-318 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:365` | O/2 | Generated | `io_frontend_toFtq_callRetCommit_7_bits_rasAction` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-319 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:366` | O/6 | Generated | `io_frontend_toFtq_callRetCommit_7_bits_ftqPtr_value` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-320 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:367` | O/1 | Generated | `io_frontend_toIBuf_decodeCanAccept` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-321 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:368` | O/1 | Generated | `io_frontend_toIBuf_resumingVType` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-322 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:369` | O/1 | Generated | `io_frontend_toIBuf_walkToArchVType` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-323 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:370` | O/1 | Generated | `io_frontend_toIBuf_walkVType_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-324 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:371` | O/1 | Generated | `io_frontend_toIBuf_walkVType_bits_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-325 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:372` | O/1 | Generated | `io_frontend_toIBuf_walkVType_bits_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-326 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:373` | O/1 | Generated | `io_frontend_toIBuf_walkVType_bits_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-327 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:374` | O/3 | Generated | `io_frontend_toIBuf_walkVType_bits_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-328 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:375` | O/3 | Generated | `io_frontend_toIBuf_walkVType_bits_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-329 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:376` | O/1 | Generated | `io_frontend_toIBuf_vsetvlVType_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-330 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:377` | O/1 | Generated | `io_frontend_toIBuf_vsetvlVType_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-331 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:378` | O/1 | Generated | `io_frontend_toIBuf_vsetvlVType_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-332 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:379` | O/3 | Generated | `io_frontend_toIBuf_vsetvlVType_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-333 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:380` | O/3 | Generated | `io_frontend_toIBuf_vsetvlVType_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-334 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:381` | O/1 | Generated | `io_frontend_toIBuf_commitVType_vtype_valid` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-335 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:382` | O/1 | Generated | `io_frontend_toIBuf_commitVType_vtype_bits_illegal` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-336 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:383` | O/1 | Generated | `io_frontend_toIBuf_commitVType_vtype_bits_vma` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-337 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:384` | O/1 | Generated | `io_frontend_toIBuf_commitVType_vtype_bits_vta` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-338 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:385` | O/3 | Generated | `io_frontend_toIBuf_commitVType_vtype_bits_vsew` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-339 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:386` | O/3 | Generated | `io_frontend_toIBuf_commitVType_vtype_bits_vlmul` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-340 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:387` | O/1 | Generated | `io_frontend_toIBuf_commitVType_hasVsetvl` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-341 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:388` | O/1 | Generated | `io_frontend_backendEmpty` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-342 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:389` | O/1 | Generated | `io_frontend_wfi_wfiReq` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-343 | 前端交换 | frontend | `outputs/evidence/CtrlBlock.sv:390` | I/1 | Generated | `io_frontend_wfi_wfiSafe` | 区分指令组接收、解析通知、提交通知和重定向，不能互作完成信号 | E-RTL-PORTS |
| IO-344 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:391` | I/1 | Generated | `io_fromBJUResolve_0_valid` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-345 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:392` | I/1 | Generated | `io_fromBJUResolve_0_bits_ftqIdx_flag` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-346 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:393` | I/6 | Generated | `io_fromBJUResolve_0_bits_ftqIdx_value` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-347 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:394` | I/5 | Generated | `io_fromBJUResolve_0_bits_ftqOffset` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-348 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:395` | I/49 | Generated | `io_fromBJUResolve_0_bits_pc_addr` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-349 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:396` | I/49 | Generated | `io_fromBJUResolve_0_bits_target_addr` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-350 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:397` | I/1 | Generated | `io_fromBJUResolve_0_bits_taken` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-351 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:398` | I/1 | Generated | `io_fromBJUResolve_0_bits_mispredict` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-352 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:399` | I/2 | Generated | `io_fromBJUResolve_0_bits_attribute_branchType` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-353 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:400` | I/2 | Generated | `io_fromBJUResolve_0_bits_attribute_rasAction` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-354 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:401` | I/1 | Generated | `io_fromBJUResolve_1_valid` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-355 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:402` | I/1 | Generated | `io_fromBJUResolve_1_bits_ftqIdx_flag` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-356 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:403` | I/6 | Generated | `io_fromBJUResolve_1_bits_ftqIdx_value` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-357 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:404` | I/5 | Generated | `io_fromBJUResolve_1_bits_ftqOffset` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-358 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:405` | I/49 | Generated | `io_fromBJUResolve_1_bits_pc_addr` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-359 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:406` | I/49 | Generated | `io_fromBJUResolve_1_bits_target_addr` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-360 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:407` | I/1 | Generated | `io_fromBJUResolve_1_bits_taken` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-361 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:408` | I/1 | Generated | `io_fromBJUResolve_1_bits_mispredict` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-362 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:409` | I/2 | Generated | `io_fromBJUResolve_1_bits_attribute_branchType` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-363 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:410` | I/2 | Generated | `io_fromBJUResolve_1_bits_attribute_rasAction` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-364 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:411` | I/1 | Generated | `io_fromBJUResolve_2_valid` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-365 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:412` | I/1 | Generated | `io_fromBJUResolve_2_bits_ftqIdx_flag` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-366 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:413` | I/6 | Generated | `io_fromBJUResolve_2_bits_ftqIdx_value` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-367 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:414` | I/5 | Generated | `io_fromBJUResolve_2_bits_ftqOffset` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-368 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:415` | I/49 | Generated | `io_fromBJUResolve_2_bits_pc_addr` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-369 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:416` | I/49 | Generated | `io_fromBJUResolve_2_bits_target_addr` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-370 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:417` | I/1 | Generated | `io_fromBJUResolve_2_bits_taken` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-371 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:418` | I/1 | Generated | `io_fromBJUResolve_2_bits_mispredict` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-372 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:419` | I/2 | Generated | `io_fromBJUResolve_2_bits_attribute_branchType` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-373 | 分支解析输入 | fromBJUResolve | `outputs/evidence/CtrlBlock.sv:420` | I/2 | Generated | `io_fromBJUResolve_2_bits_attribute_rasAction` | 各 lane 为 Valid 通知；valid 为零时不要消费载荷 | E-RTL-PORTS |
| IO-374 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:421` | I/1 | Generated | `io_fromCSR_toDecode_illegalInst_sfenceVMA` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-375 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:422` | I/1 | Generated | `io_fromCSR_toDecode_illegalInst_sfencePart` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-376 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:423` | I/1 | Generated | `io_fromCSR_toDecode_illegalInst_hfenceGVMA` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-377 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:424` | I/1 | Generated | `io_fromCSR_toDecode_illegalInst_hfenceVVMA` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-378 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:425` | I/1 | Generated | `io_fromCSR_toDecode_illegalInst_hlsv` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-379 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:426` | I/1 | Generated | `io_fromCSR_toDecode_illegalInst_fsIsOff` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-380 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:427` | I/1 | Generated | `io_fromCSR_toDecode_illegalInst_vsIsOff` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-381 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:428` | I/1 | Generated | `io_fromCSR_toDecode_illegalInst_wfi` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-382 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:429` | I/1 | Generated | `io_fromCSR_toDecode_illegalInst_wrs_nto` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-383 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:430` | I/1 | Generated | `io_fromCSR_toDecode_illegalInst_frm` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-384 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:431` | I/1 | Generated | `io_fromCSR_toDecode_illegalInst_cboZ` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-385 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:432` | I/1 | Generated | `io_fromCSR_toDecode_illegalInst_cboCF` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-386 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:433` | I/1 | Generated | `io_fromCSR_toDecode_illegalInst_cboI` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-387 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:434` | I/1 | Generated | `io_fromCSR_toDecode_virtualInst_sfenceVMA` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-388 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:435` | I/1 | Generated | `io_fromCSR_toDecode_virtualInst_sfencePart` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-389 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:436` | I/1 | Generated | `io_fromCSR_toDecode_virtualInst_hfence` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-390 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:437` | I/1 | Generated | `io_fromCSR_toDecode_virtualInst_hlsv` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-391 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:438` | I/1 | Generated | `io_fromCSR_toDecode_virtualInst_wfi` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-392 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:439` | I/1 | Generated | `io_fromCSR_toDecode_virtualInst_wrs_nto` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-393 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:440` | I/1 | Generated | `io_fromCSR_toDecode_virtualInst_cboZ` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-394 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:441` | I/1 | Generated | `io_fromCSR_toDecode_virtualInst_cboCF` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-395 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:442` | I/1 | Generated | `io_fromCSR_toDecode_virtualInst_cboI` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-396 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:443` | I/1 | Generated | `io_fromCSR_toDecode_special_cboI2F` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-397 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:444` | I/1 | Generated | `io_fromCSR_toDecode_custom_fusion_enable` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-398 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:445` | I/1 | Generated | `io_fromCSR_toDecode_custom_wfi_enable` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-399 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:446` | I/1 | Generated | `io_fromCSR_toDecode_singlestep` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-400 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:447` | I/64 | Generated | `io_fromCSR_traceCSR_cause` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-401 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:448` | I/50 | Generated | `io_fromCSR_traceCSR_tval` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-402 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:449` | I/64 | Generated | `io_fromCSR_traceCSR_mstatus` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-403 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:450` | I/3 | Generated | `io_fromCSR_traceCSR_lastPriv` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-404 | CSR 输入 | fromCSR | `outputs/evidence/CtrlBlock.sv:451` | I/3 | Generated | `io_fromCSR_traceCSR_currentPriv` | 单步、融合使能和异常信息不构成 MMIO 总线 | E-RTL-PORTS |
| IO-405 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:452` | O/1 | Generated | `io_toIssueBlock_flush_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-406 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:453` | O/1 | Generated | `io_toIssueBlock_flush_bits_ftqIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-407 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:454` | O/6 | Generated | `io_toIssueBlock_flush_bits_ftqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-408 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:455` | O/1 | Generated | `io_toIssueBlock_flush_bits_canTrain` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-409 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:456` | O/50 | Generated | `io_toIssueBlock_flush_bits_pc` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-410 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:457` | O/1 | Generated | `io_toIssueBlock_flush_bits_taken` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-411 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:458` | O/5 | Generated | `io_toIssueBlock_flush_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-412 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:459` | O/1 | Generated | `io_toIssueBlock_flush_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-413 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:460` | O/2 | Generated | `io_toIssueBlock_flush_bits_attribute_branchType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-414 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:461` | O/2 | Generated | `io_toIssueBlock_flush_bits_attribute_rasAction` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-415 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:462` | O/51 | Generated | `io_toIssueBlock_flush_bits_target` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-416 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:463` | O/1 | Generated | `io_toIssueBlock_flush_bits_level` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-417 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:464` | O/1 | Generated | `io_toIssueBlock_flush_bits_backendIGPF` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-418 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:465` | O/1 | Generated | `io_toIssueBlock_flush_bits_backendIPF` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-419 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:466` | O/1 | Generated | `io_toIssueBlock_flush_bits_backendIAF` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-420 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:467` | O/1 | Generated | `io_toIssueBlock_flush_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-421 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:468` | O/9 | Generated | `io_toIssueBlock_flush_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-422 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:469` | O/1 | Generated | `io_toIssueBlock_flush_bits_interrupt` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-423 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:470` | O/1 | Generated | `io_toIssueBlock_flush_bits_isMisPred` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-424 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:471` | O/64 | Generated | `io_toIssueBlock_flush_bits_fullTarget` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-425 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:472` | O/1 | Generated | `io_toIssueBlock_flush_bits_satpFlush` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-426 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:473` | O/1 | Generated | `io_toIssueBlock_flush_bits_stFtqIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-427 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:474` | O/6 | Generated | `io_toIssueBlock_flush_bits_stFtqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-428 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:475` | O/5 | Generated | `io_toIssueBlock_flush_bits_stFtqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-429 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:476` | O/1 | Generated | `io_toIssueBlock_flush_bits_stIsRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-430 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:477` | O/64 | Generated | `io_toIssueBlock_flush_bits_debug_runahead_checkpoint_id` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-431 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:478` | O/1 | Generated | `io_toIssueBlock_flush_bits_debugIsCtrl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-432 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:479` | O/1 | Generated | `io_toIssueBlock_flush_bits_debugIsMemVio` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-433 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:480` | I/1 | Generated | `io_toIssueBlock_intUops_0_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-434 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:481` | O/1 | Generated | `io_toIssueBlock_intUops_0_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-435 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:482` | O/1 | Generated | `io_toIssueBlock_intUops_0_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-436 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:483` | O/1 | Generated | `io_toIssueBlock_intUops_0_bits_predTaken` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-437 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:484` | O/1 | Generated | `io_toIssueBlock_intUops_0_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-438 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:485` | O/6 | Generated | `io_toIssueBlock_intUops_0_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-439 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:486` | O/5 | Generated | `io_toIssueBlock_intUops_0_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-440 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:487` | O/4 | Generated | `io_toIssueBlock_intUops_0_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-441 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:488` | O/4 | Generated | `io_toIssueBlock_intUops_0_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-442 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:489` | O/33 | Generated | `io_toIssueBlock_intUops_0_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-443 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:490` | O/12 | Generated | `io_toIssueBlock_intUops_0_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-444 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:491` | O/1 | Generated | `io_toIssueBlock_intUops_0_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-445 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:492` | O/4 | Generated | `io_toIssueBlock_intUops_0_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-446 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:493` | O/32 | Generated | `io_toIssueBlock_intUops_0_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-447 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:494` | O/8 | Generated | `io_toIssueBlock_intUops_0_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-448 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:495` | O/8 | Generated | `io_toIssueBlock_intUops_0_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-449 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:496` | O/8 | Generated | `io_toIssueBlock_intUops_0_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-450 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:497` | O/1 | Generated | `io_toIssueBlock_intUops_0_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-451 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:498` | O/9 | Generated | `io_toIssueBlock_intUops_0_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-452 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:499` | O/2 | Generated | `io_toIssueBlock_intUops_0_bits_rasAction` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-453 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:500` | O/1 | Generated | `io_toIssueBlock_intUops_0_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-454 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:501` | O/1 | Generated | `io_toIssueBlock_intUops_0_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-455 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:502` | O/2 | Generated | `io_toIssueBlock_intUops_0_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-456 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:503` | O/2 | Generated | `io_toIssueBlock_intUops_0_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-457 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:504` | O/2 | Generated | `io_toIssueBlock_intUops_0_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-458 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:505` | O/2 | Generated | `io_toIssueBlock_intUops_0_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-459 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:506` | O/2 | Generated | `io_toIssueBlock_intUops_0_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-460 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:507` | O/2 | Generated | `io_toIssueBlock_intUops_0_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-461 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:508` | O/1 | Generated | `io_toIssueBlock_intUops_0_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-462 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:509` | O/1 | Generated | `io_toIssueBlock_intUops_0_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-463 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:510` | O/6 | Generated | `io_toIssueBlock_intUops_0_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-464 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:511` | O/6 | Generated | `io_toIssueBlock_intUops_0_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-465 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:512` | O/1 | Generated | `io_toIssueBlock_intUops_1_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-466 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:513` | O/1 | Generated | `io_toIssueBlock_intUops_1_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-467 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:514` | O/1 | Generated | `io_toIssueBlock_intUops_1_bits_predTaken` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-468 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:515` | O/1 | Generated | `io_toIssueBlock_intUops_1_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-469 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:516` | O/6 | Generated | `io_toIssueBlock_intUops_1_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-470 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:517` | O/5 | Generated | `io_toIssueBlock_intUops_1_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-471 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:518` | O/4 | Generated | `io_toIssueBlock_intUops_1_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-472 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:519` | O/4 | Generated | `io_toIssueBlock_intUops_1_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-473 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:520` | O/33 | Generated | `io_toIssueBlock_intUops_1_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-474 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:521` | O/12 | Generated | `io_toIssueBlock_intUops_1_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-475 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:522` | O/1 | Generated | `io_toIssueBlock_intUops_1_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-476 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:523` | O/4 | Generated | `io_toIssueBlock_intUops_1_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-477 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:524` | O/32 | Generated | `io_toIssueBlock_intUops_1_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-478 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:525` | O/8 | Generated | `io_toIssueBlock_intUops_1_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-479 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:526` | O/8 | Generated | `io_toIssueBlock_intUops_1_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-480 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:527` | O/8 | Generated | `io_toIssueBlock_intUops_1_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-481 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:528` | O/1 | Generated | `io_toIssueBlock_intUops_1_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-482 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:529` | O/9 | Generated | `io_toIssueBlock_intUops_1_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-483 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:530` | O/2 | Generated | `io_toIssueBlock_intUops_1_bits_rasAction` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-484 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:531` | O/1 | Generated | `io_toIssueBlock_intUops_1_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-485 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:532` | O/1 | Generated | `io_toIssueBlock_intUops_1_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-486 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:533` | O/2 | Generated | `io_toIssueBlock_intUops_1_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-487 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:534` | O/2 | Generated | `io_toIssueBlock_intUops_1_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-488 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:535` | O/2 | Generated | `io_toIssueBlock_intUops_1_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-489 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:536` | O/2 | Generated | `io_toIssueBlock_intUops_1_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-490 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:537` | O/2 | Generated | `io_toIssueBlock_intUops_1_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-491 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:538` | O/2 | Generated | `io_toIssueBlock_intUops_1_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-492 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:539` | O/1 | Generated | `io_toIssueBlock_intUops_1_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-493 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:540` | O/1 | Generated | `io_toIssueBlock_intUops_1_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-494 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:541` | O/6 | Generated | `io_toIssueBlock_intUops_1_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-495 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:542` | O/6 | Generated | `io_toIssueBlock_intUops_1_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-496 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:543` | I/1 | Generated | `io_toIssueBlock_intUops_2_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-497 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:544` | O/1 | Generated | `io_toIssueBlock_intUops_2_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-498 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:545` | O/1 | Generated | `io_toIssueBlock_intUops_2_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-499 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:546` | O/1 | Generated | `io_toIssueBlock_intUops_2_bits_predTaken` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-500 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:547` | O/1 | Generated | `io_toIssueBlock_intUops_2_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-501 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:548` | O/6 | Generated | `io_toIssueBlock_intUops_2_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-502 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:549` | O/5 | Generated | `io_toIssueBlock_intUops_2_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-503 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:550` | O/4 | Generated | `io_toIssueBlock_intUops_2_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-504 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:551` | O/4 | Generated | `io_toIssueBlock_intUops_2_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-505 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:552` | O/33 | Generated | `io_toIssueBlock_intUops_2_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-506 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:553` | O/12 | Generated | `io_toIssueBlock_intUops_2_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-507 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:554` | O/1 | Generated | `io_toIssueBlock_intUops_2_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-508 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:555` | O/4 | Generated | `io_toIssueBlock_intUops_2_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-509 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:556` | O/32 | Generated | `io_toIssueBlock_intUops_2_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-510 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:557` | O/8 | Generated | `io_toIssueBlock_intUops_2_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-511 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:558` | O/8 | Generated | `io_toIssueBlock_intUops_2_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-512 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:559` | O/8 | Generated | `io_toIssueBlock_intUops_2_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-513 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:560` | O/1 | Generated | `io_toIssueBlock_intUops_2_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-514 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:561` | O/9 | Generated | `io_toIssueBlock_intUops_2_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-515 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:562` | O/2 | Generated | `io_toIssueBlock_intUops_2_bits_rasAction` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-516 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:563` | O/1 | Generated | `io_toIssueBlock_intUops_2_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-517 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:564` | O/1 | Generated | `io_toIssueBlock_intUops_2_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-518 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:565` | O/2 | Generated | `io_toIssueBlock_intUops_2_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-519 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:566` | O/2 | Generated | `io_toIssueBlock_intUops_2_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-520 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:567` | O/2 | Generated | `io_toIssueBlock_intUops_2_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-521 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:568` | O/2 | Generated | `io_toIssueBlock_intUops_2_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-522 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:569` | O/2 | Generated | `io_toIssueBlock_intUops_2_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-523 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:570` | O/2 | Generated | `io_toIssueBlock_intUops_2_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-524 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:571` | O/1 | Generated | `io_toIssueBlock_intUops_2_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-525 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:572` | O/1 | Generated | `io_toIssueBlock_intUops_2_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-526 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:573` | O/6 | Generated | `io_toIssueBlock_intUops_2_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-527 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:574` | O/6 | Generated | `io_toIssueBlock_intUops_2_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-528 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:575` | O/1 | Generated | `io_toIssueBlock_intUops_3_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-529 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:576` | O/1 | Generated | `io_toIssueBlock_intUops_3_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-530 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:577` | O/1 | Generated | `io_toIssueBlock_intUops_3_bits_predTaken` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-531 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:578` | O/1 | Generated | `io_toIssueBlock_intUops_3_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-532 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:579` | O/6 | Generated | `io_toIssueBlock_intUops_3_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-533 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:580` | O/5 | Generated | `io_toIssueBlock_intUops_3_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-534 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:581` | O/4 | Generated | `io_toIssueBlock_intUops_3_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-535 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:582` | O/4 | Generated | `io_toIssueBlock_intUops_3_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-536 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:583` | O/33 | Generated | `io_toIssueBlock_intUops_3_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-537 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:584` | O/12 | Generated | `io_toIssueBlock_intUops_3_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-538 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:585` | O/1 | Generated | `io_toIssueBlock_intUops_3_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-539 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:586` | O/4 | Generated | `io_toIssueBlock_intUops_3_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-540 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:587` | O/32 | Generated | `io_toIssueBlock_intUops_3_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-541 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:588` | O/8 | Generated | `io_toIssueBlock_intUops_3_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-542 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:589` | O/8 | Generated | `io_toIssueBlock_intUops_3_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-543 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:590` | O/8 | Generated | `io_toIssueBlock_intUops_3_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-544 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:591` | O/1 | Generated | `io_toIssueBlock_intUops_3_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-545 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:592` | O/9 | Generated | `io_toIssueBlock_intUops_3_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-546 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:593` | O/2 | Generated | `io_toIssueBlock_intUops_3_bits_rasAction` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-547 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:594` | O/1 | Generated | `io_toIssueBlock_intUops_3_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-548 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:595` | O/1 | Generated | `io_toIssueBlock_intUops_3_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-549 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:596` | O/2 | Generated | `io_toIssueBlock_intUops_3_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-550 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:597` | O/2 | Generated | `io_toIssueBlock_intUops_3_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-551 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:598` | O/2 | Generated | `io_toIssueBlock_intUops_3_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-552 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:599` | O/2 | Generated | `io_toIssueBlock_intUops_3_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-553 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:600` | O/2 | Generated | `io_toIssueBlock_intUops_3_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-554 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:601` | O/2 | Generated | `io_toIssueBlock_intUops_3_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-555 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:602` | O/1 | Generated | `io_toIssueBlock_intUops_3_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-556 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:603` | O/1 | Generated | `io_toIssueBlock_intUops_3_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-557 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:604` | O/6 | Generated | `io_toIssueBlock_intUops_3_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-558 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:605` | O/6 | Generated | `io_toIssueBlock_intUops_3_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-559 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:606` | I/1 | Generated | `io_toIssueBlock_intUops_4_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-560 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:607` | O/1 | Generated | `io_toIssueBlock_intUops_4_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-561 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:608` | O/1 | Generated | `io_toIssueBlock_intUops_4_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-562 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:609` | O/1 | Generated | `io_toIssueBlock_intUops_4_bits_predTaken` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-563 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:610` | O/1 | Generated | `io_toIssueBlock_intUops_4_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-564 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:611` | O/6 | Generated | `io_toIssueBlock_intUops_4_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-565 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:612` | O/5 | Generated | `io_toIssueBlock_intUops_4_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-566 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:613` | O/4 | Generated | `io_toIssueBlock_intUops_4_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-567 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:614` | O/4 | Generated | `io_toIssueBlock_intUops_4_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-568 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:615` | O/33 | Generated | `io_toIssueBlock_intUops_4_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-569 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:616` | O/12 | Generated | `io_toIssueBlock_intUops_4_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-570 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:617` | O/1 | Generated | `io_toIssueBlock_intUops_4_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-571 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:618` | O/1 | Generated | `io_toIssueBlock_intUops_4_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-572 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:619` | O/4 | Generated | `io_toIssueBlock_intUops_4_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-573 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:620` | O/32 | Generated | `io_toIssueBlock_intUops_4_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-574 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:621` | O/1 | Generated | `io_toIssueBlock_intUops_4_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-575 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:622` | O/8 | Generated | `io_toIssueBlock_intUops_4_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-576 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:623` | O/8 | Generated | `io_toIssueBlock_intUops_4_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-577 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:624` | O/8 | Generated | `io_toIssueBlock_intUops_4_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-578 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:625` | O/3 | Generated | `io_toIssueBlock_intUops_4_bits_frm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-579 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:626` | O/1 | Generated | `io_toIssueBlock_intUops_4_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-580 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:627` | O/9 | Generated | `io_toIssueBlock_intUops_4_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-581 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:628` | O/2 | Generated | `io_toIssueBlock_intUops_4_bits_rasAction` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-582 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:629` | O/1 | Generated | `io_toIssueBlock_intUops_4_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-583 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:630` | O/1 | Generated | `io_toIssueBlock_intUops_4_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-584 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:631` | O/2 | Generated | `io_toIssueBlock_intUops_4_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-585 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:632` | O/2 | Generated | `io_toIssueBlock_intUops_4_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-586 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:633` | O/2 | Generated | `io_toIssueBlock_intUops_4_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-587 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:634` | O/2 | Generated | `io_toIssueBlock_intUops_4_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-588 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:635` | O/2 | Generated | `io_toIssueBlock_intUops_4_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-589 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:636` | O/2 | Generated | `io_toIssueBlock_intUops_4_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-590 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:637` | O/1 | Generated | `io_toIssueBlock_intUops_4_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-591 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:638` | O/1 | Generated | `io_toIssueBlock_intUops_4_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-592 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:639` | O/6 | Generated | `io_toIssueBlock_intUops_4_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-593 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:640` | O/6 | Generated | `io_toIssueBlock_intUops_4_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-594 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:641` | O/1 | Generated | `io_toIssueBlock_intUops_5_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-595 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:642` | O/1 | Generated | `io_toIssueBlock_intUops_5_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-596 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:643` | O/1 | Generated | `io_toIssueBlock_intUops_5_bits_predTaken` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-597 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:644` | O/1 | Generated | `io_toIssueBlock_intUops_5_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-598 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:645` | O/6 | Generated | `io_toIssueBlock_intUops_5_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-599 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:646` | O/5 | Generated | `io_toIssueBlock_intUops_5_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-600 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:647` | O/4 | Generated | `io_toIssueBlock_intUops_5_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-601 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:648` | O/4 | Generated | `io_toIssueBlock_intUops_5_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-602 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:649` | O/33 | Generated | `io_toIssueBlock_intUops_5_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-603 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:650` | O/12 | Generated | `io_toIssueBlock_intUops_5_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-604 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:651` | O/1 | Generated | `io_toIssueBlock_intUops_5_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-605 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:652` | O/1 | Generated | `io_toIssueBlock_intUops_5_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-606 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:653` | O/4 | Generated | `io_toIssueBlock_intUops_5_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-607 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:654` | O/32 | Generated | `io_toIssueBlock_intUops_5_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-608 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:655` | O/1 | Generated | `io_toIssueBlock_intUops_5_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-609 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:656` | O/8 | Generated | `io_toIssueBlock_intUops_5_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-610 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:657` | O/8 | Generated | `io_toIssueBlock_intUops_5_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-611 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:658` | O/8 | Generated | `io_toIssueBlock_intUops_5_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-612 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:659` | O/3 | Generated | `io_toIssueBlock_intUops_5_bits_frm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-613 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:660` | O/1 | Generated | `io_toIssueBlock_intUops_5_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-614 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:661` | O/9 | Generated | `io_toIssueBlock_intUops_5_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-615 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:662` | O/2 | Generated | `io_toIssueBlock_intUops_5_bits_rasAction` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-616 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:663` | O/1 | Generated | `io_toIssueBlock_intUops_5_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-617 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:664` | O/1 | Generated | `io_toIssueBlock_intUops_5_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-618 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:665` | O/2 | Generated | `io_toIssueBlock_intUops_5_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-619 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:666` | O/2 | Generated | `io_toIssueBlock_intUops_5_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-620 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:667` | O/2 | Generated | `io_toIssueBlock_intUops_5_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-621 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:668` | O/2 | Generated | `io_toIssueBlock_intUops_5_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-622 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:669` | O/2 | Generated | `io_toIssueBlock_intUops_5_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-623 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:670` | O/2 | Generated | `io_toIssueBlock_intUops_5_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-624 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:671` | O/1 | Generated | `io_toIssueBlock_intUops_5_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-625 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:672` | O/1 | Generated | `io_toIssueBlock_intUops_5_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-626 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:673` | O/6 | Generated | `io_toIssueBlock_intUops_5_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-627 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:674` | O/6 | Generated | `io_toIssueBlock_intUops_5_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-628 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:675` | I/1 | Generated | `io_toIssueBlock_intUops_6_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-629 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:676` | O/1 | Generated | `io_toIssueBlock_intUops_6_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-630 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:677` | O/4 | Generated | `io_toIssueBlock_intUops_6_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-631 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:678` | O/4 | Generated | `io_toIssueBlock_intUops_6_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-632 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:679` | O/33 | Generated | `io_toIssueBlock_intUops_6_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-633 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:680` | O/12 | Generated | `io_toIssueBlock_intUops_6_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-634 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:681` | O/1 | Generated | `io_toIssueBlock_intUops_6_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-635 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:682` | O/1 | Generated | `io_toIssueBlock_intUops_6_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-636 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:683` | O/4 | Generated | `io_toIssueBlock_intUops_6_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-637 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:684` | O/32 | Generated | `io_toIssueBlock_intUops_6_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-638 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:685` | O/8 | Generated | `io_toIssueBlock_intUops_6_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-639 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:686` | O/8 | Generated | `io_toIssueBlock_intUops_6_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-640 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:687` | O/5 | Generated | `io_toIssueBlock_intUops_6_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-641 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:688` | O/8 | Generated | `io_toIssueBlock_intUops_6_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-642 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:689` | O/5 | Generated | `io_toIssueBlock_intUops_6_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-643 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:690` | O/1 | Generated | `io_toIssueBlock_intUops_6_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-644 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:691` | O/1 | Generated | `io_toIssueBlock_intUops_6_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-645 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:692` | O/1 | Generated | `io_toIssueBlock_intUops_6_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-646 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:693` | O/3 | Generated | `io_toIssueBlock_intUops_6_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-647 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:694` | O/3 | Generated | `io_toIssueBlock_intUops_6_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-648 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:695` | O/1 | Generated | `io_toIssueBlock_intUops_6_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-649 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:696` | O/9 | Generated | `io_toIssueBlock_intUops_6_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-650 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:697` | O/1 | Generated | `io_toIssueBlock_intUops_6_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-651 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:698` | O/1 | Generated | `io_toIssueBlock_intUops_6_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-652 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:699` | O/1 | Generated | `io_toIssueBlock_intUops_6_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-653 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:700` | O/2 | Generated | `io_toIssueBlock_intUops_6_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-654 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:701` | O/2 | Generated | `io_toIssueBlock_intUops_6_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-655 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:702` | O/2 | Generated | `io_toIssueBlock_intUops_6_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-656 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:703` | O/2 | Generated | `io_toIssueBlock_intUops_6_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-657 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:704` | O/2 | Generated | `io_toIssueBlock_intUops_6_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-658 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:705` | O/2 | Generated | `io_toIssueBlock_intUops_6_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-659 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:706` | O/1 | Generated | `io_toIssueBlock_intUops_6_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-660 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:707` | O/1 | Generated | `io_toIssueBlock_intUops_6_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-661 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:708` | O/6 | Generated | `io_toIssueBlock_intUops_6_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-662 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:709` | O/6 | Generated | `io_toIssueBlock_intUops_6_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-663 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:710` | O/1 | Generated | `io_toIssueBlock_intUops_7_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-664 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:711` | O/4 | Generated | `io_toIssueBlock_intUops_7_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-665 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:712` | O/4 | Generated | `io_toIssueBlock_intUops_7_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-666 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:713` | O/33 | Generated | `io_toIssueBlock_intUops_7_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-667 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:714` | O/12 | Generated | `io_toIssueBlock_intUops_7_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-668 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:715` | O/1 | Generated | `io_toIssueBlock_intUops_7_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-669 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:716` | O/1 | Generated | `io_toIssueBlock_intUops_7_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-670 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:717` | O/4 | Generated | `io_toIssueBlock_intUops_7_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-671 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:718` | O/32 | Generated | `io_toIssueBlock_intUops_7_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-672 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:719` | O/8 | Generated | `io_toIssueBlock_intUops_7_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-673 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:720` | O/8 | Generated | `io_toIssueBlock_intUops_7_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-674 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:721` | O/5 | Generated | `io_toIssueBlock_intUops_7_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-675 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:722` | O/8 | Generated | `io_toIssueBlock_intUops_7_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-676 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:723` | O/5 | Generated | `io_toIssueBlock_intUops_7_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-677 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:724` | O/1 | Generated | `io_toIssueBlock_intUops_7_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-678 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:725` | O/1 | Generated | `io_toIssueBlock_intUops_7_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-679 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:726` | O/1 | Generated | `io_toIssueBlock_intUops_7_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-680 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:727` | O/3 | Generated | `io_toIssueBlock_intUops_7_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-681 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:728` | O/3 | Generated | `io_toIssueBlock_intUops_7_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-682 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:729` | O/1 | Generated | `io_toIssueBlock_intUops_7_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-683 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:730` | O/9 | Generated | `io_toIssueBlock_intUops_7_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-684 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:731` | O/1 | Generated | `io_toIssueBlock_intUops_7_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-685 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:732` | O/1 | Generated | `io_toIssueBlock_intUops_7_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-686 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:733` | O/1 | Generated | `io_toIssueBlock_intUops_7_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-687 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:734` | O/2 | Generated | `io_toIssueBlock_intUops_7_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-688 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:735` | O/2 | Generated | `io_toIssueBlock_intUops_7_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-689 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:736` | O/2 | Generated | `io_toIssueBlock_intUops_7_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-690 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:737` | O/2 | Generated | `io_toIssueBlock_intUops_7_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-691 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:738` | O/2 | Generated | `io_toIssueBlock_intUops_7_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-692 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:739` | O/2 | Generated | `io_toIssueBlock_intUops_7_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-693 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:740` | O/1 | Generated | `io_toIssueBlock_intUops_7_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-694 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:741` | O/1 | Generated | `io_toIssueBlock_intUops_7_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-695 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:742` | O/6 | Generated | `io_toIssueBlock_intUops_7_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-696 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:743` | O/6 | Generated | `io_toIssueBlock_intUops_7_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-697 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:744` | I/1 | Generated | `io_toIssueBlock_intUops_8_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-698 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:745` | O/1 | Generated | `io_toIssueBlock_intUops_8_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-699 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:746` | O/4 | Generated | `io_toIssueBlock_intUops_8_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-700 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:747` | O/4 | Generated | `io_toIssueBlock_intUops_8_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-701 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:748` | O/33 | Generated | `io_toIssueBlock_intUops_8_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-702 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:749` | O/12 | Generated | `io_toIssueBlock_intUops_8_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-703 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:750` | O/1 | Generated | `io_toIssueBlock_intUops_8_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-704 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:751` | O/4 | Generated | `io_toIssueBlock_intUops_8_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-705 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:752` | O/32 | Generated | `io_toIssueBlock_intUops_8_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-706 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:753` | O/8 | Generated | `io_toIssueBlock_intUops_8_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-707 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:754` | O/8 | Generated | `io_toIssueBlock_intUops_8_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-708 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:755` | O/8 | Generated | `io_toIssueBlock_intUops_8_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-709 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:756` | O/1 | Generated | `io_toIssueBlock_intUops_8_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-710 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:757` | O/9 | Generated | `io_toIssueBlock_intUops_8_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-711 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:758` | O/1 | Generated | `io_toIssueBlock_intUops_8_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-712 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:759` | O/1 | Generated | `io_toIssueBlock_intUops_8_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-713 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:760` | O/2 | Generated | `io_toIssueBlock_intUops_8_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-714 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:761` | O/2 | Generated | `io_toIssueBlock_intUops_8_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-715 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:762` | O/2 | Generated | `io_toIssueBlock_intUops_8_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-716 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:763` | O/2 | Generated | `io_toIssueBlock_intUops_8_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-717 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:764` | O/2 | Generated | `io_toIssueBlock_intUops_8_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-718 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:765` | O/2 | Generated | `io_toIssueBlock_intUops_8_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-719 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:766` | O/1 | Generated | `io_toIssueBlock_intUops_8_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-720 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:767` | O/1 | Generated | `io_toIssueBlock_intUops_8_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-721 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:768` | O/6 | Generated | `io_toIssueBlock_intUops_8_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-722 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:769` | O/6 | Generated | `io_toIssueBlock_intUops_8_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-723 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:770` | O/1 | Generated | `io_toIssueBlock_intUops_9_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-724 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:771` | O/4 | Generated | `io_toIssueBlock_intUops_9_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-725 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:772` | O/4 | Generated | `io_toIssueBlock_intUops_9_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-726 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:773` | O/33 | Generated | `io_toIssueBlock_intUops_9_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-727 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:774` | O/12 | Generated | `io_toIssueBlock_intUops_9_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-728 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:775` | O/1 | Generated | `io_toIssueBlock_intUops_9_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-729 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:776` | O/4 | Generated | `io_toIssueBlock_intUops_9_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-730 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:777` | O/32 | Generated | `io_toIssueBlock_intUops_9_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-731 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:778` | O/8 | Generated | `io_toIssueBlock_intUops_9_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-732 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:779` | O/8 | Generated | `io_toIssueBlock_intUops_9_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-733 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:780` | O/8 | Generated | `io_toIssueBlock_intUops_9_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-734 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:781` | O/1 | Generated | `io_toIssueBlock_intUops_9_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-735 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:782` | O/9 | Generated | `io_toIssueBlock_intUops_9_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-736 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:783` | O/1 | Generated | `io_toIssueBlock_intUops_9_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-737 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:784` | O/1 | Generated | `io_toIssueBlock_intUops_9_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-738 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:785` | O/2 | Generated | `io_toIssueBlock_intUops_9_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-739 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:786` | O/2 | Generated | `io_toIssueBlock_intUops_9_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-740 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:787` | O/2 | Generated | `io_toIssueBlock_intUops_9_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-741 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:788` | O/2 | Generated | `io_toIssueBlock_intUops_9_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-742 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:789` | O/2 | Generated | `io_toIssueBlock_intUops_9_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-743 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:790` | O/2 | Generated | `io_toIssueBlock_intUops_9_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-744 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:791` | O/1 | Generated | `io_toIssueBlock_intUops_9_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-745 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:792` | O/1 | Generated | `io_toIssueBlock_intUops_9_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-746 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:793` | O/6 | Generated | `io_toIssueBlock_intUops_9_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-747 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:794` | O/6 | Generated | `io_toIssueBlock_intUops_9_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-748 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:795` | I/1 | Generated | `io_toIssueBlock_intUops_10_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-749 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:796` | O/1 | Generated | `io_toIssueBlock_intUops_10_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-750 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:797` | O/4 | Generated | `io_toIssueBlock_intUops_10_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-751 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:798` | O/4 | Generated | `io_toIssueBlock_intUops_10_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-752 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:799` | O/33 | Generated | `io_toIssueBlock_intUops_10_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-753 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:800` | O/12 | Generated | `io_toIssueBlock_intUops_10_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-754 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:801` | O/1 | Generated | `io_toIssueBlock_intUops_10_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-755 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:802` | O/4 | Generated | `io_toIssueBlock_intUops_10_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-756 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:803` | O/32 | Generated | `io_toIssueBlock_intUops_10_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-757 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:804` | O/8 | Generated | `io_toIssueBlock_intUops_10_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-758 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:805` | O/8 | Generated | `io_toIssueBlock_intUops_10_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-759 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:806` | O/8 | Generated | `io_toIssueBlock_intUops_10_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-760 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:807` | O/1 | Generated | `io_toIssueBlock_intUops_10_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-761 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:808` | O/9 | Generated | `io_toIssueBlock_intUops_10_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-762 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:809` | O/1 | Generated | `io_toIssueBlock_intUops_10_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-763 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:810` | O/1 | Generated | `io_toIssueBlock_intUops_10_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-764 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:811` | O/2 | Generated | `io_toIssueBlock_intUops_10_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-765 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:812` | O/2 | Generated | `io_toIssueBlock_intUops_10_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-766 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:813` | O/2 | Generated | `io_toIssueBlock_intUops_10_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-767 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:814` | O/2 | Generated | `io_toIssueBlock_intUops_10_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-768 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:815` | O/2 | Generated | `io_toIssueBlock_intUops_10_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-769 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:816` | O/2 | Generated | `io_toIssueBlock_intUops_10_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-770 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:817` | O/1 | Generated | `io_toIssueBlock_intUops_10_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-771 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:818` | O/1 | Generated | `io_toIssueBlock_intUops_10_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-772 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:819` | O/6 | Generated | `io_toIssueBlock_intUops_10_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-773 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:820` | O/6 | Generated | `io_toIssueBlock_intUops_10_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-774 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:821` | O/1 | Generated | `io_toIssueBlock_intUops_11_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-775 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:822` | O/4 | Generated | `io_toIssueBlock_intUops_11_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-776 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:823` | O/4 | Generated | `io_toIssueBlock_intUops_11_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-777 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:824` | O/33 | Generated | `io_toIssueBlock_intUops_11_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-778 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:825` | O/12 | Generated | `io_toIssueBlock_intUops_11_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-779 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:826` | O/1 | Generated | `io_toIssueBlock_intUops_11_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-780 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:827` | O/4 | Generated | `io_toIssueBlock_intUops_11_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-781 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:828` | O/32 | Generated | `io_toIssueBlock_intUops_11_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-782 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:829` | O/8 | Generated | `io_toIssueBlock_intUops_11_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-783 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:830` | O/8 | Generated | `io_toIssueBlock_intUops_11_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-784 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:831` | O/8 | Generated | `io_toIssueBlock_intUops_11_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-785 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:832` | O/1 | Generated | `io_toIssueBlock_intUops_11_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-786 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:833` | O/9 | Generated | `io_toIssueBlock_intUops_11_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-787 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:834` | O/1 | Generated | `io_toIssueBlock_intUops_11_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-788 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:835` | O/1 | Generated | `io_toIssueBlock_intUops_11_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-789 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:836` | O/2 | Generated | `io_toIssueBlock_intUops_11_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-790 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:837` | O/2 | Generated | `io_toIssueBlock_intUops_11_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-791 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:838` | O/2 | Generated | `io_toIssueBlock_intUops_11_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-792 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:839` | O/2 | Generated | `io_toIssueBlock_intUops_11_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-793 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:840` | O/2 | Generated | `io_toIssueBlock_intUops_11_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-794 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:841` | O/2 | Generated | `io_toIssueBlock_intUops_11_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-795 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:842` | O/1 | Generated | `io_toIssueBlock_intUops_11_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-796 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:843` | O/1 | Generated | `io_toIssueBlock_intUops_11_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-797 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:844` | O/6 | Generated | `io_toIssueBlock_intUops_11_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-798 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:845` | O/6 | Generated | `io_toIssueBlock_intUops_11_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-799 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:846` | I/1 | Generated | `io_toIssueBlock_intUops_12_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-800 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:847` | O/1 | Generated | `io_toIssueBlock_intUops_12_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-801 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:848` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-802 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:849` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-803 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:850` | O/6 | Generated | `io_toIssueBlock_intUops_12_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-804 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:851` | O/5 | Generated | `io_toIssueBlock_intUops_12_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-805 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:852` | O/4 | Generated | `io_toIssueBlock_intUops_12_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-806 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:853` | O/33 | Generated | `io_toIssueBlock_intUops_12_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-807 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:854` | O/12 | Generated | `io_toIssueBlock_intUops_12_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-808 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:855` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-809 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:856` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-810 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:857` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-811 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:858` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-812 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:859` | O/4 | Generated | `io_toIssueBlock_intUops_12_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-813 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:860` | O/32 | Generated | `io_toIssueBlock_intUops_12_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-814 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:861` | O/8 | Generated | `io_toIssueBlock_intUops_12_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-815 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:862` | O/5 | Generated | `io_toIssueBlock_intUops_12_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-816 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:863` | O/8 | Generated | `io_toIssueBlock_intUops_12_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-817 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:864` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-818 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:865` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-819 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:866` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-820 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:867` | O/3 | Generated | `io_toIssueBlock_intUops_12_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-821 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:868` | O/3 | Generated | `io_toIssueBlock_intUops_12_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-822 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:869` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-823 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:870` | O/9 | Generated | `io_toIssueBlock_intUops_12_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-824 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:871` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_storeSetHit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-825 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:872` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_waitSqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-826 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:873` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_waitSqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-827 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:874` | O/6 | Generated | `io_toIssueBlock_intUops_12_bits_waitSqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-828 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:875` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_loadWaitBit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-829 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:876` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_loadWaitStrict` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-830 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:877` | O/6 | Generated | `io_toIssueBlock_intUops_12_bits_ssid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-831 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:878` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-832 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:879` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-833 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:880` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-834 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:881` | O/2 | Generated | `io_toIssueBlock_intUops_12_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-835 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:882` | O/2 | Generated | `io_toIssueBlock_intUops_12_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-836 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:883` | O/2 | Generated | `io_toIssueBlock_intUops_12_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-837 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:884` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-838 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:885` | O/6 | Generated | `io_toIssueBlock_intUops_12_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-839 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:886` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_lqIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-840 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:887` | O/7 | Generated | `io_toIssueBlock_intUops_12_bits_lqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-841 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:888` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-842 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:889` | O/1 | Generated | `io_toIssueBlock_intUops_12_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-843 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:890` | O/6 | Generated | `io_toIssueBlock_intUops_12_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-844 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:891` | O/1 | Generated | `io_toIssueBlock_intUops_13_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-845 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:892` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-846 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:893` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-847 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:894` | O/6 | Generated | `io_toIssueBlock_intUops_13_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-848 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:895` | O/5 | Generated | `io_toIssueBlock_intUops_13_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-849 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:896` | O/4 | Generated | `io_toIssueBlock_intUops_13_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-850 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:897` | O/33 | Generated | `io_toIssueBlock_intUops_13_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-851 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:898` | O/12 | Generated | `io_toIssueBlock_intUops_13_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-852 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:899` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-853 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:900` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-854 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:901` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-855 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:902` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-856 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:903` | O/4 | Generated | `io_toIssueBlock_intUops_13_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-857 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:904` | O/32 | Generated | `io_toIssueBlock_intUops_13_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-858 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:905` | O/8 | Generated | `io_toIssueBlock_intUops_13_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-859 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:906` | O/5 | Generated | `io_toIssueBlock_intUops_13_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-860 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:907` | O/8 | Generated | `io_toIssueBlock_intUops_13_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-861 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:908` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-862 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:909` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-863 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:910` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-864 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:911` | O/3 | Generated | `io_toIssueBlock_intUops_13_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-865 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:912` | O/3 | Generated | `io_toIssueBlock_intUops_13_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-866 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:913` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-867 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:914` | O/9 | Generated | `io_toIssueBlock_intUops_13_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-868 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:915` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_storeSetHit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-869 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:916` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_waitSqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-870 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:917` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_waitSqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-871 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:918` | O/6 | Generated | `io_toIssueBlock_intUops_13_bits_waitSqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-872 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:919` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_loadWaitBit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-873 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:920` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_loadWaitStrict` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-874 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:921` | O/6 | Generated | `io_toIssueBlock_intUops_13_bits_ssid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-875 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:922` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-876 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:923` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-877 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:924` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-878 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:925` | O/2 | Generated | `io_toIssueBlock_intUops_13_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-879 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:926` | O/2 | Generated | `io_toIssueBlock_intUops_13_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-880 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:927` | O/2 | Generated | `io_toIssueBlock_intUops_13_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-881 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:928` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-882 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:929` | O/6 | Generated | `io_toIssueBlock_intUops_13_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-883 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:930` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_lqIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-884 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:931` | O/7 | Generated | `io_toIssueBlock_intUops_13_bits_lqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-885 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:932` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-886 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:933` | O/1 | Generated | `io_toIssueBlock_intUops_13_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-887 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:934` | O/6 | Generated | `io_toIssueBlock_intUops_13_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-888 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:935` | I/1 | Generated | `io_toIssueBlock_intUops_14_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-889 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:936` | O/1 | Generated | `io_toIssueBlock_intUops_14_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-890 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:937` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-891 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:938` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-892 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:939` | O/6 | Generated | `io_toIssueBlock_intUops_14_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-893 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:940` | O/5 | Generated | `io_toIssueBlock_intUops_14_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-894 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:941` | O/4 | Generated | `io_toIssueBlock_intUops_14_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-895 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:942` | O/33 | Generated | `io_toIssueBlock_intUops_14_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-896 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:943` | O/12 | Generated | `io_toIssueBlock_intUops_14_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-897 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:944` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-898 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:945` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-899 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:946` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-900 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:947` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-901 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:948` | O/4 | Generated | `io_toIssueBlock_intUops_14_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-902 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:949` | O/32 | Generated | `io_toIssueBlock_intUops_14_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-903 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:950` | O/8 | Generated | `io_toIssueBlock_intUops_14_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-904 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:951` | O/5 | Generated | `io_toIssueBlock_intUops_14_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-905 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:952` | O/8 | Generated | `io_toIssueBlock_intUops_14_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-906 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:953` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-907 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:954` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-908 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:955` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-909 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:956` | O/3 | Generated | `io_toIssueBlock_intUops_14_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-910 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:957` | O/3 | Generated | `io_toIssueBlock_intUops_14_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-911 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:958` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-912 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:959` | O/9 | Generated | `io_toIssueBlock_intUops_14_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-913 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:960` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_storeSetHit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-914 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:961` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_waitSqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-915 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:962` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_waitSqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-916 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:963` | O/6 | Generated | `io_toIssueBlock_intUops_14_bits_waitSqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-917 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:964` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_loadWaitBit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-918 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:965` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_loadWaitStrict` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-919 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:966` | O/6 | Generated | `io_toIssueBlock_intUops_14_bits_ssid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-920 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:967` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-921 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:968` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-922 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:969` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-923 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:970` | O/2 | Generated | `io_toIssueBlock_intUops_14_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-924 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:971` | O/2 | Generated | `io_toIssueBlock_intUops_14_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-925 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:972` | O/2 | Generated | `io_toIssueBlock_intUops_14_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-926 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:973` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-927 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:974` | O/6 | Generated | `io_toIssueBlock_intUops_14_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-928 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:975` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_lqIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-929 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:976` | O/7 | Generated | `io_toIssueBlock_intUops_14_bits_lqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-930 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:977` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-931 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:978` | O/1 | Generated | `io_toIssueBlock_intUops_14_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-932 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:979` | O/6 | Generated | `io_toIssueBlock_intUops_14_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-933 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:980` | O/1 | Generated | `io_toIssueBlock_intUops_15_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-934 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:981` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-935 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:982` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-936 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:983` | O/6 | Generated | `io_toIssueBlock_intUops_15_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-937 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:984` | O/5 | Generated | `io_toIssueBlock_intUops_15_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-938 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:985` | O/4 | Generated | `io_toIssueBlock_intUops_15_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-939 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:986` | O/33 | Generated | `io_toIssueBlock_intUops_15_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-940 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:987` | O/12 | Generated | `io_toIssueBlock_intUops_15_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-941 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:988` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-942 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:989` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-943 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:990` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-944 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:991` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-945 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:992` | O/4 | Generated | `io_toIssueBlock_intUops_15_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-946 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:993` | O/32 | Generated | `io_toIssueBlock_intUops_15_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-947 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:994` | O/8 | Generated | `io_toIssueBlock_intUops_15_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-948 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:995` | O/5 | Generated | `io_toIssueBlock_intUops_15_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-949 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:996` | O/8 | Generated | `io_toIssueBlock_intUops_15_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-950 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:997` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-951 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:998` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-952 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:999` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-953 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1000` | O/3 | Generated | `io_toIssueBlock_intUops_15_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-954 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1001` | O/3 | Generated | `io_toIssueBlock_intUops_15_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-955 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1002` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-956 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1003` | O/9 | Generated | `io_toIssueBlock_intUops_15_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-957 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1004` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_storeSetHit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-958 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1005` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_waitSqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-959 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1006` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_waitSqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-960 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1007` | O/6 | Generated | `io_toIssueBlock_intUops_15_bits_waitSqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-961 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1008` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_loadWaitBit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-962 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1009` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_loadWaitStrict` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-963 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1010` | O/6 | Generated | `io_toIssueBlock_intUops_15_bits_ssid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-964 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1011` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-965 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1012` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-966 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1013` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-967 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1014` | O/2 | Generated | `io_toIssueBlock_intUops_15_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-968 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1015` | O/2 | Generated | `io_toIssueBlock_intUops_15_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-969 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1016` | O/2 | Generated | `io_toIssueBlock_intUops_15_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-970 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1017` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-971 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1018` | O/6 | Generated | `io_toIssueBlock_intUops_15_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-972 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1019` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_lqIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-973 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1020` | O/7 | Generated | `io_toIssueBlock_intUops_15_bits_lqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-974 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1021` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-975 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1022` | O/1 | Generated | `io_toIssueBlock_intUops_15_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-976 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1023` | O/6 | Generated | `io_toIssueBlock_intUops_15_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-977 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1024` | I/1 | Generated | `io_toIssueBlock_intUops_16_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-978 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1025` | O/1 | Generated | `io_toIssueBlock_intUops_16_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-979 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1026` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-980 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1027` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-981 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1028` | O/6 | Generated | `io_toIssueBlock_intUops_16_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-982 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1029` | O/5 | Generated | `io_toIssueBlock_intUops_16_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-983 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1030` | O/4 | Generated | `io_toIssueBlock_intUops_16_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-984 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1031` | O/33 | Generated | `io_toIssueBlock_intUops_16_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-985 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1032` | O/12 | Generated | `io_toIssueBlock_intUops_16_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-986 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1033` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-987 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1034` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-988 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1035` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-989 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1036` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-990 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1037` | O/4 | Generated | `io_toIssueBlock_intUops_16_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-991 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1038` | O/32 | Generated | `io_toIssueBlock_intUops_16_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-992 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1039` | O/8 | Generated | `io_toIssueBlock_intUops_16_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-993 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1040` | O/5 | Generated | `io_toIssueBlock_intUops_16_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-994 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1041` | O/8 | Generated | `io_toIssueBlock_intUops_16_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-995 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1042` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-996 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1043` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-997 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1044` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-998 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1045` | O/3 | Generated | `io_toIssueBlock_intUops_16_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-999 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1046` | O/3 | Generated | `io_toIssueBlock_intUops_16_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1000 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1047` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1001 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1048` | O/9 | Generated | `io_toIssueBlock_intUops_16_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1002 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1049` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_storeSetHit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1003 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1050` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_waitSqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1004 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1051` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_waitSqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1005 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1052` | O/6 | Generated | `io_toIssueBlock_intUops_16_bits_waitSqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1006 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1053` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_loadWaitBit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1007 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1054` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_loadWaitStrict` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1008 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1055` | O/6 | Generated | `io_toIssueBlock_intUops_16_bits_ssid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1009 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1056` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1010 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1057` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1011 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1058` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1012 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1059` | O/2 | Generated | `io_toIssueBlock_intUops_16_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1013 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1060` | O/2 | Generated | `io_toIssueBlock_intUops_16_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1014 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1061` | O/2 | Generated | `io_toIssueBlock_intUops_16_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1015 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1062` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1016 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1063` | O/6 | Generated | `io_toIssueBlock_intUops_16_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1017 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1064` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_lqIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1018 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1065` | O/7 | Generated | `io_toIssueBlock_intUops_16_bits_lqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1019 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1066` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1020 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1067` | O/1 | Generated | `io_toIssueBlock_intUops_16_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1021 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1068` | O/6 | Generated | `io_toIssueBlock_intUops_16_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1022 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1069` | O/1 | Generated | `io_toIssueBlock_intUops_17_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1023 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1070` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1024 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1071` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1025 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1072` | O/6 | Generated | `io_toIssueBlock_intUops_17_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1026 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1073` | O/5 | Generated | `io_toIssueBlock_intUops_17_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1027 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1074` | O/4 | Generated | `io_toIssueBlock_intUops_17_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1028 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1075` | O/33 | Generated | `io_toIssueBlock_intUops_17_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1029 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1076` | O/12 | Generated | `io_toIssueBlock_intUops_17_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1030 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1077` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1031 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1078` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1032 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1079` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1033 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1080` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1034 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1081` | O/4 | Generated | `io_toIssueBlock_intUops_17_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1035 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1082` | O/32 | Generated | `io_toIssueBlock_intUops_17_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1036 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1083` | O/8 | Generated | `io_toIssueBlock_intUops_17_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1037 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1084` | O/5 | Generated | `io_toIssueBlock_intUops_17_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1038 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1085` | O/8 | Generated | `io_toIssueBlock_intUops_17_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1039 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1086` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1040 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1087` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1041 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1088` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1042 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1089` | O/3 | Generated | `io_toIssueBlock_intUops_17_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1043 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1090` | O/3 | Generated | `io_toIssueBlock_intUops_17_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1044 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1091` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1045 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1092` | O/9 | Generated | `io_toIssueBlock_intUops_17_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1046 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1093` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_storeSetHit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1047 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1094` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_waitSqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1048 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1095` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_waitSqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1049 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1096` | O/6 | Generated | `io_toIssueBlock_intUops_17_bits_waitSqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1050 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1097` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_loadWaitBit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1051 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1098` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_loadWaitStrict` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1052 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1099` | O/6 | Generated | `io_toIssueBlock_intUops_17_bits_ssid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1053 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1100` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1054 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1101` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1055 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1102` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1056 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1103` | O/2 | Generated | `io_toIssueBlock_intUops_17_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1057 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1104` | O/2 | Generated | `io_toIssueBlock_intUops_17_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1058 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1105` | O/2 | Generated | `io_toIssueBlock_intUops_17_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1059 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1106` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1060 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1107` | O/6 | Generated | `io_toIssueBlock_intUops_17_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1061 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1108` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_lqIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1062 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1109` | O/7 | Generated | `io_toIssueBlock_intUops_17_bits_lqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1063 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1110` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1064 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1111` | O/1 | Generated | `io_toIssueBlock_intUops_17_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1065 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1112` | O/6 | Generated | `io_toIssueBlock_intUops_17_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1066 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1113` | I/1 | Generated | `io_toIssueBlock_intUops_18_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1067 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1114` | O/1 | Generated | `io_toIssueBlock_intUops_18_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1068 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1115` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1069 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1116` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1070 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1117` | O/6 | Generated | `io_toIssueBlock_intUops_18_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1071 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1118` | O/5 | Generated | `io_toIssueBlock_intUops_18_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1072 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1119` | O/4 | Generated | `io_toIssueBlock_intUops_18_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1073 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1120` | O/4 | Generated | `io_toIssueBlock_intUops_18_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1074 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1121` | O/4 | Generated | `io_toIssueBlock_intUops_18_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1075 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1122` | O/33 | Generated | `io_toIssueBlock_intUops_18_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1076 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1123` | O/12 | Generated | `io_toIssueBlock_intUops_18_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1077 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1124` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1078 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1125` | O/4 | Generated | `io_toIssueBlock_intUops_18_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1079 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1126` | O/32 | Generated | `io_toIssueBlock_intUops_18_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1080 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1127` | O/3 | Generated | `io_toIssueBlock_intUops_18_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1081 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1128` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1082 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1129` | O/3 | Generated | `io_toIssueBlock_intUops_18_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1083 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1130` | O/8 | Generated | `io_toIssueBlock_intUops_18_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1084 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1131` | O/8 | Generated | `io_toIssueBlock_intUops_18_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1085 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1132` | O/8 | Generated | `io_toIssueBlock_intUops_18_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1086 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1133` | O/5 | Generated | `io_toIssueBlock_intUops_18_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1087 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1134` | O/8 | Generated | `io_toIssueBlock_intUops_18_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1088 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1135` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1089 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1136` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1090 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1137` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1091 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1138` | O/3 | Generated | `io_toIssueBlock_intUops_18_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1092 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1139` | O/3 | Generated | `io_toIssueBlock_intUops_18_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1093 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1140` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1094 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1141` | O/9 | Generated | `io_toIssueBlock_intUops_18_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1095 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1142` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_storeSetHit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1096 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1143` | O/6 | Generated | `io_toIssueBlock_intUops_18_bits_ssid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1097 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1144` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1098 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1145` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1099 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1146` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1100 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1147` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1101 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1148` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1102 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1149` | O/2 | Generated | `io_toIssueBlock_intUops_18_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1103 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1150` | O/2 | Generated | `io_toIssueBlock_intUops_18_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1104 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1151` | O/2 | Generated | `io_toIssueBlock_intUops_18_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1105 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1152` | O/2 | Generated | `io_toIssueBlock_intUops_18_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1106 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1153` | O/2 | Generated | `io_toIssueBlock_intUops_18_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1107 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1154` | O/2 | Generated | `io_toIssueBlock_intUops_18_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1108 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1155` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1109 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1156` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1110 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1157` | O/6 | Generated | `io_toIssueBlock_intUops_18_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1111 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1158` | O/6 | Generated | `io_toIssueBlock_intUops_18_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1112 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1159` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1113 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1160` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1114 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1161` | O/6 | Generated | `io_toIssueBlock_intUops_18_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1115 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1162` | O/1 | Generated | `io_toIssueBlock_intUops_18_bits_isDropAmocasSta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1116 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1163` | O/1 | Generated | `io_toIssueBlock_intUops_19_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1117 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1164` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1118 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1165` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1119 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1166` | O/6 | Generated | `io_toIssueBlock_intUops_19_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1120 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1167` | O/5 | Generated | `io_toIssueBlock_intUops_19_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1121 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1168` | O/4 | Generated | `io_toIssueBlock_intUops_19_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1122 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1169` | O/4 | Generated | `io_toIssueBlock_intUops_19_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1123 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1170` | O/4 | Generated | `io_toIssueBlock_intUops_19_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1124 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1171` | O/33 | Generated | `io_toIssueBlock_intUops_19_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1125 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1172` | O/12 | Generated | `io_toIssueBlock_intUops_19_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1126 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1173` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1127 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1174` | O/4 | Generated | `io_toIssueBlock_intUops_19_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1128 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1175` | O/32 | Generated | `io_toIssueBlock_intUops_19_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1129 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1176` | O/3 | Generated | `io_toIssueBlock_intUops_19_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1130 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1177` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1131 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1178` | O/3 | Generated | `io_toIssueBlock_intUops_19_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1132 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1179` | O/8 | Generated | `io_toIssueBlock_intUops_19_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1133 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1180` | O/8 | Generated | `io_toIssueBlock_intUops_19_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1134 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1181` | O/8 | Generated | `io_toIssueBlock_intUops_19_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1135 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1182` | O/5 | Generated | `io_toIssueBlock_intUops_19_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1136 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1183` | O/8 | Generated | `io_toIssueBlock_intUops_19_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1137 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1184` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1138 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1185` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1139 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1186` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1140 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1187` | O/3 | Generated | `io_toIssueBlock_intUops_19_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1141 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1188` | O/3 | Generated | `io_toIssueBlock_intUops_19_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1142 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1189` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1143 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1190` | O/9 | Generated | `io_toIssueBlock_intUops_19_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1144 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1191` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_storeSetHit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1145 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1192` | O/6 | Generated | `io_toIssueBlock_intUops_19_bits_ssid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1146 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1193` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1147 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1194` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1148 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1195` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1149 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1196` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1150 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1197` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1151 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1198` | O/2 | Generated | `io_toIssueBlock_intUops_19_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1152 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1199` | O/2 | Generated | `io_toIssueBlock_intUops_19_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1153 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1200` | O/2 | Generated | `io_toIssueBlock_intUops_19_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1154 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1201` | O/2 | Generated | `io_toIssueBlock_intUops_19_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1155 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1202` | O/2 | Generated | `io_toIssueBlock_intUops_19_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1156 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1203` | O/2 | Generated | `io_toIssueBlock_intUops_19_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1157 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1204` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1158 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1205` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1159 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1206` | O/6 | Generated | `io_toIssueBlock_intUops_19_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1160 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1207` | O/6 | Generated | `io_toIssueBlock_intUops_19_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1161 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1208` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1162 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1209` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1163 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1210` | O/6 | Generated | `io_toIssueBlock_intUops_19_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1164 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1211` | O/1 | Generated | `io_toIssueBlock_intUops_19_bits_isDropAmocasSta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1165 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1212` | I/1 | Generated | `io_toIssueBlock_intUops_20_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1166 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1213` | O/1 | Generated | `io_toIssueBlock_intUops_20_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1167 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1214` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1168 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1215` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1169 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1216` | O/6 | Generated | `io_toIssueBlock_intUops_20_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1170 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1217` | O/5 | Generated | `io_toIssueBlock_intUops_20_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1171 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1218` | O/4 | Generated | `io_toIssueBlock_intUops_20_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1172 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1219` | O/4 | Generated | `io_toIssueBlock_intUops_20_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1173 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1220` | O/4 | Generated | `io_toIssueBlock_intUops_20_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1174 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1221` | O/33 | Generated | `io_toIssueBlock_intUops_20_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1175 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1222` | O/12 | Generated | `io_toIssueBlock_intUops_20_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1176 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1223` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1177 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1224` | O/4 | Generated | `io_toIssueBlock_intUops_20_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1178 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1225` | O/32 | Generated | `io_toIssueBlock_intUops_20_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1179 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1226` | O/3 | Generated | `io_toIssueBlock_intUops_20_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1180 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1227` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1181 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1228` | O/3 | Generated | `io_toIssueBlock_intUops_20_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1182 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1229` | O/8 | Generated | `io_toIssueBlock_intUops_20_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1183 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1230` | O/8 | Generated | `io_toIssueBlock_intUops_20_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1184 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1231` | O/8 | Generated | `io_toIssueBlock_intUops_20_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1185 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1232` | O/5 | Generated | `io_toIssueBlock_intUops_20_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1186 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1233` | O/8 | Generated | `io_toIssueBlock_intUops_20_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1187 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1234` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1188 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1235` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1189 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1236` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1190 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1237` | O/3 | Generated | `io_toIssueBlock_intUops_20_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1191 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1238` | O/3 | Generated | `io_toIssueBlock_intUops_20_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1192 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1239` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1193 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1240` | O/9 | Generated | `io_toIssueBlock_intUops_20_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1194 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1241` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_storeSetHit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1195 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1242` | O/6 | Generated | `io_toIssueBlock_intUops_20_bits_ssid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1196 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1243` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1197 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1244` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1198 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1245` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1199 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1246` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1200 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1247` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1201 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1248` | O/2 | Generated | `io_toIssueBlock_intUops_20_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1202 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1249` | O/2 | Generated | `io_toIssueBlock_intUops_20_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1203 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1250` | O/2 | Generated | `io_toIssueBlock_intUops_20_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1204 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1251` | O/2 | Generated | `io_toIssueBlock_intUops_20_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1205 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1252` | O/2 | Generated | `io_toIssueBlock_intUops_20_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1206 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1253` | O/2 | Generated | `io_toIssueBlock_intUops_20_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1207 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1254` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1208 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1255` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1209 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1256` | O/6 | Generated | `io_toIssueBlock_intUops_20_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1210 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1257` | O/6 | Generated | `io_toIssueBlock_intUops_20_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1211 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1258` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1212 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1259` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1213 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1260` | O/6 | Generated | `io_toIssueBlock_intUops_20_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1214 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1261` | O/1 | Generated | `io_toIssueBlock_intUops_20_bits_isDropAmocasSta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1215 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1262` | O/1 | Generated | `io_toIssueBlock_intUops_21_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1216 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1263` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_isRVC` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1217 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1264` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_ftqPtr_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1218 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1265` | O/6 | Generated | `io_toIssueBlock_intUops_21_bits_ftqPtr_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1219 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1266` | O/5 | Generated | `io_toIssueBlock_intUops_21_bits_ftqOffset` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1220 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1267` | O/4 | Generated | `io_toIssueBlock_intUops_21_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1221 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1268` | O/4 | Generated | `io_toIssueBlock_intUops_21_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1222 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1269` | O/4 | Generated | `io_toIssueBlock_intUops_21_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1223 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1270` | O/33 | Generated | `io_toIssueBlock_intUops_21_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1224 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1271` | O/12 | Generated | `io_toIssueBlock_intUops_21_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1225 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1272` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1226 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1273` | O/4 | Generated | `io_toIssueBlock_intUops_21_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1227 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1274` | O/32 | Generated | `io_toIssueBlock_intUops_21_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1228 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1275` | O/3 | Generated | `io_toIssueBlock_intUops_21_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1229 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1276` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1230 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1277` | O/3 | Generated | `io_toIssueBlock_intUops_21_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1231 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1278` | O/8 | Generated | `io_toIssueBlock_intUops_21_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1232 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1279` | O/8 | Generated | `io_toIssueBlock_intUops_21_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1233 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1280` | O/8 | Generated | `io_toIssueBlock_intUops_21_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1234 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1281` | O/5 | Generated | `io_toIssueBlock_intUops_21_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1235 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1282` | O/8 | Generated | `io_toIssueBlock_intUops_21_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1236 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1283` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1237 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1284` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1238 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1285` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1239 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1286` | O/3 | Generated | `io_toIssueBlock_intUops_21_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1240 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1287` | O/3 | Generated | `io_toIssueBlock_intUops_21_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1241 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1288` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1242 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1289` | O/9 | Generated | `io_toIssueBlock_intUops_21_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1243 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1290` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_storeSetHit` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1244 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1291` | O/6 | Generated | `io_toIssueBlock_intUops_21_bits_ssid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1245 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1292` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1246 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1293` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1247 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1294` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1248 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1295` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1249 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1296` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1250 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1297` | O/2 | Generated | `io_toIssueBlock_intUops_21_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1251 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1298` | O/2 | Generated | `io_toIssueBlock_intUops_21_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1252 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1299` | O/2 | Generated | `io_toIssueBlock_intUops_21_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1253 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1300` | O/2 | Generated | `io_toIssueBlock_intUops_21_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1254 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1301` | O/2 | Generated | `io_toIssueBlock_intUops_21_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1255 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1302` | O/2 | Generated | `io_toIssueBlock_intUops_21_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1256 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1303` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_useRegCache_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1257 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1304` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_useRegCache_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1258 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1305` | O/6 | Generated | `io_toIssueBlock_intUops_21_bits_regCacheIdx_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1259 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1306` | O/6 | Generated | `io_toIssueBlock_intUops_21_bits_regCacheIdx_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1260 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1307` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1261 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1308` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1262 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1309` | O/6 | Generated | `io_toIssueBlock_intUops_21_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1263 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1310` | O/1 | Generated | `io_toIssueBlock_intUops_21_bits_isDropAmocasSta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1264 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1311` | I/1 | Generated | `io_toIssueBlock_fpUops_0_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1265 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1312` | O/1 | Generated | `io_toIssueBlock_fpUops_0_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1266 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1313` | O/4 | Generated | `io_toIssueBlock_fpUops_0_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1267 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1314` | O/4 | Generated | `io_toIssueBlock_fpUops_0_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1268 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1315` | O/4 | Generated | `io_toIssueBlock_fpUops_0_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1269 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1316` | O/33 | Generated | `io_toIssueBlock_fpUops_0_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1270 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1317` | O/12 | Generated | `io_toIssueBlock_fpUops_0_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1271 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1318` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1272 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1319` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1273 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1320` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1274 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1321` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1275 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1322` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1276 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1323` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1277 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1324` | O/4 | Generated | `io_toIssueBlock_fpUops_0_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1278 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1325` | O/32 | Generated | `io_toIssueBlock_fpUops_0_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1279 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1326` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1280 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1327` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1281 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1328` | O/3 | Generated | `io_toIssueBlock_fpUops_0_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1282 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1329` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1283 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1330` | O/3 | Generated | `io_toIssueBlock_fpUops_0_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1284 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1331` | O/8 | Generated | `io_toIssueBlock_fpUops_0_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1285 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1332` | O/8 | Generated | `io_toIssueBlock_fpUops_0_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1286 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1333` | O/8 | Generated | `io_toIssueBlock_fpUops_0_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1287 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1334` | O/5 | Generated | `io_toIssueBlock_fpUops_0_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1288 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1335` | O/8 | Generated | `io_toIssueBlock_fpUops_0_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1289 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1336` | O/5 | Generated | `io_toIssueBlock_fpUops_0_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1290 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1337` | O/3 | Generated | `io_toIssueBlock_fpUops_0_bits_frm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1291 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1338` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1292 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1339` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1293 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1340` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1294 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1341` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1295 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1342` | O/3 | Generated | `io_toIssueBlock_fpUops_0_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1296 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1343` | O/3 | Generated | `io_toIssueBlock_fpUops_0_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1297 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1344` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1298 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1345` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1299 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1346` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1300 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1347` | O/3 | Generated | `io_toIssueBlock_fpUops_0_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1301 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1348` | O/3 | Generated | `io_toIssueBlock_fpUops_0_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1302 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1349` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1303 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1350` | O/9 | Generated | `io_toIssueBlock_fpUops_0_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1304 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1351` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1305 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1352` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1306 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1353` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1307 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1354` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1308 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1355` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1309 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1356` | O/2 | Generated | `io_toIssueBlock_fpUops_0_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1310 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1357` | O/2 | Generated | `io_toIssueBlock_fpUops_0_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1311 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1358` | O/2 | Generated | `io_toIssueBlock_fpUops_0_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1312 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1359` | O/2 | Generated | `io_toIssueBlock_fpUops_0_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1313 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1360` | O/2 | Generated | `io_toIssueBlock_fpUops_0_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1314 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1361` | O/2 | Generated | `io_toIssueBlock_fpUops_0_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1315 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1362` | O/2 | Generated | `io_toIssueBlock_fpUops_0_bits_srcLoadDependency_2_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1316 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1363` | O/2 | Generated | `io_toIssueBlock_fpUops_0_bits_srcLoadDependency_2_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1317 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1364` | O/2 | Generated | `io_toIssueBlock_fpUops_0_bits_srcLoadDependency_2_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1318 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1365` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1319 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1366` | O/1 | Generated | `io_toIssueBlock_fpUops_0_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1320 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1367` | O/6 | Generated | `io_toIssueBlock_fpUops_0_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1321 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1368` | O/1 | Generated | `io_toIssueBlock_fpUops_1_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1322 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1369` | O/4 | Generated | `io_toIssueBlock_fpUops_1_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1323 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1370` | O/4 | Generated | `io_toIssueBlock_fpUops_1_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1324 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1371` | O/4 | Generated | `io_toIssueBlock_fpUops_1_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1325 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1372` | O/33 | Generated | `io_toIssueBlock_fpUops_1_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1326 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1373` | O/12 | Generated | `io_toIssueBlock_fpUops_1_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1327 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1374` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1328 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1375` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1329 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1376` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1330 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1377` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1331 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1378` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1332 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1379` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1333 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1380` | O/4 | Generated | `io_toIssueBlock_fpUops_1_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1334 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1381` | O/32 | Generated | `io_toIssueBlock_fpUops_1_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1335 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1382` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1336 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1383` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1337 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1384` | O/3 | Generated | `io_toIssueBlock_fpUops_1_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1338 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1385` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1339 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1386` | O/3 | Generated | `io_toIssueBlock_fpUops_1_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1340 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1387` | O/8 | Generated | `io_toIssueBlock_fpUops_1_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1341 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1388` | O/8 | Generated | `io_toIssueBlock_fpUops_1_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1342 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1389` | O/8 | Generated | `io_toIssueBlock_fpUops_1_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1343 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1390` | O/5 | Generated | `io_toIssueBlock_fpUops_1_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1344 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1391` | O/8 | Generated | `io_toIssueBlock_fpUops_1_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1345 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1392` | O/5 | Generated | `io_toIssueBlock_fpUops_1_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1346 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1393` | O/3 | Generated | `io_toIssueBlock_fpUops_1_bits_frm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1347 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1394` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1348 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1395` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1349 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1396` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1350 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1397` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1351 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1398` | O/3 | Generated | `io_toIssueBlock_fpUops_1_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1352 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1399` | O/3 | Generated | `io_toIssueBlock_fpUops_1_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1353 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1400` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1354 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1401` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1355 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1402` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1356 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1403` | O/3 | Generated | `io_toIssueBlock_fpUops_1_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1357 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1404` | O/3 | Generated | `io_toIssueBlock_fpUops_1_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1358 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1405` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1359 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1406` | O/9 | Generated | `io_toIssueBlock_fpUops_1_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1360 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1407` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1361 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1408` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1362 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1409` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1363 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1410` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1364 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1411` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1365 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1412` | O/2 | Generated | `io_toIssueBlock_fpUops_1_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1366 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1413` | O/2 | Generated | `io_toIssueBlock_fpUops_1_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1367 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1414` | O/2 | Generated | `io_toIssueBlock_fpUops_1_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1368 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1415` | O/2 | Generated | `io_toIssueBlock_fpUops_1_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1369 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1416` | O/2 | Generated | `io_toIssueBlock_fpUops_1_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1370 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1417` | O/2 | Generated | `io_toIssueBlock_fpUops_1_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1371 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1418` | O/2 | Generated | `io_toIssueBlock_fpUops_1_bits_srcLoadDependency_2_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1372 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1419` | O/2 | Generated | `io_toIssueBlock_fpUops_1_bits_srcLoadDependency_2_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1373 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1420` | O/2 | Generated | `io_toIssueBlock_fpUops_1_bits_srcLoadDependency_2_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1374 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1421` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1375 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1422` | O/1 | Generated | `io_toIssueBlock_fpUops_1_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1376 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1423` | O/6 | Generated | `io_toIssueBlock_fpUops_1_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1377 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1424` | I/1 | Generated | `io_toIssueBlock_fpUops_2_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1378 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1425` | O/1 | Generated | `io_toIssueBlock_fpUops_2_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1379 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1426` | O/4 | Generated | `io_toIssueBlock_fpUops_2_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1380 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1427` | O/4 | Generated | `io_toIssueBlock_fpUops_2_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1381 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1428` | O/4 | Generated | `io_toIssueBlock_fpUops_2_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1382 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1429` | O/33 | Generated | `io_toIssueBlock_fpUops_2_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1383 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1430` | O/12 | Generated | `io_toIssueBlock_fpUops_2_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1384 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1431` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1385 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1432` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1386 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1433` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1387 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1434` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1388 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1435` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1389 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1436` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1390 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1437` | O/4 | Generated | `io_toIssueBlock_fpUops_2_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1391 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1438` | O/32 | Generated | `io_toIssueBlock_fpUops_2_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1392 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1439` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1393 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1440` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1394 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1441` | O/3 | Generated | `io_toIssueBlock_fpUops_2_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1395 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1442` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1396 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1443` | O/3 | Generated | `io_toIssueBlock_fpUops_2_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1397 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1444` | O/8 | Generated | `io_toIssueBlock_fpUops_2_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1398 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1445` | O/8 | Generated | `io_toIssueBlock_fpUops_2_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1399 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1446` | O/8 | Generated | `io_toIssueBlock_fpUops_2_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1400 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1447` | O/5 | Generated | `io_toIssueBlock_fpUops_2_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1401 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1448` | O/8 | Generated | `io_toIssueBlock_fpUops_2_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1402 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1449` | O/5 | Generated | `io_toIssueBlock_fpUops_2_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1403 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1450` | O/3 | Generated | `io_toIssueBlock_fpUops_2_bits_frm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1404 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1451` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1405 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1452` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1406 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1453` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1407 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1454` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1408 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1455` | O/3 | Generated | `io_toIssueBlock_fpUops_2_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1409 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1456` | O/3 | Generated | `io_toIssueBlock_fpUops_2_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1410 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1457` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1411 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1458` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1412 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1459` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1413 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1460` | O/3 | Generated | `io_toIssueBlock_fpUops_2_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1414 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1461` | O/3 | Generated | `io_toIssueBlock_fpUops_2_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1415 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1462` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1416 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1463` | O/9 | Generated | `io_toIssueBlock_fpUops_2_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1417 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1464` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1418 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1465` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1419 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1466` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1420 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1467` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1421 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1468` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1422 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1469` | O/2 | Generated | `io_toIssueBlock_fpUops_2_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1423 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1470` | O/2 | Generated | `io_toIssueBlock_fpUops_2_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1424 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1471` | O/2 | Generated | `io_toIssueBlock_fpUops_2_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1425 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1472` | O/2 | Generated | `io_toIssueBlock_fpUops_2_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1426 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1473` | O/2 | Generated | `io_toIssueBlock_fpUops_2_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1427 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1474` | O/2 | Generated | `io_toIssueBlock_fpUops_2_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1428 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1475` | O/2 | Generated | `io_toIssueBlock_fpUops_2_bits_srcLoadDependency_2_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1429 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1476` | O/2 | Generated | `io_toIssueBlock_fpUops_2_bits_srcLoadDependency_2_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1430 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1477` | O/2 | Generated | `io_toIssueBlock_fpUops_2_bits_srcLoadDependency_2_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1431 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1478` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1432 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1479` | O/1 | Generated | `io_toIssueBlock_fpUops_2_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1433 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1480` | O/6 | Generated | `io_toIssueBlock_fpUops_2_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1434 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1481` | O/1 | Generated | `io_toIssueBlock_fpUops_3_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1435 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1482` | O/4 | Generated | `io_toIssueBlock_fpUops_3_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1436 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1483` | O/4 | Generated | `io_toIssueBlock_fpUops_3_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1437 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1484` | O/4 | Generated | `io_toIssueBlock_fpUops_3_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1438 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1485` | O/33 | Generated | `io_toIssueBlock_fpUops_3_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1439 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1486` | O/12 | Generated | `io_toIssueBlock_fpUops_3_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1440 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1487` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1441 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1488` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1442 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1489` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1443 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1490` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1444 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1491` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1445 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1492` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1446 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1493` | O/4 | Generated | `io_toIssueBlock_fpUops_3_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1447 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1494` | O/32 | Generated | `io_toIssueBlock_fpUops_3_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1448 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1495` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1449 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1496` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1450 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1497` | O/3 | Generated | `io_toIssueBlock_fpUops_3_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1451 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1498` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1452 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1499` | O/3 | Generated | `io_toIssueBlock_fpUops_3_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1453 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1500` | O/8 | Generated | `io_toIssueBlock_fpUops_3_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1454 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1501` | O/8 | Generated | `io_toIssueBlock_fpUops_3_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1455 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1502` | O/8 | Generated | `io_toIssueBlock_fpUops_3_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1456 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1503` | O/5 | Generated | `io_toIssueBlock_fpUops_3_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1457 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1504` | O/8 | Generated | `io_toIssueBlock_fpUops_3_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1458 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1505` | O/5 | Generated | `io_toIssueBlock_fpUops_3_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1459 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1506` | O/3 | Generated | `io_toIssueBlock_fpUops_3_bits_frm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1460 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1507` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1461 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1508` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1462 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1509` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1463 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1510` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1464 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1511` | O/3 | Generated | `io_toIssueBlock_fpUops_3_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1465 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1512` | O/3 | Generated | `io_toIssueBlock_fpUops_3_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1466 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1513` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1467 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1514` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1468 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1515` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1469 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1516` | O/3 | Generated | `io_toIssueBlock_fpUops_3_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1470 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1517` | O/3 | Generated | `io_toIssueBlock_fpUops_3_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1471 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1518` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1472 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1519` | O/9 | Generated | `io_toIssueBlock_fpUops_3_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1473 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1520` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1474 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1521` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1475 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1522` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1476 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1523` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1477 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1524` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1478 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1525` | O/2 | Generated | `io_toIssueBlock_fpUops_3_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1479 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1526` | O/2 | Generated | `io_toIssueBlock_fpUops_3_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1480 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1527` | O/2 | Generated | `io_toIssueBlock_fpUops_3_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1481 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1528` | O/2 | Generated | `io_toIssueBlock_fpUops_3_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1482 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1529` | O/2 | Generated | `io_toIssueBlock_fpUops_3_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1483 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1530` | O/2 | Generated | `io_toIssueBlock_fpUops_3_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1484 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1531` | O/2 | Generated | `io_toIssueBlock_fpUops_3_bits_srcLoadDependency_2_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1485 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1532` | O/2 | Generated | `io_toIssueBlock_fpUops_3_bits_srcLoadDependency_2_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1486 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1533` | O/2 | Generated | `io_toIssueBlock_fpUops_3_bits_srcLoadDependency_2_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1487 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1534` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1488 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1535` | O/1 | Generated | `io_toIssueBlock_fpUops_3_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1489 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1536` | O/6 | Generated | `io_toIssueBlock_fpUops_3_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1490 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1537` | I/1 | Generated | `io_toIssueBlock_fpUops_4_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1491 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1538` | O/1 | Generated | `io_toIssueBlock_fpUops_4_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1492 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1539` | O/4 | Generated | `io_toIssueBlock_fpUops_4_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1493 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1540` | O/4 | Generated | `io_toIssueBlock_fpUops_4_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1494 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1541` | O/4 | Generated | `io_toIssueBlock_fpUops_4_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1495 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1542` | O/33 | Generated | `io_toIssueBlock_fpUops_4_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1496 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1543` | O/12 | Generated | `io_toIssueBlock_fpUops_4_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1497 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1544` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1498 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1545` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1499 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1546` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1500 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1547` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1501 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1548` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1502 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1549` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1503 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1550` | O/4 | Generated | `io_toIssueBlock_fpUops_4_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1504 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1551` | O/32 | Generated | `io_toIssueBlock_fpUops_4_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1505 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1552` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1506 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1553` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1507 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1554` | O/3 | Generated | `io_toIssueBlock_fpUops_4_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1508 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1555` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1509 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1556` | O/3 | Generated | `io_toIssueBlock_fpUops_4_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1510 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1557` | O/8 | Generated | `io_toIssueBlock_fpUops_4_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1511 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1558` | O/8 | Generated | `io_toIssueBlock_fpUops_4_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1512 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1559` | O/8 | Generated | `io_toIssueBlock_fpUops_4_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1513 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1560` | O/5 | Generated | `io_toIssueBlock_fpUops_4_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1514 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1561` | O/8 | Generated | `io_toIssueBlock_fpUops_4_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1515 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1562` | O/5 | Generated | `io_toIssueBlock_fpUops_4_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1516 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1563` | O/3 | Generated | `io_toIssueBlock_fpUops_4_bits_frm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1517 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1564` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1518 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1565` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1519 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1566` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1520 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1567` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1521 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1568` | O/3 | Generated | `io_toIssueBlock_fpUops_4_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1522 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1569` | O/3 | Generated | `io_toIssueBlock_fpUops_4_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1523 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1570` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1524 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1571` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1525 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1572` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1526 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1573` | O/3 | Generated | `io_toIssueBlock_fpUops_4_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1527 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1574` | O/3 | Generated | `io_toIssueBlock_fpUops_4_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1528 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1575` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1529 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1576` | O/9 | Generated | `io_toIssueBlock_fpUops_4_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1530 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1577` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1531 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1578` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1532 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1579` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1533 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1580` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1534 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1581` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1535 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1582` | O/2 | Generated | `io_toIssueBlock_fpUops_4_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1536 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1583` | O/2 | Generated | `io_toIssueBlock_fpUops_4_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1537 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1584` | O/2 | Generated | `io_toIssueBlock_fpUops_4_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1538 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1585` | O/2 | Generated | `io_toIssueBlock_fpUops_4_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1539 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1586` | O/2 | Generated | `io_toIssueBlock_fpUops_4_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1540 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1587` | O/2 | Generated | `io_toIssueBlock_fpUops_4_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1541 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1588` | O/2 | Generated | `io_toIssueBlock_fpUops_4_bits_srcLoadDependency_2_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1542 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1589` | O/2 | Generated | `io_toIssueBlock_fpUops_4_bits_srcLoadDependency_2_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1543 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1590` | O/2 | Generated | `io_toIssueBlock_fpUops_4_bits_srcLoadDependency_2_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1544 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1591` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1545 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1592` | O/1 | Generated | `io_toIssueBlock_fpUops_4_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1546 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1593` | O/6 | Generated | `io_toIssueBlock_fpUops_4_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1547 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1594` | O/1 | Generated | `io_toIssueBlock_fpUops_5_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1548 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1595` | O/4 | Generated | `io_toIssueBlock_fpUops_5_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1549 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1596` | O/4 | Generated | `io_toIssueBlock_fpUops_5_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1550 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1597` | O/4 | Generated | `io_toIssueBlock_fpUops_5_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1551 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1598` | O/33 | Generated | `io_toIssueBlock_fpUops_5_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1552 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1599` | O/12 | Generated | `io_toIssueBlock_fpUops_5_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1553 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1600` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1554 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1601` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1555 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1602` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1556 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1603` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1557 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1604` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1558 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1605` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1559 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1606` | O/4 | Generated | `io_toIssueBlock_fpUops_5_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1560 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1607` | O/32 | Generated | `io_toIssueBlock_fpUops_5_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1561 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1608` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1562 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1609` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1563 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1610` | O/3 | Generated | `io_toIssueBlock_fpUops_5_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1564 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1611` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1565 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1612` | O/3 | Generated | `io_toIssueBlock_fpUops_5_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1566 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1613` | O/8 | Generated | `io_toIssueBlock_fpUops_5_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1567 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1614` | O/8 | Generated | `io_toIssueBlock_fpUops_5_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1568 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1615` | O/8 | Generated | `io_toIssueBlock_fpUops_5_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1569 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1616` | O/5 | Generated | `io_toIssueBlock_fpUops_5_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1570 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1617` | O/8 | Generated | `io_toIssueBlock_fpUops_5_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1571 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1618` | O/5 | Generated | `io_toIssueBlock_fpUops_5_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1572 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1619` | O/3 | Generated | `io_toIssueBlock_fpUops_5_bits_frm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1573 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1620` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1574 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1621` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1575 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1622` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1576 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1623` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1577 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1624` | O/3 | Generated | `io_toIssueBlock_fpUops_5_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1578 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1625` | O/3 | Generated | `io_toIssueBlock_fpUops_5_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1579 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1626` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1580 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1627` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1581 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1628` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1582 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1629` | O/3 | Generated | `io_toIssueBlock_fpUops_5_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1583 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1630` | O/3 | Generated | `io_toIssueBlock_fpUops_5_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1584 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1631` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1585 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1632` | O/9 | Generated | `io_toIssueBlock_fpUops_5_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1586 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1633` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1587 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1634` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1588 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1635` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1589 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1636` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1590 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1637` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1591 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1638` | O/2 | Generated | `io_toIssueBlock_fpUops_5_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1592 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1639` | O/2 | Generated | `io_toIssueBlock_fpUops_5_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1593 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1640` | O/2 | Generated | `io_toIssueBlock_fpUops_5_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1594 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1641` | O/2 | Generated | `io_toIssueBlock_fpUops_5_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1595 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1642` | O/2 | Generated | `io_toIssueBlock_fpUops_5_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1596 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1643` | O/2 | Generated | `io_toIssueBlock_fpUops_5_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1597 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1644` | O/2 | Generated | `io_toIssueBlock_fpUops_5_bits_srcLoadDependency_2_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1598 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1645` | O/2 | Generated | `io_toIssueBlock_fpUops_5_bits_srcLoadDependency_2_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1599 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1646` | O/2 | Generated | `io_toIssueBlock_fpUops_5_bits_srcLoadDependency_2_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1600 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1647` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1601 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1648` | O/1 | Generated | `io_toIssueBlock_fpUops_5_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1602 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1649` | O/6 | Generated | `io_toIssueBlock_fpUops_5_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1603 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1650` | I/1 | Generated | `io_toIssueBlock_fpUops_6_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1604 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1651` | O/1 | Generated | `io_toIssueBlock_fpUops_6_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1605 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1652` | O/4 | Generated | `io_toIssueBlock_fpUops_6_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1606 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1653` | O/4 | Generated | `io_toIssueBlock_fpUops_6_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1607 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1654` | O/4 | Generated | `io_toIssueBlock_fpUops_6_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1608 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1655` | O/33 | Generated | `io_toIssueBlock_fpUops_6_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1609 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1656` | O/12 | Generated | `io_toIssueBlock_fpUops_6_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1610 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1657` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1611 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1658` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1612 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1659` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1613 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1660` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1614 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1661` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1615 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1662` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1616 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1663` | O/4 | Generated | `io_toIssueBlock_fpUops_6_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1617 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1664` | O/32 | Generated | `io_toIssueBlock_fpUops_6_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1618 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1665` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1619 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1666` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1620 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1667` | O/3 | Generated | `io_toIssueBlock_fpUops_6_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1621 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1668` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1622 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1669` | O/3 | Generated | `io_toIssueBlock_fpUops_6_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1623 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1670` | O/8 | Generated | `io_toIssueBlock_fpUops_6_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1624 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1671` | O/8 | Generated | `io_toIssueBlock_fpUops_6_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1625 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1672` | O/8 | Generated | `io_toIssueBlock_fpUops_6_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1626 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1673` | O/5 | Generated | `io_toIssueBlock_fpUops_6_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1627 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1674` | O/8 | Generated | `io_toIssueBlock_fpUops_6_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1628 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1675` | O/5 | Generated | `io_toIssueBlock_fpUops_6_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1629 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1676` | O/3 | Generated | `io_toIssueBlock_fpUops_6_bits_frm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1630 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1677` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1631 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1678` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1632 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1679` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1633 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1680` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1634 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1681` | O/3 | Generated | `io_toIssueBlock_fpUops_6_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1635 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1682` | O/3 | Generated | `io_toIssueBlock_fpUops_6_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1636 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1683` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1637 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1684` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1638 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1685` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1639 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1686` | O/3 | Generated | `io_toIssueBlock_fpUops_6_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1640 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1687` | O/3 | Generated | `io_toIssueBlock_fpUops_6_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1641 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1688` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1642 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1689` | O/9 | Generated | `io_toIssueBlock_fpUops_6_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1643 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1690` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1644 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1691` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1645 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1692` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1646 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1693` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1647 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1694` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1648 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1695` | O/2 | Generated | `io_toIssueBlock_fpUops_6_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1649 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1696` | O/2 | Generated | `io_toIssueBlock_fpUops_6_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1650 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1697` | O/2 | Generated | `io_toIssueBlock_fpUops_6_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1651 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1698` | O/2 | Generated | `io_toIssueBlock_fpUops_6_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1652 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1699` | O/2 | Generated | `io_toIssueBlock_fpUops_6_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1653 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1700` | O/2 | Generated | `io_toIssueBlock_fpUops_6_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1654 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1701` | O/2 | Generated | `io_toIssueBlock_fpUops_6_bits_srcLoadDependency_2_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1655 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1702` | O/2 | Generated | `io_toIssueBlock_fpUops_6_bits_srcLoadDependency_2_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1656 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1703` | O/2 | Generated | `io_toIssueBlock_fpUops_6_bits_srcLoadDependency_2_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1657 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1704` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1658 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1705` | O/1 | Generated | `io_toIssueBlock_fpUops_6_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1659 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1706` | O/6 | Generated | `io_toIssueBlock_fpUops_6_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1660 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1707` | O/1 | Generated | `io_toIssueBlock_fpUops_7_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1661 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1708` | O/4 | Generated | `io_toIssueBlock_fpUops_7_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1662 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1709` | O/4 | Generated | `io_toIssueBlock_fpUops_7_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1663 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1710` | O/4 | Generated | `io_toIssueBlock_fpUops_7_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1664 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1711` | O/33 | Generated | `io_toIssueBlock_fpUops_7_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1665 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1712` | O/12 | Generated | `io_toIssueBlock_fpUops_7_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1666 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1713` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1667 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1714` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1668 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1715` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1669 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1716` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1670 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1717` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1671 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1718` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1672 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1719` | O/4 | Generated | `io_toIssueBlock_fpUops_7_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1673 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1720` | O/32 | Generated | `io_toIssueBlock_fpUops_7_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1674 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1721` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1675 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1722` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1676 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1723` | O/3 | Generated | `io_toIssueBlock_fpUops_7_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1677 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1724` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1678 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1725` | O/3 | Generated | `io_toIssueBlock_fpUops_7_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1679 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1726` | O/8 | Generated | `io_toIssueBlock_fpUops_7_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1680 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1727` | O/8 | Generated | `io_toIssueBlock_fpUops_7_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1681 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1728` | O/8 | Generated | `io_toIssueBlock_fpUops_7_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1682 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1729` | O/5 | Generated | `io_toIssueBlock_fpUops_7_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1683 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1730` | O/8 | Generated | `io_toIssueBlock_fpUops_7_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1684 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1731` | O/5 | Generated | `io_toIssueBlock_fpUops_7_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1685 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1732` | O/3 | Generated | `io_toIssueBlock_fpUops_7_bits_frm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1686 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1733` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1687 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1734` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1688 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1735` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1689 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1736` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1690 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1737` | O/3 | Generated | `io_toIssueBlock_fpUops_7_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1691 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1738` | O/3 | Generated | `io_toIssueBlock_fpUops_7_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1692 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1739` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1693 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1740` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1694 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1741` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1695 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1742` | O/3 | Generated | `io_toIssueBlock_fpUops_7_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1696 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1743` | O/3 | Generated | `io_toIssueBlock_fpUops_7_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1697 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1744` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1698 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1745` | O/9 | Generated | `io_toIssueBlock_fpUops_7_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1699 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1746` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1700 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1747` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1701 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1748` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1702 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1749` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1703 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1750` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1704 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1751` | O/2 | Generated | `io_toIssueBlock_fpUops_7_bits_srcLoadDependency_0_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1705 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1752` | O/2 | Generated | `io_toIssueBlock_fpUops_7_bits_srcLoadDependency_0_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1706 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1753` | O/2 | Generated | `io_toIssueBlock_fpUops_7_bits_srcLoadDependency_0_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1707 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1754` | O/2 | Generated | `io_toIssueBlock_fpUops_7_bits_srcLoadDependency_1_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1708 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1755` | O/2 | Generated | `io_toIssueBlock_fpUops_7_bits_srcLoadDependency_1_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1709 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1756` | O/2 | Generated | `io_toIssueBlock_fpUops_7_bits_srcLoadDependency_1_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1710 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1757` | O/2 | Generated | `io_toIssueBlock_fpUops_7_bits_srcLoadDependency_2_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1711 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1758` | O/2 | Generated | `io_toIssueBlock_fpUops_7_bits_srcLoadDependency_2_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1712 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1759` | O/2 | Generated | `io_toIssueBlock_fpUops_7_bits_srcLoadDependency_2_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1713 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1760` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1714 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1761` | O/1 | Generated | `io_toIssueBlock_fpUops_7_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1715 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1762` | O/6 | Generated | `io_toIssueBlock_fpUops_7_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1716 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1763` | I/1 | Generated | `io_toIssueBlock_vfUops_0_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1717 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1764` | O/1 | Generated | `io_toIssueBlock_vfUops_0_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1718 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1765` | O/4 | Generated | `io_toIssueBlock_vfUops_0_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1719 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1766` | O/4 | Generated | `io_toIssueBlock_vfUops_0_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1720 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1767` | O/4 | Generated | `io_toIssueBlock_vfUops_0_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1721 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1768` | O/33 | Generated | `io_toIssueBlock_vfUops_0_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1722 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1769` | O/12 | Generated | `io_toIssueBlock_vfUops_0_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1723 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1770` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1724 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1771` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1725 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1772` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1726 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1773` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1727 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1774` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1728 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1775` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1729 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1776` | O/4 | Generated | `io_toIssueBlock_vfUops_0_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1730 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1777` | O/32 | Generated | `io_toIssueBlock_vfUops_0_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1731 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1778` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1732 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1779` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1733 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1780` | O/3 | Generated | `io_toIssueBlock_vfUops_0_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1734 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1781` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1735 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1782` | O/3 | Generated | `io_toIssueBlock_vfUops_0_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1736 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1783` | O/8 | Generated | `io_toIssueBlock_vfUops_0_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1737 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1784` | O/8 | Generated | `io_toIssueBlock_vfUops_0_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1738 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1785` | O/8 | Generated | `io_toIssueBlock_vfUops_0_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1739 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1786` | O/5 | Generated | `io_toIssueBlock_vfUops_0_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1740 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1787` | O/8 | Generated | `io_toIssueBlock_vfUops_0_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1741 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1788` | O/5 | Generated | `io_toIssueBlock_vfUops_0_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1742 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1789` | O/3 | Generated | `io_toIssueBlock_vfUops_0_bits_frm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1743 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1790` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1744 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1791` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1745 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1792` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1746 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1793` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1747 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1794` | O/3 | Generated | `io_toIssueBlock_vfUops_0_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1748 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1795` | O/3 | Generated | `io_toIssueBlock_vfUops_0_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1749 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1796` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1750 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1797` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1751 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1798` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1752 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1799` | O/3 | Generated | `io_toIssueBlock_vfUops_0_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1753 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1800` | O/3 | Generated | `io_toIssueBlock_vfUops_0_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1754 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1801` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1755 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1802` | O/9 | Generated | `io_toIssueBlock_vfUops_0_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1756 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1803` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1757 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1804` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1758 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1805` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1759 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1806` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1760 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1807` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1761 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1808` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1762 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1809` | O/1 | Generated | `io_toIssueBlock_vfUops_0_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1763 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1810` | O/6 | Generated | `io_toIssueBlock_vfUops_0_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1764 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1811` | O/1 | Generated | `io_toIssueBlock_vfUops_1_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1765 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1812` | O/4 | Generated | `io_toIssueBlock_vfUops_1_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1766 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1813` | O/4 | Generated | `io_toIssueBlock_vfUops_1_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1767 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1814` | O/4 | Generated | `io_toIssueBlock_vfUops_1_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1768 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1815` | O/33 | Generated | `io_toIssueBlock_vfUops_1_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1769 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1816` | O/12 | Generated | `io_toIssueBlock_vfUops_1_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1770 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1817` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1771 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1818` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1772 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1819` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1773 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1820` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1774 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1821` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1775 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1822` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1776 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1823` | O/4 | Generated | `io_toIssueBlock_vfUops_1_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1777 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1824` | O/32 | Generated | `io_toIssueBlock_vfUops_1_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1778 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1825` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1779 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1826` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1780 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1827` | O/3 | Generated | `io_toIssueBlock_vfUops_1_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1781 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1828` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1782 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1829` | O/3 | Generated | `io_toIssueBlock_vfUops_1_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1783 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1830` | O/8 | Generated | `io_toIssueBlock_vfUops_1_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1784 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1831` | O/8 | Generated | `io_toIssueBlock_vfUops_1_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1785 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1832` | O/8 | Generated | `io_toIssueBlock_vfUops_1_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1786 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1833` | O/5 | Generated | `io_toIssueBlock_vfUops_1_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1787 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1834` | O/8 | Generated | `io_toIssueBlock_vfUops_1_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1788 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1835` | O/5 | Generated | `io_toIssueBlock_vfUops_1_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1789 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1836` | O/3 | Generated | `io_toIssueBlock_vfUops_1_bits_frm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1790 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1837` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1791 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1838` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1792 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1839` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1793 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1840` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1794 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1841` | O/3 | Generated | `io_toIssueBlock_vfUops_1_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1795 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1842` | O/3 | Generated | `io_toIssueBlock_vfUops_1_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1796 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1843` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1797 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1844` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1798 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1845` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1799 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1846` | O/3 | Generated | `io_toIssueBlock_vfUops_1_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1800 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1847` | O/3 | Generated | `io_toIssueBlock_vfUops_1_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1801 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1848` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1802 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1849` | O/9 | Generated | `io_toIssueBlock_vfUops_1_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1803 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1850` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1804 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1851` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1805 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1852` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1806 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1853` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1807 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1854` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1808 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1855` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1809 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1856` | O/1 | Generated | `io_toIssueBlock_vfUops_1_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1810 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1857` | O/6 | Generated | `io_toIssueBlock_vfUops_1_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1811 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1858` | I/1 | Generated | `io_toIssueBlock_vfUops_2_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1812 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1859` | O/1 | Generated | `io_toIssueBlock_vfUops_2_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1813 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1860` | O/4 | Generated | `io_toIssueBlock_vfUops_2_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1814 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1861` | O/4 | Generated | `io_toIssueBlock_vfUops_2_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1815 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1862` | O/4 | Generated | `io_toIssueBlock_vfUops_2_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1816 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1863` | O/33 | Generated | `io_toIssueBlock_vfUops_2_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1817 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1864` | O/12 | Generated | `io_toIssueBlock_vfUops_2_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1818 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1865` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1819 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1866` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1820 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1867` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1821 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1868` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1822 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1869` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1823 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1870` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1824 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1871` | O/4 | Generated | `io_toIssueBlock_vfUops_2_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1825 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1872` | O/32 | Generated | `io_toIssueBlock_vfUops_2_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1826 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1873` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1827 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1874` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1828 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1875` | O/3 | Generated | `io_toIssueBlock_vfUops_2_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1829 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1876` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1830 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1877` | O/3 | Generated | `io_toIssueBlock_vfUops_2_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1831 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1878` | O/8 | Generated | `io_toIssueBlock_vfUops_2_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1832 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1879` | O/8 | Generated | `io_toIssueBlock_vfUops_2_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1833 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1880` | O/8 | Generated | `io_toIssueBlock_vfUops_2_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1834 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1881` | O/5 | Generated | `io_toIssueBlock_vfUops_2_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1835 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1882` | O/8 | Generated | `io_toIssueBlock_vfUops_2_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1836 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1883` | O/5 | Generated | `io_toIssueBlock_vfUops_2_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1837 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1884` | O/3 | Generated | `io_toIssueBlock_vfUops_2_bits_frm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1838 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1885` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1839 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1886` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1840 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1887` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1841 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1888` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1842 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1889` | O/3 | Generated | `io_toIssueBlock_vfUops_2_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1843 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1890` | O/3 | Generated | `io_toIssueBlock_vfUops_2_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1844 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1891` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1845 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1892` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1846 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1893` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1847 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1894` | O/3 | Generated | `io_toIssueBlock_vfUops_2_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1848 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1895` | O/3 | Generated | `io_toIssueBlock_vfUops_2_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1849 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1896` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1850 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1897` | O/9 | Generated | `io_toIssueBlock_vfUops_2_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1851 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1898` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1852 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1899` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1853 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1900` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1854 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1901` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1855 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1902` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1856 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1903` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1857 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1904` | O/1 | Generated | `io_toIssueBlock_vfUops_2_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1858 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1905` | O/6 | Generated | `io_toIssueBlock_vfUops_2_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1859 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1906` | O/1 | Generated | `io_toIssueBlock_vfUops_3_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1860 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1907` | O/4 | Generated | `io_toIssueBlock_vfUops_3_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1861 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1908` | O/4 | Generated | `io_toIssueBlock_vfUops_3_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1862 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1909` | O/4 | Generated | `io_toIssueBlock_vfUops_3_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1863 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1910` | O/33 | Generated | `io_toIssueBlock_vfUops_3_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1864 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1911` | O/12 | Generated | `io_toIssueBlock_vfUops_3_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1865 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1912` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1866 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1913` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1867 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1914` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1868 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1915` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1869 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1916` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1870 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1917` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1871 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1918` | O/4 | Generated | `io_toIssueBlock_vfUops_3_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1872 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1919` | O/32 | Generated | `io_toIssueBlock_vfUops_3_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1873 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1920` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1874 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1921` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1875 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1922` | O/3 | Generated | `io_toIssueBlock_vfUops_3_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1876 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1923` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1877 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1924` | O/3 | Generated | `io_toIssueBlock_vfUops_3_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1878 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1925` | O/8 | Generated | `io_toIssueBlock_vfUops_3_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1879 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1926` | O/8 | Generated | `io_toIssueBlock_vfUops_3_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1880 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1927` | O/8 | Generated | `io_toIssueBlock_vfUops_3_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1881 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1928` | O/5 | Generated | `io_toIssueBlock_vfUops_3_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1882 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1929` | O/8 | Generated | `io_toIssueBlock_vfUops_3_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1883 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1930` | O/5 | Generated | `io_toIssueBlock_vfUops_3_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1884 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1931` | O/3 | Generated | `io_toIssueBlock_vfUops_3_bits_frm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1885 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1932` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1886 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1933` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1887 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1934` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1888 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1935` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1889 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1936` | O/3 | Generated | `io_toIssueBlock_vfUops_3_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1890 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1937` | O/3 | Generated | `io_toIssueBlock_vfUops_3_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1891 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1938` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1892 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1939` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1893 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1940` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1894 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1941` | O/3 | Generated | `io_toIssueBlock_vfUops_3_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1895 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1942` | O/3 | Generated | `io_toIssueBlock_vfUops_3_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1896 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1943` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1897 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1944` | O/9 | Generated | `io_toIssueBlock_vfUops_3_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1898 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1945` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1899 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1946` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1900 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1947` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1901 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1948` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1902 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1949` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1903 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1950` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1904 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1951` | O/1 | Generated | `io_toIssueBlock_vfUops_3_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1905 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1952` | O/6 | Generated | `io_toIssueBlock_vfUops_3_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1906 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1953` | I/1 | Generated | `io_toIssueBlock_vfUops_4_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1907 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1954` | O/1 | Generated | `io_toIssueBlock_vfUops_4_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1908 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1955` | O/4 | Generated | `io_toIssueBlock_vfUops_4_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1909 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1956` | O/4 | Generated | `io_toIssueBlock_vfUops_4_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1910 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1957` | O/4 | Generated | `io_toIssueBlock_vfUops_4_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1911 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1958` | O/33 | Generated | `io_toIssueBlock_vfUops_4_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1912 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1959` | O/12 | Generated | `io_toIssueBlock_vfUops_4_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1913 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1960` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1914 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1961` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1915 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1962` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1916 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1963` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1917 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1964` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1918 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1965` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1919 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1966` | O/4 | Generated | `io_toIssueBlock_vfUops_4_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1920 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1967` | O/32 | Generated | `io_toIssueBlock_vfUops_4_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1921 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1968` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1922 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1969` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1923 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1970` | O/3 | Generated | `io_toIssueBlock_vfUops_4_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1924 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1971` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1925 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1972` | O/3 | Generated | `io_toIssueBlock_vfUops_4_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1926 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1973` | O/8 | Generated | `io_toIssueBlock_vfUops_4_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1927 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1974` | O/8 | Generated | `io_toIssueBlock_vfUops_4_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1928 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1975` | O/8 | Generated | `io_toIssueBlock_vfUops_4_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1929 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1976` | O/5 | Generated | `io_toIssueBlock_vfUops_4_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1930 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1977` | O/8 | Generated | `io_toIssueBlock_vfUops_4_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1931 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1978` | O/5 | Generated | `io_toIssueBlock_vfUops_4_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1932 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1979` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1933 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1980` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1934 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1981` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1935 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1982` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1936 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1983` | O/3 | Generated | `io_toIssueBlock_vfUops_4_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1937 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1984` | O/3 | Generated | `io_toIssueBlock_vfUops_4_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1938 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1985` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1939 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1986` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1940 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1987` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1941 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1988` | O/3 | Generated | `io_toIssueBlock_vfUops_4_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1942 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1989` | O/3 | Generated | `io_toIssueBlock_vfUops_4_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1943 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1990` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1944 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1991` | O/9 | Generated | `io_toIssueBlock_vfUops_4_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1945 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1992` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1946 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1993` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1947 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1994` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1948 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1995` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1949 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1996` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1950 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1997` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1951 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1998` | O/1 | Generated | `io_toIssueBlock_vfUops_4_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1952 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:1999` | O/6 | Generated | `io_toIssueBlock_vfUops_4_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1953 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2000` | O/1 | Generated | `io_toIssueBlock_vfUops_5_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1954 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2001` | O/4 | Generated | `io_toIssueBlock_vfUops_5_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1955 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2002` | O/4 | Generated | `io_toIssueBlock_vfUops_5_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1956 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2003` | O/4 | Generated | `io_toIssueBlock_vfUops_5_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1957 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2004` | O/33 | Generated | `io_toIssueBlock_vfUops_5_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1958 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2005` | O/12 | Generated | `io_toIssueBlock_vfUops_5_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1959 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2006` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1960 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2007` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1961 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2008` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1962 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2009` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1963 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2010` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1964 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2011` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1965 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2012` | O/4 | Generated | `io_toIssueBlock_vfUops_5_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1966 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2013` | O/32 | Generated | `io_toIssueBlock_vfUops_5_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1967 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2014` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1968 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2015` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1969 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2016` | O/3 | Generated | `io_toIssueBlock_vfUops_5_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1970 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2017` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1971 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2018` | O/3 | Generated | `io_toIssueBlock_vfUops_5_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1972 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2019` | O/8 | Generated | `io_toIssueBlock_vfUops_5_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1973 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2020` | O/8 | Generated | `io_toIssueBlock_vfUops_5_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1974 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2021` | O/8 | Generated | `io_toIssueBlock_vfUops_5_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1975 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2022` | O/5 | Generated | `io_toIssueBlock_vfUops_5_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1976 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2023` | O/8 | Generated | `io_toIssueBlock_vfUops_5_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1977 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2024` | O/5 | Generated | `io_toIssueBlock_vfUops_5_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1978 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2025` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1979 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2026` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1980 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2027` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1981 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2028` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1982 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2029` | O/3 | Generated | `io_toIssueBlock_vfUops_5_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1983 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2030` | O/3 | Generated | `io_toIssueBlock_vfUops_5_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1984 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2031` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1985 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2032` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1986 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2033` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1987 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2034` | O/3 | Generated | `io_toIssueBlock_vfUops_5_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1988 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2035` | O/3 | Generated | `io_toIssueBlock_vfUops_5_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1989 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2036` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1990 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2037` | O/9 | Generated | `io_toIssueBlock_vfUops_5_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1991 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2038` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1992 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2039` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1993 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2040` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1994 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2041` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1995 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2042` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1996 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2043` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1997 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2044` | O/1 | Generated | `io_toIssueBlock_vfUops_5_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1998 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2045` | O/6 | Generated | `io_toIssueBlock_vfUops_5_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-1999 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2046` | I/1 | Generated | `io_toIssueBlock_vfUops_6_ready` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2000 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2047` | O/1 | Generated | `io_toIssueBlock_vfUops_6_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2001 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2048` | O/4 | Generated | `io_toIssueBlock_vfUops_6_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2002 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2049` | O/4 | Generated | `io_toIssueBlock_vfUops_6_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2003 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2050` | O/4 | Generated | `io_toIssueBlock_vfUops_6_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2004 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2051` | O/33 | Generated | `io_toIssueBlock_vfUops_6_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2005 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2052` | O/12 | Generated | `io_toIssueBlock_vfUops_6_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2006 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2053` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2007 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2054` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2008 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2055` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2009 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2056` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2010 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2057` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2011 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2058` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2012 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2059` | O/4 | Generated | `io_toIssueBlock_vfUops_6_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2013 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2060` | O/32 | Generated | `io_toIssueBlock_vfUops_6_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2014 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2061` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2015 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2062` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2016 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2063` | O/3 | Generated | `io_toIssueBlock_vfUops_6_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2017 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2064` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2018 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2065` | O/3 | Generated | `io_toIssueBlock_vfUops_6_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2019 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2066` | O/8 | Generated | `io_toIssueBlock_vfUops_6_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2020 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2067` | O/8 | Generated | `io_toIssueBlock_vfUops_6_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2021 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2068` | O/8 | Generated | `io_toIssueBlock_vfUops_6_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2022 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2069` | O/5 | Generated | `io_toIssueBlock_vfUops_6_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2023 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2070` | O/8 | Generated | `io_toIssueBlock_vfUops_6_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2024 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2071` | O/5 | Generated | `io_toIssueBlock_vfUops_6_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2025 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2072` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2026 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2073` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2027 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2074` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2028 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2075` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2029 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2076` | O/3 | Generated | `io_toIssueBlock_vfUops_6_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2030 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2077` | O/3 | Generated | `io_toIssueBlock_vfUops_6_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2031 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2078` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2032 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2079` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2033 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2080` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2034 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2081` | O/3 | Generated | `io_toIssueBlock_vfUops_6_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2035 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2082` | O/3 | Generated | `io_toIssueBlock_vfUops_6_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2036 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2083` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2037 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2084` | O/9 | Generated | `io_toIssueBlock_vfUops_6_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2038 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2085` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2039 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2086` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2040 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2087` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2041 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2088` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2042 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2089` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2043 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2090` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2044 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2091` | O/1 | Generated | `io_toIssueBlock_vfUops_6_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2045 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2092` | O/6 | Generated | `io_toIssueBlock_vfUops_6_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2046 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2093` | O/1 | Generated | `io_toIssueBlock_vfUops_7_valid` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2047 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2094` | O/4 | Generated | `io_toIssueBlock_vfUops_7_bits_srcType_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2048 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2095` | O/4 | Generated | `io_toIssueBlock_vfUops_7_bits_srcType_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2049 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2096` | O/4 | Generated | `io_toIssueBlock_vfUops_7_bits_srcType_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2050 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2097` | O/33 | Generated | `io_toIssueBlock_vfUops_7_bits_fuType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2051 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2098` | O/12 | Generated | `io_toIssueBlock_vfUops_7_bits_fuOpType` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2052 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2099` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_src12Rev` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2053 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2100` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_rfWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2054 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2101` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_fpWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2055 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2102` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_vecWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2056 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2103` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_v0Wen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2057 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2104` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_vlWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2058 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2105` | O/4 | Generated | `io_toIssueBlock_vfUops_7_bits_selImm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2059 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2106` | O/32 | Generated | `io_toIssueBlock_vfUops_7_bits_imm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2060 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2107` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_fflagsWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2061 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2108` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_vxsatWen` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2062 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2109` | O/3 | Generated | `io_toIssueBlock_vfUops_7_bits_uopIdx` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2063 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2110` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_lastUop` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2064 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2111` | O/3 | Generated | `io_toIssueBlock_vfUops_7_bits_latency` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2065 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2112` | O/8 | Generated | `io_toIssueBlock_vfUops_7_bits_psrc_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2066 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2113` | O/8 | Generated | `io_toIssueBlock_vfUops_7_bits_psrc_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2067 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2114` | O/8 | Generated | `io_toIssueBlock_vfUops_7_bits_psrc_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2068 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2115` | O/5 | Generated | `io_toIssueBlock_vfUops_7_bits_psrcVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2069 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2116` | O/8 | Generated | `io_toIssueBlock_vfUops_7_bits_pdest` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2070 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2117` | O/5 | Generated | `io_toIssueBlock_vfUops_7_bits_pdestVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2071 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2118` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_vm` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2072 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2119` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_vtype_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2073 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2120` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_vtype_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2074 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2121` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_vtype_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2075 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2122` | O/3 | Generated | `io_toIssueBlock_vfUops_7_bits_vtype_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2076 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2123` | O/3 | Generated | `io_toIssueBlock_vfUops_7_bits_vtype_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2077 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2124` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_oldVType_illegal` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2078 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2125` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_oldVType_vma` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2079 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2126` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_oldVType_vta` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2080 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2127` | O/3 | Generated | `io_toIssueBlock_vfUops_7_bits_oldVType_vsew` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2081 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2128` | O/3 | Generated | `io_toIssueBlock_vfUops_7_bits_oldVType_vlmul` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2082 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2129` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_robIdx_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2083 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2130` | O/9 | Generated | `io_toIssueBlock_vfUops_7_bits_robIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2084 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2131` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_srcState_0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2085 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2132` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_srcState_1` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2086 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2133` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_srcState_2` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2087 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2134` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_srcStateV0` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2088 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2135` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_srcStateVl` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2089 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2136` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_sqIdx_first_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2090 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2137` | O/1 | Generated | `io_toIssueBlock_vfUops_7_bits_sqIdx_second_flag` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2091 | 发射队列 | toIssueBlock | `outputs/evidence/CtrlBlock.sv:2138` | O/6 | Generated | `io_toIssueBlock_vfUops_7_bits_sqIdx_value` | 微操作以各通道 ready 与 valid 同时有效接受；flush 是独立通知 | E-RTL-PORTS |
| IO-2092 | 访存队列反馈 | fromMemToLsqEnqCtrl | `outputs/evidence/CtrlBlock.sv:2139` | I/1 | Generated | `io_fromMemToLsqEnqCtrl_sqDeq_valid` | 分别解释 LQ/SQ 出队、恢复指针和 stall | E-RTL-PORTS |
| IO-2093 | 访存队列反馈 | fromMemToLsqEnqCtrl | `outputs/evidence/CtrlBlock.sv:2140` | I/2 | Generated | `io_fromMemToLsqEnqCtrl_sqDeq_bits` | 分别解释 LQ/SQ 出队、恢复指针和 stall | E-RTL-PORTS |
| IO-2094 | 访存队列反馈 | fromMemToLsqEnqCtrl | `outputs/evidence/CtrlBlock.sv:2141` | I/1 | Generated | `io_fromMemToLsqEnqCtrl_lqDeq_valid` | 分别解释 LQ/SQ 出队、恢复指针和 stall | E-RTL-PORTS |
| IO-2095 | 访存队列反馈 | fromMemToLsqEnqCtrl | `outputs/evidence/CtrlBlock.sv:2142` | I/4 | Generated | `io_fromMemToLsqEnqCtrl_lqDeq_bits` | 分别解释 LQ/SQ 出队、恢复指针和 stall | E-RTL-PORTS |
| IO-2096 | 访存队列反馈 | fromMemToLsqEnqCtrl | `outputs/evidence/CtrlBlock.sv:2143` | I/1 | Generated | `io_fromMemToLsqEnqCtrl_lqRedirectPtr_valid` | 分别解释 LQ/SQ 出队、恢复指针和 stall | E-RTL-PORTS |
| IO-2097 | 访存队列反馈 | fromMemToLsqEnqCtrl | `outputs/evidence/CtrlBlock.sv:2144` | I/1 | Generated | `io_fromMemToLsqEnqCtrl_lqRedirectPtr_bits_flag` | 分别解释 LQ/SQ 出队、恢复指针和 stall | E-RTL-PORTS |
| IO-2098 | 访存队列反馈 | fromMemToLsqEnqCtrl | `outputs/evidence/CtrlBlock.sv:2145` | I/7 | Generated | `io_fromMemToLsqEnqCtrl_lqRedirectPtr_bits_value` | 分别解释 LQ/SQ 出队、恢复指针和 stall | E-RTL-PORTS |
| IO-2099 | 访存队列反馈 | fromMemToLsqEnqCtrl | `outputs/evidence/CtrlBlock.sv:2146` | I/1 | Generated | `io_fromMemToLsqEnqCtrl_sqRedirectPtr_valid` | 分别解释 LQ/SQ 出队、恢复指针和 stall | E-RTL-PORTS |
| IO-2100 | 访存队列反馈 | fromMemToLsqEnqCtrl | `outputs/evidence/CtrlBlock.sv:2147` | I/1 | Generated | `io_fromMemToLsqEnqCtrl_sqRedirectPtr_bits_first_flag` | 分别解释 LQ/SQ 出队、恢复指针和 stall | E-RTL-PORTS |
| IO-2101 | 访存队列反馈 | fromMemToLsqEnqCtrl | `outputs/evidence/CtrlBlock.sv:2148` | I/1 | Generated | `io_fromMemToLsqEnqCtrl_sqRedirectPtr_bits_second_flag` | 分别解释 LQ/SQ 出队、恢复指针和 stall | E-RTL-PORTS |
| IO-2102 | 访存队列反馈 | fromMemToLsqEnqCtrl | `outputs/evidence/CtrlBlock.sv:2149` | I/6 | Generated | `io_fromMemToLsqEnqCtrl_sqRedirectPtr_bits_value` | 分别解释 LQ/SQ 出队、恢复指针和 stall | E-RTL-PORTS |
| IO-2103 | 访存队列反馈 | fromMemToLsqEnqCtrl | `outputs/evidence/CtrlBlock.sv:2150` | I/1 | Generated | `io_fromMemToLsqEnqCtrl_lqRecoverStall` | 分别解释 LQ/SQ 出队、恢复指针和 stall | E-RTL-PORTS |
| IO-2104 | 访存队列反馈 | fromMemToLsqEnqCtrl | `outputs/evidence/CtrlBlock.sv:2151` | I/1 | Generated | `io_fromMemToLsqEnqCtrl_sqRecoverStall` | 分别解释 LQ/SQ 出队、恢复指针和 stall | E-RTL-PORTS |
| IO-2105 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2152` | O/2 | Generated | `io_toMem_lsqEnqIO_needAlloc_0` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2106 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2153` | O/2 | Generated | `io_toMem_lsqEnqIO_needAlloc_1` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2107 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2154` | O/2 | Generated | `io_toMem_lsqEnqIO_needAlloc_2` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2108 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2155` | O/2 | Generated | `io_toMem_lsqEnqIO_needAlloc_3` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2109 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2156` | O/2 | Generated | `io_toMem_lsqEnqIO_needAlloc_4` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2110 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2157` | O/2 | Generated | `io_toMem_lsqEnqIO_needAlloc_5` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2111 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2158` | O/2 | Generated | `io_toMem_lsqEnqIO_needAlloc_6` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2112 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2159` | O/2 | Generated | `io_toMem_lsqEnqIO_needAlloc_7` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2113 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2160` | O/1 | Generated | `io_toMem_lsqEnqIO_req_0_valid` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2114 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2161` | O/1 | Generated | `io_toMem_lsqEnqIO_req_0_bits_uop_robIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2115 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2162` | O/9 | Generated | `io_toMem_lsqEnqIO_req_0_bits_uop_robIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2116 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2163` | O/5 | Generated | `io_toMem_lsqEnqIO_req_0_bits_uop_numLsElem` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2117 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2164` | O/1 | Generated | `io_toMem_lsqEnqIO_req_0_bits_reqEndPtr_sqIdx_first_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2118 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2165` | O/1 | Generated | `io_toMem_lsqEnqIO_req_0_bits_reqEndPtr_sqIdx_second_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2119 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2166` | O/6 | Generated | `io_toMem_lsqEnqIO_req_0_bits_reqEndPtr_sqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2120 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2167` | O/1 | Generated | `io_toMem_lsqEnqIO_req_0_bits_reqStartPtr_lqIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2121 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2168` | O/7 | Generated | `io_toMem_lsqEnqIO_req_0_bits_reqStartPtr_lqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2122 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2169` | O/1 | Generated | `io_toMem_lsqEnqIO_req_1_valid` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2123 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2170` | O/1 | Generated | `io_toMem_lsqEnqIO_req_1_bits_uop_robIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2124 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2171` | O/9 | Generated | `io_toMem_lsqEnqIO_req_1_bits_uop_robIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2125 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2172` | O/5 | Generated | `io_toMem_lsqEnqIO_req_1_bits_uop_numLsElem` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2126 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2173` | O/1 | Generated | `io_toMem_lsqEnqIO_req_1_bits_reqEndPtr_sqIdx_first_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2127 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2174` | O/1 | Generated | `io_toMem_lsqEnqIO_req_1_bits_reqEndPtr_sqIdx_second_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2128 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2175` | O/6 | Generated | `io_toMem_lsqEnqIO_req_1_bits_reqEndPtr_sqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2129 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2176` | O/1 | Generated | `io_toMem_lsqEnqIO_req_1_bits_reqStartPtr_lqIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2130 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2177` | O/7 | Generated | `io_toMem_lsqEnqIO_req_1_bits_reqStartPtr_lqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2131 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2178` | O/1 | Generated | `io_toMem_lsqEnqIO_req_2_valid` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2132 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2179` | O/1 | Generated | `io_toMem_lsqEnqIO_req_2_bits_uop_robIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2133 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2180` | O/9 | Generated | `io_toMem_lsqEnqIO_req_2_bits_uop_robIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2134 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2181` | O/5 | Generated | `io_toMem_lsqEnqIO_req_2_bits_uop_numLsElem` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2135 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2182` | O/1 | Generated | `io_toMem_lsqEnqIO_req_2_bits_reqEndPtr_sqIdx_first_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2136 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2183` | O/1 | Generated | `io_toMem_lsqEnqIO_req_2_bits_reqEndPtr_sqIdx_second_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2137 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2184` | O/6 | Generated | `io_toMem_lsqEnqIO_req_2_bits_reqEndPtr_sqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2138 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2185` | O/1 | Generated | `io_toMem_lsqEnqIO_req_2_bits_reqStartPtr_lqIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2139 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2186` | O/7 | Generated | `io_toMem_lsqEnqIO_req_2_bits_reqStartPtr_lqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2140 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2187` | O/1 | Generated | `io_toMem_lsqEnqIO_req_3_valid` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2141 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2188` | O/1 | Generated | `io_toMem_lsqEnqIO_req_3_bits_uop_robIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2142 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2189` | O/9 | Generated | `io_toMem_lsqEnqIO_req_3_bits_uop_robIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2143 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2190` | O/5 | Generated | `io_toMem_lsqEnqIO_req_3_bits_uop_numLsElem` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2144 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2191` | O/1 | Generated | `io_toMem_lsqEnqIO_req_3_bits_reqEndPtr_sqIdx_first_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2145 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2192` | O/1 | Generated | `io_toMem_lsqEnqIO_req_3_bits_reqEndPtr_sqIdx_second_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2146 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2193` | O/6 | Generated | `io_toMem_lsqEnqIO_req_3_bits_reqEndPtr_sqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2147 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2194` | O/1 | Generated | `io_toMem_lsqEnqIO_req_3_bits_reqStartPtr_lqIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2148 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2195` | O/7 | Generated | `io_toMem_lsqEnqIO_req_3_bits_reqStartPtr_lqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2149 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2196` | O/1 | Generated | `io_toMem_lsqEnqIO_req_4_valid` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2150 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2197` | O/1 | Generated | `io_toMem_lsqEnqIO_req_4_bits_uop_robIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2151 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2198` | O/9 | Generated | `io_toMem_lsqEnqIO_req_4_bits_uop_robIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2152 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2199` | O/5 | Generated | `io_toMem_lsqEnqIO_req_4_bits_uop_numLsElem` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2153 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2200` | O/1 | Generated | `io_toMem_lsqEnqIO_req_4_bits_reqEndPtr_sqIdx_first_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2154 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2201` | O/1 | Generated | `io_toMem_lsqEnqIO_req_4_bits_reqEndPtr_sqIdx_second_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2155 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2202` | O/6 | Generated | `io_toMem_lsqEnqIO_req_4_bits_reqEndPtr_sqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2156 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2203` | O/1 | Generated | `io_toMem_lsqEnqIO_req_4_bits_reqStartPtr_lqIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2157 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2204` | O/7 | Generated | `io_toMem_lsqEnqIO_req_4_bits_reqStartPtr_lqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2158 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2205` | O/1 | Generated | `io_toMem_lsqEnqIO_req_5_valid` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2159 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2206` | O/1 | Generated | `io_toMem_lsqEnqIO_req_5_bits_uop_robIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2160 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2207` | O/9 | Generated | `io_toMem_lsqEnqIO_req_5_bits_uop_robIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2161 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2208` | O/5 | Generated | `io_toMem_lsqEnqIO_req_5_bits_uop_numLsElem` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2162 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2209` | O/1 | Generated | `io_toMem_lsqEnqIO_req_5_bits_reqEndPtr_sqIdx_first_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2163 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2210` | O/1 | Generated | `io_toMem_lsqEnqIO_req_5_bits_reqEndPtr_sqIdx_second_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2164 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2211` | O/6 | Generated | `io_toMem_lsqEnqIO_req_5_bits_reqEndPtr_sqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2165 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2212` | O/1 | Generated | `io_toMem_lsqEnqIO_req_5_bits_reqStartPtr_lqIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2166 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2213` | O/7 | Generated | `io_toMem_lsqEnqIO_req_5_bits_reqStartPtr_lqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2167 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2214` | O/1 | Generated | `io_toMem_lsqEnqIO_req_6_valid` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2168 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2215` | O/1 | Generated | `io_toMem_lsqEnqIO_req_6_bits_uop_robIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2169 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2216` | O/9 | Generated | `io_toMem_lsqEnqIO_req_6_bits_uop_robIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2170 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2217` | O/5 | Generated | `io_toMem_lsqEnqIO_req_6_bits_uop_numLsElem` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2171 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2218` | O/1 | Generated | `io_toMem_lsqEnqIO_req_6_bits_reqEndPtr_sqIdx_first_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2172 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2219` | O/1 | Generated | `io_toMem_lsqEnqIO_req_6_bits_reqEndPtr_sqIdx_second_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2173 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2220` | O/6 | Generated | `io_toMem_lsqEnqIO_req_6_bits_reqEndPtr_sqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2174 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2221` | O/1 | Generated | `io_toMem_lsqEnqIO_req_6_bits_reqStartPtr_lqIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2175 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2222` | O/7 | Generated | `io_toMem_lsqEnqIO_req_6_bits_reqStartPtr_lqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2176 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2223` | O/1 | Generated | `io_toMem_lsqEnqIO_req_7_valid` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2177 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2224` | O/1 | Generated | `io_toMem_lsqEnqIO_req_7_bits_uop_robIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2178 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2225` | O/9 | Generated | `io_toMem_lsqEnqIO_req_7_bits_uop_robIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2179 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2226` | O/5 | Generated | `io_toMem_lsqEnqIO_req_7_bits_uop_numLsElem` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2180 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2227` | O/1 | Generated | `io_toMem_lsqEnqIO_req_7_bits_reqEndPtr_sqIdx_first_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2181 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2228` | O/1 | Generated | `io_toMem_lsqEnqIO_req_7_bits_reqEndPtr_sqIdx_second_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2182 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2229` | O/6 | Generated | `io_toMem_lsqEnqIO_req_7_bits_reqEndPtr_sqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2183 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2230` | O/1 | Generated | `io_toMem_lsqEnqIO_req_7_bits_reqStartPtr_lqIdx_flag` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2184 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2231` | O/7 | Generated | `io_toMem_lsqEnqIO_req_7_bits_reqStartPtr_lqIdx_value` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2185 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2232` | O/1 | Generated | `io_toMem_wfi_wfiReq` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2186 | 访存控制 | toMem | `outputs/evidence/CtrlBlock.sv:2233` | I/1 | Generated | `io_toMem_wfi_wfiSafe` | 分配、WFI 与实际访存返回是不同事件 | E-RTL-PORTS |
| IO-2187 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2234` | I/1 | Generated | `io_toDispatch_wakeUpInt_8_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2188 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2235` | I/1 | Generated | `io_toDispatch_wakeUpInt_8_bits_rfWen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2189 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2236` | I/1 | Generated | `io_toDispatch_wakeUpInt_8_bits_fpWen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2190 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2237` | I/8 | Generated | `io_toDispatch_wakeUpInt_8_bits_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2191 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2238` | I/6 | Generated | `io_toDispatch_wakeUpInt_8_bits_rcDest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2192 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2239` | I/1 | Generated | `io_toDispatch_wakeUpInt_7_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2193 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2240` | I/1 | Generated | `io_toDispatch_wakeUpInt_7_bits_rfWen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2194 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2241` | I/1 | Generated | `io_toDispatch_wakeUpInt_7_bits_fpWen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2195 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2242` | I/8 | Generated | `io_toDispatch_wakeUpInt_7_bits_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2196 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2243` | I/6 | Generated | `io_toDispatch_wakeUpInt_7_bits_rcDest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2197 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2244` | I/1 | Generated | `io_toDispatch_wakeUpInt_6_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2198 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2245` | I/1 | Generated | `io_toDispatch_wakeUpInt_6_bits_rfWen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2199 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2246` | I/1 | Generated | `io_toDispatch_wakeUpInt_6_bits_fpWen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2200 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2247` | I/8 | Generated | `io_toDispatch_wakeUpInt_6_bits_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2201 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2248` | I/6 | Generated | `io_toDispatch_wakeUpInt_6_bits_rcDest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2202 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2249` | I/1 | Generated | `io_toDispatch_wakeUpInt_5_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2203 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2250` | I/1 | Generated | `io_toDispatch_wakeUpInt_5_bits_rfWen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2204 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2251` | I/8 | Generated | `io_toDispatch_wakeUpInt_5_bits_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2205 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2252` | I/2 | Generated | `io_toDispatch_wakeUpInt_5_bits_loadDependency_0` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2206 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2253` | I/2 | Generated | `io_toDispatch_wakeUpInt_5_bits_loadDependency_1` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2207 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2254` | I/2 | Generated | `io_toDispatch_wakeUpInt_5_bits_loadDependency_2` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2208 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2255` | I/1 | Generated | `io_toDispatch_wakeUpInt_5_bits_is0Lat` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2209 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2256` | I/6 | Generated | `io_toDispatch_wakeUpInt_5_bits_rcDest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2210 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2257` | I/1 | Generated | `io_toDispatch_wakeUpInt_4_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2211 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2258` | I/1 | Generated | `io_toDispatch_wakeUpInt_4_bits_rfWen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2212 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2259` | I/8 | Generated | `io_toDispatch_wakeUpInt_4_bits_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2213 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2260` | I/2 | Generated | `io_toDispatch_wakeUpInt_4_bits_loadDependency_0` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2214 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2261` | I/2 | Generated | `io_toDispatch_wakeUpInt_4_bits_loadDependency_1` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2215 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2262` | I/2 | Generated | `io_toDispatch_wakeUpInt_4_bits_loadDependency_2` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2216 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2263` | I/1 | Generated | `io_toDispatch_wakeUpInt_4_bits_is0Lat` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2217 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2264` | I/6 | Generated | `io_toDispatch_wakeUpInt_4_bits_rcDest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2218 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2265` | I/1 | Generated | `io_toDispatch_wakeUpInt_3_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2219 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2266` | I/1 | Generated | `io_toDispatch_wakeUpInt_3_bits_rfWen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2220 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2267` | I/8 | Generated | `io_toDispatch_wakeUpInt_3_bits_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2221 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2268` | I/2 | Generated | `io_toDispatch_wakeUpInt_3_bits_loadDependency_0` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2222 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2269` | I/2 | Generated | `io_toDispatch_wakeUpInt_3_bits_loadDependency_1` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2223 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2270` | I/2 | Generated | `io_toDispatch_wakeUpInt_3_bits_loadDependency_2` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2224 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2271` | I/1 | Generated | `io_toDispatch_wakeUpInt_3_bits_is0Lat` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2225 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2272` | I/6 | Generated | `io_toDispatch_wakeUpInt_3_bits_rcDest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2226 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2273` | I/1 | Generated | `io_toDispatch_wakeUpInt_2_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2227 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2274` | I/1 | Generated | `io_toDispatch_wakeUpInt_2_bits_rfWen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2228 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2275` | I/8 | Generated | `io_toDispatch_wakeUpInt_2_bits_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2229 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2276` | I/2 | Generated | `io_toDispatch_wakeUpInt_2_bits_loadDependency_0` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2230 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2277` | I/2 | Generated | `io_toDispatch_wakeUpInt_2_bits_loadDependency_1` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2231 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2278` | I/2 | Generated | `io_toDispatch_wakeUpInt_2_bits_loadDependency_2` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2232 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2279` | I/1 | Generated | `io_toDispatch_wakeUpInt_2_bits_is0Lat` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2233 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2280` | I/6 | Generated | `io_toDispatch_wakeUpInt_2_bits_rcDest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2234 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2281` | I/1 | Generated | `io_toDispatch_wakeUpInt_1_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2235 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2282` | I/1 | Generated | `io_toDispatch_wakeUpInt_1_bits_rfWen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2236 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2283` | I/8 | Generated | `io_toDispatch_wakeUpInt_1_bits_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2237 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2284` | I/2 | Generated | `io_toDispatch_wakeUpInt_1_bits_loadDependency_0` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2238 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2285` | I/2 | Generated | `io_toDispatch_wakeUpInt_1_bits_loadDependency_1` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2239 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2286` | I/2 | Generated | `io_toDispatch_wakeUpInt_1_bits_loadDependency_2` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2240 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2287` | I/1 | Generated | `io_toDispatch_wakeUpInt_1_bits_is0Lat` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2241 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2288` | I/6 | Generated | `io_toDispatch_wakeUpInt_1_bits_rcDest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2242 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2289` | I/1 | Generated | `io_toDispatch_wakeUpInt_0_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2243 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2290` | I/1 | Generated | `io_toDispatch_wakeUpInt_0_bits_rfWen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2244 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2291` | I/8 | Generated | `io_toDispatch_wakeUpInt_0_bits_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2245 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2292` | I/2 | Generated | `io_toDispatch_wakeUpInt_0_bits_loadDependency_0` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2246 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2293` | I/2 | Generated | `io_toDispatch_wakeUpInt_0_bits_loadDependency_1` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2247 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2294` | I/2 | Generated | `io_toDispatch_wakeUpInt_0_bits_loadDependency_2` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2248 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2295` | I/1 | Generated | `io_toDispatch_wakeUpInt_0_bits_is0Lat` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2249 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2296` | I/6 | Generated | `io_toDispatch_wakeUpInt_0_bits_rcDest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2250 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2297` | I/1 | Generated | `io_toDispatch_wakeUpFp_0_wen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2251 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2298` | I/8 | Generated | `io_toDispatch_wakeUpFp_0_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2252 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2299` | I/2 | Generated | `io_toDispatch_wakeUpFp_0_loadDependency_0` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2253 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2300` | I/2 | Generated | `io_toDispatch_wakeUpFp_0_loadDependency_1` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2254 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2301` | I/2 | Generated | `io_toDispatch_wakeUpFp_0_loadDependency_2` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2255 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2302` | I/1 | Generated | `io_toDispatch_wakeUpFp_1_wen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2256 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2303` | I/8 | Generated | `io_toDispatch_wakeUpFp_1_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2257 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2304` | I/2 | Generated | `io_toDispatch_wakeUpFp_1_loadDependency_0` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2258 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2305` | I/2 | Generated | `io_toDispatch_wakeUpFp_1_loadDependency_1` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2259 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2306` | I/2 | Generated | `io_toDispatch_wakeUpFp_1_loadDependency_2` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2260 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2307` | I/1 | Generated | `io_toDispatch_wakeUpFp_2_wen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2261 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2308` | I/8 | Generated | `io_toDispatch_wakeUpFp_2_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2262 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2309` | I/2 | Generated | `io_toDispatch_wakeUpFp_2_loadDependency_0` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2263 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2310` | I/2 | Generated | `io_toDispatch_wakeUpFp_2_loadDependency_1` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2264 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2311` | I/2 | Generated | `io_toDispatch_wakeUpFp_2_loadDependency_2` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2265 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2312` | I/1 | Generated | `io_toDispatch_wakeUpFp_3_wen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2266 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2313` | I/8 | Generated | `io_toDispatch_wakeUpFp_3_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2267 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2314` | I/2 | Generated | `io_toDispatch_wakeUpFp_3_loadDependency_0` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2268 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2315` | I/2 | Generated | `io_toDispatch_wakeUpFp_3_loadDependency_1` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2269 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2316` | I/2 | Generated | `io_toDispatch_wakeUpFp_3_loadDependency_2` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2270 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2317` | I/1 | Generated | `io_toDispatch_wakeUpVec_0_wen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2271 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2318` | I/7 | Generated | `io_toDispatch_wakeUpVec_0_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2272 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2319` | I/1 | Generated | `io_toDispatch_wakeUpVec_1_wen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2273 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2320` | I/7 | Generated | `io_toDispatch_wakeUpVec_1_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2274 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2321` | I/1 | Generated | `io_toDispatch_wakeUpVec_2_wen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2275 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2322` | I/7 | Generated | `io_toDispatch_wakeUpVec_2_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2276 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2323` | I/1 | Generated | `io_toDispatch_wakeUpVec_3_wen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2277 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2324` | I/7 | Generated | `io_toDispatch_wakeUpVec_3_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2278 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2325` | I/1 | Generated | `io_toDispatch_wakeUpVec_4_wen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2279 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2326` | I/7 | Generated | `io_toDispatch_wakeUpVec_4_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2280 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2327` | I/1 | Generated | `io_toDispatch_wakeUpVec_5_wen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2281 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2328` | I/7 | Generated | `io_toDispatch_wakeUpVec_5_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2282 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2329` | I/1 | Generated | `io_toDispatch_wakeUpVec_6_wen` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2283 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2330` | I/7 | Generated | `io_toDispatch_wakeUpVec_6_pdest` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2284 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2331` | I/5 | Generated | `io_toDispatch_IQValidNumVec_0` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2285 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2332` | I/5 | Generated | `io_toDispatch_IQValidNumVec_1` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2286 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2333` | I/5 | Generated | `io_toDispatch_IQValidNumVec_2` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2287 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2334` | I/5 | Generated | `io_toDispatch_IQValidNumVec_3` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2288 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2335` | I/5 | Generated | `io_toDispatch_IQValidNumVec_4` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2289 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2336` | I/5 | Generated | `io_toDispatch_IQValidNumVec_5` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2290 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2337` | I/5 | Generated | `io_toDispatch_IQValidNumVec_6` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2291 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2338` | I/5 | Generated | `io_toDispatch_IQValidNumVec_7` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2292 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2339` | I/5 | Generated | `io_toDispatch_IQValidNumVec_8` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2293 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2340` | I/5 | Generated | `io_toDispatch_IQValidNumVec_9` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2294 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2341` | I/5 | Generated | `io_toDispatch_IQValidNumVec_10` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2295 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2342` | I/5 | Generated | `io_toDispatch_IQValidNumVec_11` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2296 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2343` | I/5 | Generated | `io_toDispatch_IQValidNumVec_12` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2297 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2344` | I/5 | Generated | `io_toDispatch_IQValidNumVec_13` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2298 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2345` | I/5 | Generated | `io_toDispatch_IQValidNumVec_14` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2299 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2346` | I/5 | Generated | `io_toDispatch_IQValidNumVec_15` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2300 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2347` | I/5 | Generated | `io_toDispatch_IQValidNumVec_16` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2301 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2348` | I/5 | Generated | `io_toDispatch_IQValidNumVec_17` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2302 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2349` | I/5 | Generated | `io_toDispatch_IQValidNumVec_18` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2303 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2350` | I/5 | Generated | `io_toDispatch_IQValidNumVec_19` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2304 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2351` | I/5 | Generated | `io_toDispatch_IQValidNumVec_20` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2305 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2352` | I/5 | Generated | `io_toDispatch_IQValidNumVec_21` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2306 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2353` | I/1 | Generated | `io_toDispatch_og0Cancel_0` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2307 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2354` | I/1 | Generated | `io_toDispatch_og0Cancel_2` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2308 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2355` | I/1 | Generated | `io_toDispatch_og0Cancel_4` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2309 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2356` | I/1 | Generated | `io_toDispatch_og0Cancel_6` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2310 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2357` | I/1 | Generated | `io_toDispatch_og0Cancel_7` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2311 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2358` | I/1 | Generated | `io_toDispatch_og0Cancel_8` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2312 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2359` | I/1 | Generated | `io_toDispatch_ldCancel_0_ld2Cancel` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2313 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2360` | I/1 | Generated | `io_toDispatch_ldCancel_1_ld2Cancel` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2314 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2361` | I/1 | Generated | `io_toDispatch_ldCancel_2_ld2Cancel` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2315 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2362` | I/1 | Generated | `io_toDispatch_wbPregsInt_0_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2316 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2363` | I/8 | Generated | `io_toDispatch_wbPregsInt_0_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2317 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2364` | I/1 | Generated | `io_toDispatch_wbPregsInt_1_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2318 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2365` | I/8 | Generated | `io_toDispatch_wbPregsInt_1_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2319 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2366` | I/1 | Generated | `io_toDispatch_wbPregsInt_2_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2320 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2367` | I/8 | Generated | `io_toDispatch_wbPregsInt_2_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2321 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2368` | I/1 | Generated | `io_toDispatch_wbPregsInt_3_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2322 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2369` | I/8 | Generated | `io_toDispatch_wbPregsInt_3_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2323 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2370` | I/1 | Generated | `io_toDispatch_wbPregsInt_4_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2324 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2371` | I/8 | Generated | `io_toDispatch_wbPregsInt_4_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2325 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2372` | I/1 | Generated | `io_toDispatch_wbPregsInt_5_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2326 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2373` | I/8 | Generated | `io_toDispatch_wbPregsInt_5_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2327 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2374` | I/1 | Generated | `io_toDispatch_wbPregsInt_6_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2328 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2375` | I/8 | Generated | `io_toDispatch_wbPregsInt_6_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2329 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2376` | I/1 | Generated | `io_toDispatch_wbPregsInt_7_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2330 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2377` | I/8 | Generated | `io_toDispatch_wbPregsInt_7_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2331 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2378` | I/1 | Generated | `io_toDispatch_wbPregsInt_8_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2332 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2379` | I/8 | Generated | `io_toDispatch_wbPregsInt_8_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2333 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2380` | I/1 | Generated | `io_toDispatch_wbPregsFp_0_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2334 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2381` | I/8 | Generated | `io_toDispatch_wbPregsFp_0_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2335 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2382` | I/1 | Generated | `io_toDispatch_wbPregsFp_1_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2336 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2383` | I/8 | Generated | `io_toDispatch_wbPregsFp_1_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2337 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2384` | I/1 | Generated | `io_toDispatch_wbPregsFp_2_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2338 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2385` | I/8 | Generated | `io_toDispatch_wbPregsFp_2_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2339 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2386` | I/1 | Generated | `io_toDispatch_wbPregsFp_3_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2340 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2387` | I/8 | Generated | `io_toDispatch_wbPregsFp_3_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2341 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2388` | I/1 | Generated | `io_toDispatch_wbPregsFp_4_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2342 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2389` | I/8 | Generated | `io_toDispatch_wbPregsFp_4_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2343 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2390` | I/1 | Generated | `io_toDispatch_wbPregsFp_5_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2344 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2391` | I/8 | Generated | `io_toDispatch_wbPregsFp_5_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2345 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2392` | I/1 | Generated | `io_toDispatch_wbPregsFp_6_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2346 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2393` | I/8 | Generated | `io_toDispatch_wbPregsFp_6_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2347 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2394` | I/1 | Generated | `io_toDispatch_wbPregsV0_0_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2348 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2395` | I/8 | Generated | `io_toDispatch_wbPregsV0_0_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2349 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2396` | I/1 | Generated | `io_toDispatch_wbPregsV0_1_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2350 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2397` | I/8 | Generated | `io_toDispatch_wbPregsV0_1_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2351 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2398` | I/1 | Generated | `io_toDispatch_wbPregsV0_2_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2352 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2399` | I/8 | Generated | `io_toDispatch_wbPregsV0_2_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2353 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2400` | I/1 | Generated | `io_toDispatch_wbPregsV0_3_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2354 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2401` | I/8 | Generated | `io_toDispatch_wbPregsV0_3_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2355 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2402` | I/1 | Generated | `io_toDispatch_wbPregsV0_4_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2356 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2403` | I/8 | Generated | `io_toDispatch_wbPregsV0_4_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2357 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2404` | I/1 | Generated | `io_toDispatch_wbPregsV0_5_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2358 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2405` | I/8 | Generated | `io_toDispatch_wbPregsV0_5_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2359 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2406` | I/1 | Generated | `io_toDispatch_wbPregsV0_6_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2360 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2407` | I/8 | Generated | `io_toDispatch_wbPregsV0_6_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2361 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2408` | I/1 | Generated | `io_toDispatch_wbPregsVl_0_valid` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2362 | 派发反馈 | toDispatch | `outputs/evidence/CtrlBlock.sv:2409` | I/8 | Generated | `io_toDispatch_wbPregsVl_0_bits` | 占用、唤醒与取消属于不同反馈，不代表 ROB 提交 | E-RTL-PORTS |
| IO-2363 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2410` | I/1 | Generated | `io_toDataPath_pcToDataPathIO_fromDataPathValid_0` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2364 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2411` | I/1 | Generated | `io_toDataPath_pcToDataPathIO_fromDataPathValid_1` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2365 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2412` | I/1 | Generated | `io_toDataPath_pcToDataPathIO_fromDataPathValid_2` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2366 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2413` | I/1 | Generated | `io_toDataPath_pcToDataPathIO_fromDataPathValid_3` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2367 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2414` | I/1 | Generated | `io_toDataPath_pcToDataPathIO_fromDataPathValid_4` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2368 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2415` | I/1 | Generated | `io_toDataPath_pcToDataPathIO_fromDataPathValid_5` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2369 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2416` | I/1 | Generated | `io_toDataPath_pcToDataPathIO_fromDataPathValid_6` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2370 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2417` | I/6 | Generated | `io_toDataPath_pcToDataPathIO_fromDataPathFtqPtr_0_value` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2371 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2418` | I/6 | Generated | `io_toDataPath_pcToDataPathIO_fromDataPathFtqPtr_1_value` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2372 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2419` | I/6 | Generated | `io_toDataPath_pcToDataPathIO_fromDataPathFtqPtr_2_value` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2373 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2420` | I/6 | Generated | `io_toDataPath_pcToDataPathIO_fromDataPathFtqPtr_3_value` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2374 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2421` | I/6 | Generated | `io_toDataPath_pcToDataPathIO_fromDataPathFtqPtr_4_value` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2375 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2422` | I/6 | Generated | `io_toDataPath_pcToDataPathIO_fromDataPathFtqPtr_5_value` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2376 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2423` | I/6 | Generated | `io_toDataPath_pcToDataPathIO_fromDataPathFtqPtr_6_value` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2377 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2424` | O/50 | Generated | `io_toDataPath_pcToDataPathIO_toDataPathTargetPC_0` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2378 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2425` | O/50 | Generated | `io_toDataPath_pcToDataPathIO_toDataPathTargetPC_1` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2379 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2426` | O/50 | Generated | `io_toDataPath_pcToDataPathIO_toDataPathTargetPC_2` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2380 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2427` | O/50 | Generated | `io_toDataPath_pcToDataPathIO_toDataPathPC_0` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2381 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2428` | O/50 | Generated | `io_toDataPath_pcToDataPathIO_toDataPathPC_1` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2382 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2429` | O/50 | Generated | `io_toDataPath_pcToDataPathIO_toDataPathPC_2` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2383 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2430` | O/50 | Generated | `io_toDataPath_pcToDataPathIO_toDataPathPC_3` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2384 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2431` | O/50 | Generated | `io_toDataPath_pcToDataPathIO_toDataPathPC_4` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2385 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2432` | O/50 | Generated | `io_toDataPath_pcToDataPathIO_toDataPathPC_5` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2386 | 数据通路冲刷 | toDataPath | `outputs/evidence/CtrlBlock.sv:2433` | O/50 | Generated | `io_toDataPath_pcToDataPathIO_toDataPathPC_6` | 采用再寄存的重定向，不与发射侧强制对齐 | E-RTL-PORTS |
| IO-2387 | CSR 反馈 | toCSR | `outputs/evidence/CtrlBlock.sv:2434` | O/1 | Generated | `io_toCSR_trapInstInfo_valid` | 按 trapInstInfo 的有效限定解释指令信息 | E-RTL-PORTS |
| IO-2388 | CSR 反馈 | toCSR | `outputs/evidence/CtrlBlock.sv:2435` | O/32 | Generated | `io_toCSR_trapInstInfo_bits_instr` | 按 trapInstInfo 的有效限定解释指令信息 | E-RTL-PORTS |
| IO-2389 | CSR 反馈 | toCSR | `outputs/evidence/CtrlBlock.sv:2436` | O/1 | Generated | `io_toCSR_trapInstInfo_bits_ftqPtr_flag` | 按 trapInstInfo 的有效限定解释指令信息 | E-RTL-PORTS |
| IO-2390 | CSR 反馈 | toCSR | `outputs/evidence/CtrlBlock.sv:2437` | O/6 | Generated | `io_toCSR_trapInstInfo_bits_ftqPtr_value` | 按 trapInstInfo 的有效限定解释指令信息 | E-RTL-PORTS |
| IO-2391 | CSR 反馈 | toCSR | `outputs/evidence/CtrlBlock.sv:2438` | O/5 | Generated | `io_toCSR_trapInstInfo_bits_ftqOffset` | 按 trapInstInfo 的有效限定解释指令信息 | E-RTL-PORTS |
| IO-2392 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2439` | I/1 | Generated | `io_fromWB_wbData_28_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2393 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2440` | I/1 | Generated | `io_fromWB_wbData_28_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2394 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2441` | I/9 | Generated | `io_fromWB_wbData_28_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2395 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2442` | I/1 | Generated | `io_fromWB_wbData_27_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2396 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2443` | I/1 | Generated | `io_fromWB_wbData_27_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2397 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2444` | I/9 | Generated | `io_fromWB_wbData_27_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2398 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2445` | I/1 | Generated | `io_fromWB_wbData_26_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2399 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2446` | I/1 | Generated | `io_fromWB_wbData_26_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2400 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2447` | I/9 | Generated | `io_fromWB_wbData_26_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2401 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2448` | I/1 | Generated | `io_fromWB_wbData_26_bits_vxsat` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2402 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2449` | I/1 | Generated | `io_fromWB_wbData_26_bits_exceptionVec_2` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2403 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2450` | I/1 | Generated | `io_fromWB_wbData_25_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2404 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2451` | I/1 | Generated | `io_fromWB_wbData_25_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2405 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2452` | I/9 | Generated | `io_fromWB_wbData_25_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2406 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2453` | I/1 | Generated | `io_fromWB_wbData_25_bits_vxsat` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2407 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2454` | I/1 | Generated | `io_fromWB_wbData_25_bits_exceptionVec_2` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2408 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2455` | I/1 | Generated | `io_fromWB_wbData_24_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2409 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2456` | I/1 | Generated | `io_fromWB_wbData_24_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2410 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2457` | I/9 | Generated | `io_fromWB_wbData_24_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2411 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2458` | I/5 | Generated | `io_fromWB_wbData_24_bits_fflags` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2412 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2459` | I/1 | Generated | `io_fromWB_wbData_24_bits_fflagsWen` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2413 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2460` | I/1 | Generated | `io_fromWB_wbData_24_bits_vxsat` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2414 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2461` | I/1 | Generated | `io_fromWB_wbData_24_bits_exceptionVec_2` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2415 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2462` | I/1 | Generated | `io_fromWB_wbData_23_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2416 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2463` | I/1 | Generated | `io_fromWB_wbData_23_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2417 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2464` | I/9 | Generated | `io_fromWB_wbData_23_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2418 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2465` | I/5 | Generated | `io_fromWB_wbData_23_bits_fflags` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2419 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2466` | I/1 | Generated | `io_fromWB_wbData_23_bits_fflagsWen` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2420 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2467` | I/1 | Generated | `io_fromWB_wbData_23_bits_vxsat` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2421 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2468` | I/1 | Generated | `io_fromWB_wbData_23_bits_exceptionVec_2` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2422 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2469` | I/1 | Generated | `io_fromWB_wbData_22_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2423 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2470` | I/1 | Generated | `io_fromWB_wbData_22_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2424 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2471` | I/9 | Generated | `io_fromWB_wbData_22_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2425 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2472` | I/5 | Generated | `io_fromWB_wbData_22_bits_fflags` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2426 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2473` | I/1 | Generated | `io_fromWB_wbData_22_bits_fflagsWen` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2427 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2474` | I/1 | Generated | `io_fromWB_wbData_21_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2428 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2475` | I/1 | Generated | `io_fromWB_wbData_21_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2429 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2476` | I/9 | Generated | `io_fromWB_wbData_21_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2430 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2477` | I/5 | Generated | `io_fromWB_wbData_21_bits_fflags` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2431 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2478` | I/1 | Generated | `io_fromWB_wbData_21_bits_fflagsWen` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2432 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2479` | I/1 | Generated | `io_fromWB_wbData_20_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2433 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2480` | I/1 | Generated | `io_fromWB_wbData_20_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2434 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2481` | I/9 | Generated | `io_fromWB_wbData_20_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2435 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2482` | I/5 | Generated | `io_fromWB_wbData_20_bits_fflags` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2436 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2483` | I/1 | Generated | `io_fromWB_wbData_20_bits_fflagsWen` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2437 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2484` | I/1 | Generated | `io_fromWB_wbData_19_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2438 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2485` | I/1 | Generated | `io_fromWB_wbData_19_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2439 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2486` | I/9 | Generated | `io_fromWB_wbData_19_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2440 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2487` | I/5 | Generated | `io_fromWB_wbData_19_bits_fflags` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2441 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2488` | I/1 | Generated | `io_fromWB_wbData_19_bits_fflagsWen` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2442 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2489` | I/1 | Generated | `io_fromWB_wbData_18_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2443 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2490` | I/1 | Generated | `io_fromWB_wbData_18_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2444 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2491` | I/9 | Generated | `io_fromWB_wbData_18_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2445 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2492` | I/1 | Generated | `io_fromWB_wbData_17_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2446 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2493` | I/1 | Generated | `io_fromWB_wbData_17_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2447 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2494` | I/9 | Generated | `io_fromWB_wbData_17_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2448 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2495` | I/1 | Generated | `io_fromWB_wbData_16_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2449 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2496` | I/1 | Generated | `io_fromWB_wbData_16_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2450 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2497` | I/9 | Generated | `io_fromWB_wbData_16_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2451 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2498` | I/1 | Generated | `io_fromWB_wbData_16_bits_exceptionVec_23` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2452 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2499` | I/1 | Generated | `io_fromWB_wbData_16_bits_exceptionVec_19` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2453 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2500` | I/1 | Generated | `io_fromWB_wbData_16_bits_exceptionVec_15` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2454 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2501` | I/1 | Generated | `io_fromWB_wbData_16_bits_exceptionVec_7` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2455 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2502` | I/1 | Generated | `io_fromWB_wbData_16_bits_exceptionVec_6` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2456 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2503` | I/1 | Generated | `io_fromWB_wbData_16_bits_exceptionVec_3` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2457 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2504` | I/4 | Generated | `io_fromWB_wbData_16_bits_trigger` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2458 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2505` | I/1 | Generated | `io_fromWB_wbData_16_bits_debug_isMMIO` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2459 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2506` | I/1 | Generated | `io_fromWB_wbData_16_bits_debug_isNCIO` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2460 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2507` | I/1 | Generated | `io_fromWB_wbData_15_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2461 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2508` | I/1 | Generated | `io_fromWB_wbData_15_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2462 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2509` | I/9 | Generated | `io_fromWB_wbData_15_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2463 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2510` | I/1 | Generated | `io_fromWB_wbData_15_bits_exceptionVec_23` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2464 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2511` | I/1 | Generated | `io_fromWB_wbData_15_bits_exceptionVec_19` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2465 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2512` | I/1 | Generated | `io_fromWB_wbData_15_bits_exceptionVec_15` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2466 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2513` | I/1 | Generated | `io_fromWB_wbData_15_bits_exceptionVec_7` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2467 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2514` | I/1 | Generated | `io_fromWB_wbData_15_bits_exceptionVec_6` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2468 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2515` | I/1 | Generated | `io_fromWB_wbData_15_bits_exceptionVec_3` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2469 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2516` | I/4 | Generated | `io_fromWB_wbData_15_bits_trigger` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2470 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2517` | I/1 | Generated | `io_fromWB_wbData_15_bits_debug_isMMIO` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2471 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2518` | I/1 | Generated | `io_fromWB_wbData_15_bits_debug_isNCIO` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2472 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2519` | I/1 | Generated | `io_fromWB_wbData_14_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2473 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2520` | I/1 | Generated | `io_fromWB_wbData_14_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2474 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2521` | I/9 | Generated | `io_fromWB_wbData_14_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2475 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2522` | I/1 | Generated | `io_fromWB_wbData_14_bits_exceptionVec_23` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2476 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2523` | I/1 | Generated | `io_fromWB_wbData_14_bits_exceptionVec_21` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2477 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2524` | I/1 | Generated | `io_fromWB_wbData_14_bits_exceptionVec_19` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2478 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2525` | I/1 | Generated | `io_fromWB_wbData_14_bits_exceptionVec_15` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2479 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2526` | I/1 | Generated | `io_fromWB_wbData_14_bits_exceptionVec_13` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2480 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2527` | I/1 | Generated | `io_fromWB_wbData_14_bits_exceptionVec_7` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2481 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2528` | I/1 | Generated | `io_fromWB_wbData_14_bits_exceptionVec_6` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2482 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2529` | I/1 | Generated | `io_fromWB_wbData_14_bits_exceptionVec_5` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2483 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2530` | I/1 | Generated | `io_fromWB_wbData_14_bits_exceptionVec_4` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2484 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2531` | I/1 | Generated | `io_fromWB_wbData_14_bits_exceptionVec_3` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2485 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2532` | I/1 | Generated | `io_fromWB_wbData_13_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2486 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2533` | I/1 | Generated | `io_fromWB_wbData_13_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2487 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2534` | I/9 | Generated | `io_fromWB_wbData_13_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2488 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2535` | I/1 | Generated | `io_fromWB_wbData_13_bits_exceptionVec_23` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2489 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2536` | I/1 | Generated | `io_fromWB_wbData_13_bits_exceptionVec_21` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2490 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2537` | I/1 | Generated | `io_fromWB_wbData_13_bits_exceptionVec_19` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2491 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2538` | I/1 | Generated | `io_fromWB_wbData_13_bits_exceptionVec_15` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2492 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2539` | I/1 | Generated | `io_fromWB_wbData_13_bits_exceptionVec_13` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2493 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2540` | I/1 | Generated | `io_fromWB_wbData_13_bits_exceptionVec_7` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2494 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2541` | I/1 | Generated | `io_fromWB_wbData_13_bits_exceptionVec_6` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2495 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2542` | I/1 | Generated | `io_fromWB_wbData_13_bits_exceptionVec_5` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2496 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2543` | I/1 | Generated | `io_fromWB_wbData_13_bits_exceptionVec_4` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2497 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2544` | I/1 | Generated | `io_fromWB_wbData_13_bits_exceptionVec_3` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2498 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2545` | I/4 | Generated | `io_fromWB_wbData_13_bits_trigger` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2499 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2546` | I/1 | Generated | `io_fromWB_wbData_13_bits_debug_isMMIO` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2500 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2547` | I/1 | Generated | `io_fromWB_wbData_13_bits_debug_isNCIO` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2501 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2548` | I/1 | Generated | `io_fromWB_wbData_12_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2502 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2549` | I/1 | Generated | `io_fromWB_wbData_12_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2503 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2550` | I/9 | Generated | `io_fromWB_wbData_12_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2504 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2551` | I/1 | Generated | `io_fromWB_wbData_12_bits_exceptionVec_23` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2505 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2552` | I/1 | Generated | `io_fromWB_wbData_12_bits_exceptionVec_21` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2506 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2553` | I/1 | Generated | `io_fromWB_wbData_12_bits_exceptionVec_19` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2507 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2554` | I/1 | Generated | `io_fromWB_wbData_12_bits_exceptionVec_15` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2508 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2555` | I/1 | Generated | `io_fromWB_wbData_12_bits_exceptionVec_13` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2509 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2556` | I/1 | Generated | `io_fromWB_wbData_12_bits_exceptionVec_7` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2510 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2557` | I/1 | Generated | `io_fromWB_wbData_12_bits_exceptionVec_6` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2511 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2558` | I/1 | Generated | `io_fromWB_wbData_12_bits_exceptionVec_5` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2512 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2559` | I/1 | Generated | `io_fromWB_wbData_12_bits_exceptionVec_4` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2513 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2560` | I/1 | Generated | `io_fromWB_wbData_12_bits_exceptionVec_3` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2514 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2561` | I/1 | Generated | `io_fromWB_wbData_11_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2515 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2562` | I/1 | Generated | `io_fromWB_wbData_11_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2516 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2563` | I/9 | Generated | `io_fromWB_wbData_11_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2517 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2564` | I/1 | Generated | `io_fromWB_wbData_11_bits_exceptionVec_23` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2518 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2565` | I/1 | Generated | `io_fromWB_wbData_11_bits_exceptionVec_21` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2519 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2566` | I/1 | Generated | `io_fromWB_wbData_11_bits_exceptionVec_19` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2520 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2567` | I/1 | Generated | `io_fromWB_wbData_11_bits_exceptionVec_15` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2521 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2568` | I/1 | Generated | `io_fromWB_wbData_11_bits_exceptionVec_13` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2522 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2569` | I/1 | Generated | `io_fromWB_wbData_11_bits_exceptionVec_7` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2523 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2570` | I/1 | Generated | `io_fromWB_wbData_11_bits_exceptionVec_6` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2524 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2571` | I/1 | Generated | `io_fromWB_wbData_11_bits_exceptionVec_5` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2525 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2572` | I/1 | Generated | `io_fromWB_wbData_11_bits_exceptionVec_4` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2526 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2573` | I/1 | Generated | `io_fromWB_wbData_11_bits_exceptionVec_3` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2527 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2574` | I/4 | Generated | `io_fromWB_wbData_11_bits_trigger` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2528 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2575` | I/1 | Generated | `io_fromWB_wbData_11_bits_debug_isMMIO` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2529 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2576` | I/1 | Generated | `io_fromWB_wbData_11_bits_debug_isNCIO` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2530 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2577` | I/1 | Generated | `io_fromWB_wbData_10_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2531 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2578` | I/1 | Generated | `io_fromWB_wbData_10_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2532 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2579` | I/9 | Generated | `io_fromWB_wbData_10_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2533 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2580` | I/1 | Generated | `io_fromWB_wbData_10_bits_exceptionVec_23` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2534 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2581` | I/1 | Generated | `io_fromWB_wbData_10_bits_exceptionVec_21` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2535 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2582` | I/1 | Generated | `io_fromWB_wbData_10_bits_exceptionVec_19` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2536 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2583` | I/1 | Generated | `io_fromWB_wbData_10_bits_exceptionVec_15` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2537 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2584` | I/1 | Generated | `io_fromWB_wbData_10_bits_exceptionVec_13` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2538 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2585` | I/1 | Generated | `io_fromWB_wbData_10_bits_exceptionVec_7` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2539 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2586` | I/1 | Generated | `io_fromWB_wbData_10_bits_exceptionVec_6` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2540 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2587` | I/1 | Generated | `io_fromWB_wbData_10_bits_exceptionVec_5` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2541 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2588` | I/1 | Generated | `io_fromWB_wbData_10_bits_exceptionVec_4` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2542 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2589` | I/1 | Generated | `io_fromWB_wbData_10_bits_exceptionVec_3` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2543 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2590` | I/1 | Generated | `io_fromWB_wbData_9_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2544 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2591` | I/1 | Generated | `io_fromWB_wbData_9_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2545 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2592` | I/9 | Generated | `io_fromWB_wbData_9_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2546 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2593` | I/1 | Generated | `io_fromWB_wbData_9_bits_exceptionVec_23` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2547 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2594` | I/1 | Generated | `io_fromWB_wbData_9_bits_exceptionVec_21` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2548 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2595` | I/1 | Generated | `io_fromWB_wbData_9_bits_exceptionVec_19` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2549 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2596` | I/1 | Generated | `io_fromWB_wbData_9_bits_exceptionVec_15` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2550 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2597` | I/1 | Generated | `io_fromWB_wbData_9_bits_exceptionVec_13` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2551 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2598` | I/1 | Generated | `io_fromWB_wbData_9_bits_exceptionVec_7` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2552 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2599` | I/1 | Generated | `io_fromWB_wbData_9_bits_exceptionVec_6` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2553 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2600` | I/1 | Generated | `io_fromWB_wbData_9_bits_exceptionVec_5` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2554 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2601` | I/1 | Generated | `io_fromWB_wbData_9_bits_exceptionVec_4` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2555 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2602` | I/1 | Generated | `io_fromWB_wbData_9_bits_exceptionVec_3` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2556 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2603` | I/4 | Generated | `io_fromWB_wbData_9_bits_trigger` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2557 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2604` | I/1 | Generated | `io_fromWB_wbData_9_bits_debug_isMMIO` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2558 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2605` | I/1 | Generated | `io_fromWB_wbData_9_bits_debug_isNCIO` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2559 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2606` | I/1 | Generated | `io_fromWB_wbData_8_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2560 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2607` | I/1 | Generated | `io_fromWB_wbData_8_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2561 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2608` | I/9 | Generated | `io_fromWB_wbData_8_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2562 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2609` | I/1 | Generated | `io_fromWB_wbData_7_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2563 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2610` | I/1 | Generated | `io_fromWB_wbData_7_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2564 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2611` | I/9 | Generated | `io_fromWB_wbData_7_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2565 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2612` | I/1 | Generated | `io_fromWB_wbData_6_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2566 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2613` | I/1 | Generated | `io_fromWB_wbData_6_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2567 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2614` | I/9 | Generated | `io_fromWB_wbData_6_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2568 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2615` | I/1 | Generated | `io_fromWB_wbData_5_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2569 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2616` | I/1 | Generated | `io_fromWB_wbData_5_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2570 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2617` | I/9 | Generated | `io_fromWB_wbData_5_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2571 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2618` | I/1 | Generated | `io_fromWB_wbData_5_bits_redirect_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2572 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2619` | I/1 | Generated | `io_fromWB_wbData_5_bits_redirect_bits_taken` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2573 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2620` | I/1 | Generated | `io_fromWB_wbData_5_bits_redirect_bits_isMisPred` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2574 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2621` | I/1 | Generated | `io_fromWB_wbData_4_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2575 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2622` | I/1 | Generated | `io_fromWB_wbData_4_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2576 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2623` | I/9 | Generated | `io_fromWB_wbData_4_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2577 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2624` | I/5 | Generated | `io_fromWB_wbData_4_bits_fflags` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2578 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2625` | I/1 | Generated | `io_fromWB_wbData_4_bits_fflagsWen` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2579 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2626` | I/1 | Generated | `io_fromWB_wbData_3_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2580 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2627` | I/1 | Generated | `io_fromWB_wbData_3_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2581 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2628` | I/9 | Generated | `io_fromWB_wbData_3_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2582 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2629` | I/1 | Generated | `io_fromWB_wbData_3_bits_redirect_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2583 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2630` | I/1 | Generated | `io_fromWB_wbData_3_bits_redirect_bits_taken` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2584 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2631` | I/1 | Generated | `io_fromWB_wbData_3_bits_redirect_bits_isMisPred` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2585 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2632` | I/1 | Generated | `io_fromWB_wbData_2_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2586 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2633` | I/1 | Generated | `io_fromWB_wbData_2_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2587 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2634` | I/9 | Generated | `io_fromWB_wbData_2_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2588 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2635` | I/1 | Generated | `io_fromWB_wbData_1_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2589 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2636` | I/1 | Generated | `io_fromWB_wbData_1_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2590 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2637` | I/9 | Generated | `io_fromWB_wbData_1_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2591 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2638` | I/1 | Generated | `io_fromWB_wbData_1_bits_redirect_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2592 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2639` | I/1 | Generated | `io_fromWB_wbData_1_bits_redirect_bits_taken` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2593 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2640` | I/1 | Generated | `io_fromWB_wbData_1_bits_redirect_bits_isMisPred` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2594 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2641` | I/1 | Generated | `io_fromWB_wbData_0_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2595 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2642` | I/1 | Generated | `io_fromWB_wbData_0_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2596 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2643` | I/9 | Generated | `io_fromWB_wbData_0_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2597 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2644` | I/1 | Generated | `io_fromWB_wbData_0_bits_flushPipe` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2598 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2645` | I/1 | Generated | `io_fromWB_wbData_0_bits_satpFlush` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2599 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2646` | I/1 | Generated | `io_fromWB_wbData_0_bits_redirect_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2600 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2647` | I/1 | Generated | `io_fromWB_wbData_0_bits_redirect_bits_isMisPred` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2601 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2648` | I/1 | Generated | `io_fromWB_wbData_0_bits_exceptionVec_22` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2602 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2649` | I/1 | Generated | `io_fromWB_wbData_0_bits_exceptionVec_11` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2603 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2650` | I/1 | Generated | `io_fromWB_wbData_0_bits_exceptionVec_10` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2604 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2651` | I/1 | Generated | `io_fromWB_wbData_0_bits_exceptionVec_9` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2605 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2652` | I/1 | Generated | `io_fromWB_wbData_0_bits_exceptionVec_8` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2606 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2653` | I/1 | Generated | `io_fromWB_wbData_0_bits_exceptionVec_3` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2607 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2654` | I/1 | Generated | `io_fromWB_wbData_0_bits_exceptionVec_2` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2608 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2655` | I/1 | Generated | `io_fromWB_wbData_0_bits_debug_isPerfCnt` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2609 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2656` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_valid` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2610 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2657` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_ftqIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2611 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2658` | I/6 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_ftqIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2612 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2659` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_canTrain` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2613 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2660` | I/50 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_pc` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2614 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2661` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_taken` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2615 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2662` | I/5 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_ftqOffset` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2616 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2663` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_isRVC` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2617 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2664` | I/2 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_attribute_branchType` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2618 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2665` | I/2 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_attribute_rasAction` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2619 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2666` | I/51 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_target` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2620 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2667` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_level` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2621 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2668` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_backendIGPF` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2622 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2669` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_backendIPF` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2623 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2670` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_backendIAF` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2624 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2671` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_robIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2625 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2672` | I/9 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_robIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2626 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2673` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_interrupt` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2627 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2674` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_isMisPred` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2628 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2675` | I/64 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_fullTarget` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2629 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2676` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_satpFlush` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2630 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2677` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_stFtqIdx_flag` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2631 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2678` | I/6 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_stFtqIdx_value` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2632 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2679` | I/5 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_stFtqOffset` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2633 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2680` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_stIsRVC` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2634 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2681` | I/64 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_debug_runahead_checkpoint_id` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2635 | 写回输入 | fromWB | `outputs/evidence/CtrlBlock.sv:2682` | I/1 | Generated | `io_fromWB_delayedOldestExuRedirect_bits_debugIsCtrl` | 按通道 valid、ROB 标识与冲刷条件解释数据 | E-RTL-PORTS |
| IO-2636 | 后端重定向 | redirect | `outputs/evidence/CtrlBlock.sv:2683` | O/1 | Generated | `io_redirect_valid` | valid 限定指针等载荷，不存在统一的接收 ready | E-RTL-PORTS |
| IO-2637 | 后端重定向 | redirect | `outputs/evidence/CtrlBlock.sv:2684` | O/1 | Generated | `io_redirect_bits_level` | valid 限定指针等载荷，不存在统一的接收 ready | E-RTL-PORTS |
| IO-2638 | 后端重定向 | redirect | `outputs/evidence/CtrlBlock.sv:2685` | O/1 | Generated | `io_redirect_bits_robIdx_flag` | valid 限定指针等载荷，不存在统一的接收 ready | E-RTL-PORTS |
| IO-2639 | 后端重定向 | redirect | `outputs/evidence/CtrlBlock.sv:2686` | O/9 | Generated | `io_redirect_bits_robIdx_value` | valid 限定指针等载荷，不存在统一的接收 ready | E-RTL-PORTS |
| IO-2640 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2687` | I/1 | Generated | `io_fromMem_stIn_0_valid` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2641 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2688` | I/1 | Generated | `io_fromMem_stIn_0_bits_sqIdx_first_flag` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2642 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2689` | I/1 | Generated | `io_fromMem_stIn_0_bits_sqIdx_second_flag` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2643 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2690` | I/6 | Generated | `io_fromMem_stIn_0_bits_sqIdx_value` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2644 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2691` | I/6 | Generated | `io_fromMem_stIn_0_bits_ssid` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2645 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2692` | I/1 | Generated | `io_fromMem_stIn_0_bits_storeSetHit` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2646 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2693` | I/1 | Generated | `io_fromMem_stIn_1_valid` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2647 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2694` | I/1 | Generated | `io_fromMem_stIn_1_bits_sqIdx_first_flag` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2648 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2695` | I/1 | Generated | `io_fromMem_stIn_1_bits_sqIdx_second_flag` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2649 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2696` | I/6 | Generated | `io_fromMem_stIn_1_bits_sqIdx_value` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2650 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2697` | I/6 | Generated | `io_fromMem_stIn_1_bits_ssid` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2651 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2698` | I/1 | Generated | `io_fromMem_stIn_1_bits_storeSetHit` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2652 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2699` | I/1 | Generated | `io_fromMem_violation_valid` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2653 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2700` | I/1 | Generated | `io_fromMem_violation_bits_ftqIdx_flag` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2654 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2701` | I/6 | Generated | `io_fromMem_violation_bits_ftqIdx_value` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2655 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2702` | I/5 | Generated | `io_fromMem_violation_bits_ftqOffset` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2656 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2703` | I/1 | Generated | `io_fromMem_violation_bits_isRVC` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2657 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2704` | I/1 | Generated | `io_fromMem_violation_bits_level` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2658 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2705` | I/1 | Generated | `io_fromMem_violation_bits_robIdx_flag` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2659 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2706` | I/9 | Generated | `io_fromMem_violation_bits_robIdx_value` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2660 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2707` | I/1 | Generated | `io_fromMem_violation_bits_stFtqIdx_flag` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2661 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2708` | I/6 | Generated | `io_fromMem_violation_bits_stFtqIdx_value` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2662 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2709` | I/5 | Generated | `io_fromMem_violation_bits_stFtqOffset` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2663 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2710` | I/1 | Generated | `io_fromMem_violation_bits_stIsRVC` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2664 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2711` | I/64 | Generated | `io_fromMem_violation_bits_debug_runahead_checkpoint_id` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2665 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2712` | I/1 | Generated | `io_fromMem_mdpTrain_valid` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2666 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2713` | I/6 | Generated | `io_fromMem_mdpTrain_bits_ftqIdx_value` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2667 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2714` | I/5 | Generated | `io_fromMem_mdpTrain_bits_ftqOffset` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2668 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2715` | I/1 | Generated | `io_fromMem_mdpTrain_bits_isRVC` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2669 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2716` | I/6 | Generated | `io_fromMem_mdpTrain_bits_stFtqIdx_value` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2670 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2717` | I/5 | Generated | `io_fromMem_mdpTrain_bits_stFtqOffset` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2671 | 访存反馈 | fromMem | `outputs/evidence/CtrlBlock.sv:2718` | I/1 | Generated | `io_fromMem_mdpTrain_bits_stIsRVC` | 有效指示区分重放和预测器训练，不将载荷常值视为事件 | E-RTL-PORTS |
| IO-2672 | CSR 控制 | csrCtrl | `outputs/evidence/CtrlBlock.sv:2719` | I/1 | Generated | `io_csrCtrl_lvpred_disable` | 按字段语义使用，不与软件寄存器地址混淆 | E-RTL-PORTS |
| IO-2673 | CSR 控制 | csrCtrl | `outputs/evidence/CtrlBlock.sv:2720` | I/1 | Generated | `io_csrCtrl_no_spec_load` | 按字段语义使用，不与软件寄存器地址混淆 | E-RTL-PORTS |
| IO-2674 | CSR 控制 | csrCtrl | `outputs/evidence/CtrlBlock.sv:2721` | I/1 | Generated | `io_csrCtrl_storeset_wait_store` | 按字段语义使用，不与软件寄存器地址混淆 | E-RTL-PORTS |
| IO-2675 | CSR 控制 | csrCtrl | `outputs/evidence/CtrlBlock.sv:2722` | I/5 | Generated | `io_csrCtrl_lvpred_timeout` | 按字段语义使用，不与软件寄存器地址混淆 | E-RTL-PORTS |
| IO-2676 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2723` | I/1 | Generated | `io_robio_csr_intrBitSet` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2677 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2724` | I/64 | Generated | `io_robio_csr_trapTarget_pc` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2678 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2725` | I/1 | Generated | `io_robio_csr_trapTarget_raiseIPF` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2679 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2726` | I/1 | Generated | `io_robio_csr_trapTarget_raiseIAF` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2680 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2727` | I/1 | Generated | `io_robio_csr_trapTarget_raiseIGPF` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2681 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2728` | I/1 | Generated | `io_robio_csr_wfiEvent` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2682 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2729` | I/1 | Generated | `io_robio_csr_criticalErrorState` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2683 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2730` | O/1 | Generated | `io_robio_csr_fflags_valid` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2684 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2731` | O/5 | Generated | `io_robio_csr_fflags_bits` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2685 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2732` | O/1 | Generated | `io_robio_csr_vxsat_valid` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2686 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2733` | O/1 | Generated | `io_robio_csr_vxsat_bits` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2687 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2734` | O/1 | Generated | `io_robio_csr_vstart_valid` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2688 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2735` | O/64 | Generated | `io_robio_csr_vstart_bits` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2689 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2736` | O/1 | Generated | `io_robio_csr_dirty_fs` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2690 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2737` | O/1 | Generated | `io_robio_csr_dirty_vs` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2691 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2738` | O/7 | Generated | `io_robio_csr_perfinfo_retiredInstr` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2692 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2739` | O/1 | Generated | `io_robio_exception_valid` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2693 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2740` | O/51 | Generated | `io_robio_exception_bits_pc` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2694 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2741` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_23` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2695 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2742` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_22` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2696 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2743` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_21` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2697 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2744` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_20` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2698 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2745` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_19` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2699 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2746` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_15` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2700 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2747` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_13` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2701 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2748` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_12` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2702 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2749` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_11` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2703 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2750` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_10` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2704 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2751` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_9` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2705 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2752` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_8` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2706 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2753` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_7` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2707 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2754` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_6` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2708 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2755` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_5` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2709 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2756` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_4` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2710 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2757` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_3` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2711 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2758` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_2` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2712 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2759` | O/1 | Generated | `io_robio_exception_bits_exceptionVec_1` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2713 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2760` | O/1 | Generated | `io_robio_exception_bits_satpFlushFirstFetchFault` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2714 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2761` | O/1 | Generated | `io_robio_exception_bits_isPcBkpt` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2715 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2762` | O/1 | Generated | `io_robio_exception_bits_isFetchMalAddr` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2716 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2763` | O/64 | Generated | `io_robio_exception_bits_gpaddr` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2717 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2764` | O/1 | Generated | `io_robio_exception_bits_singleStep` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2718 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2765` | O/1 | Generated | `io_robio_exception_bits_crossPageIPFFix` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2719 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2766` | O/1 | Generated | `io_robio_exception_bits_isInterrupt` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2720 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2767` | O/1 | Generated | `io_robio_exception_bits_isHls` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2721 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2768` | O/4 | Generated | `io_robio_exception_bits_trigger` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2722 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2769` | O/1 | Generated | `io_robio_exception_bits_isForVSnonLeafPTE` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2723 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2770` | O/1 | Generated | `io_robio_lsq_pendingPtr_flag` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2724 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2771` | O/9 | Generated | `io_robio_lsq_pendingPtr_value` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2725 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2772` | O/1 | Generated | `io_robio_lsq_pendingPtrNext_flag` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2726 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2773` | O/9 | Generated | `io_robio_lsq_pendingPtrNext_value` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2727 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2774` | I/1 | Generated | `io_robio_lsq_mmioBusy` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2728 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2775` | O/1 | Generated | `io_robio_robDeqPtr_flag` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2729 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2776` | O/9 | Generated | `io_robio_robDeqPtr_value` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2730 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2777` | O/1 | Generated | `io_robio_commitVType_vtype_valid` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2731 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2778` | O/1 | Generated | `io_robio_commitVType_vtype_bits_illegal` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2732 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2779` | O/1 | Generated | `io_robio_commitVType_vtype_bits_vma` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2733 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2780` | O/1 | Generated | `io_robio_commitVType_vtype_bits_vta` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2734 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2781` | O/3 | Generated | `io_robio_commitVType_vtype_bits_vsew` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2735 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2782` | O/3 | Generated | `io_robio_commitVType_vtype_bits_vlmul` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2736 | 退休与异常 | robio | `outputs/evidence/CtrlBlock.sv:2783` | O/1 | Generated | `io_robio_commitVType_hasVsetvl` | 按各子通道的有效条件区分状态、通知和指针 | E-RTL-PORTS |
| IO-2737 | 向量译码上下文 | toDecode | `outputs/evidence/CtrlBlock.sv:2784` | I/1 | Generated | `io_toDecode_vsetvlVType_illegal` | 名字中的 toDecode 并不意味着相对 CtrlBlock 一定为输出 | E-RTL-PORTS |
| IO-2738 | 向量译码上下文 | toDecode | `outputs/evidence/CtrlBlock.sv:2785` | I/1 | Generated | `io_toDecode_vsetvlVType_vma` | 名字中的 toDecode 并不意味着相对 CtrlBlock 一定为输出 | E-RTL-PORTS |
| IO-2739 | 向量译码上下文 | toDecode | `outputs/evidence/CtrlBlock.sv:2786` | I/1 | Generated | `io_toDecode_vsetvlVType_vta` | 名字中的 toDecode 并不意味着相对 CtrlBlock 一定为输出 | E-RTL-PORTS |
| IO-2740 | 向量译码上下文 | toDecode | `outputs/evidence/CtrlBlock.sv:2787` | I/3 | Generated | `io_toDecode_vsetvlVType_vsew` | 名字中的 toDecode 并不意味着相对 CtrlBlock 一定为输出 | E-RTL-PORTS |
| IO-2741 | 向量译码上下文 | toDecode | `outputs/evidence/CtrlBlock.sv:2788` | I/3 | Generated | `io_toDecode_vsetvlVType_vlmul` | 名字中的 toDecode 并不意味着相对 CtrlBlock 一定为输出 | E-RTL-PORTS |
| IO-2742 | 向量译码上下文 | toDecode | `outputs/evidence/CtrlBlock.sv:2789` | I/8 | Generated | `io_toDecode_vstart` | 名字中的 toDecode 并不意味着相对 CtrlBlock 一定为输出 | E-RTL-PORTS |
| IO-2743 | 向量异常输入 | fromVecExcpMod | `outputs/evidence/CtrlBlock.sv:2790` | I/1 | Generated | `io_fromVecExcpMod_busy` | 忙信号不是一条指令的完成脉冲 | E-RTL-PORTS |
| IO-2744 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2791` | O/1 | Generated | `io_toVecExcpMod_logicPhyRegMap_0_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2745 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2792` | O/6 | Generated | `io_toVecExcpMod_logicPhyRegMap_0_bits_lreg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2746 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2793` | O/7 | Generated | `io_toVecExcpMod_logicPhyRegMap_0_bits_preg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2747 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2794` | O/1 | Generated | `io_toVecExcpMod_logicPhyRegMap_1_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2748 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2795` | O/6 | Generated | `io_toVecExcpMod_logicPhyRegMap_1_bits_lreg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2749 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2796` | O/7 | Generated | `io_toVecExcpMod_logicPhyRegMap_1_bits_preg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2750 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2797` | O/1 | Generated | `io_toVecExcpMod_logicPhyRegMap_2_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2751 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2798` | O/6 | Generated | `io_toVecExcpMod_logicPhyRegMap_2_bits_lreg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2752 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2799` | O/7 | Generated | `io_toVecExcpMod_logicPhyRegMap_2_bits_preg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2753 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2800` | O/1 | Generated | `io_toVecExcpMod_logicPhyRegMap_3_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2754 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2801` | O/6 | Generated | `io_toVecExcpMod_logicPhyRegMap_3_bits_lreg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2755 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2802` | O/7 | Generated | `io_toVecExcpMod_logicPhyRegMap_3_bits_preg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2756 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2803` | O/1 | Generated | `io_toVecExcpMod_logicPhyRegMap_4_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2757 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2804` | O/6 | Generated | `io_toVecExcpMod_logicPhyRegMap_4_bits_lreg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2758 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2805` | O/7 | Generated | `io_toVecExcpMod_logicPhyRegMap_4_bits_preg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2759 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2806` | O/1 | Generated | `io_toVecExcpMod_logicPhyRegMap_5_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2760 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2807` | O/6 | Generated | `io_toVecExcpMod_logicPhyRegMap_5_bits_lreg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2761 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2808` | O/7 | Generated | `io_toVecExcpMod_logicPhyRegMap_5_bits_preg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2762 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2809` | O/1 | Generated | `io_toVecExcpMod_logicPhyRegMap_6_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2763 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2810` | O/6 | Generated | `io_toVecExcpMod_logicPhyRegMap_6_bits_lreg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2764 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2811` | O/7 | Generated | `io_toVecExcpMod_logicPhyRegMap_6_bits_preg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2765 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2812` | O/1 | Generated | `io_toVecExcpMod_logicPhyRegMap_7_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2766 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2813` | O/6 | Generated | `io_toVecExcpMod_logicPhyRegMap_7_bits_lreg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2767 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2814` | O/7 | Generated | `io_toVecExcpMod_logicPhyRegMap_7_bits_preg` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2768 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2815` | O/1 | Generated | `io_toVecExcpMod_excpInfo_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2769 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2816` | O/7 | Generated | `io_toVecExcpMod_excpInfo_bits_vstart` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2770 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2817` | O/3 | Generated | `io_toVecExcpMod_excpInfo_bits_vsew` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2771 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2818` | O/3 | Generated | `io_toVecExcpMod_excpInfo_bits_veew` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2772 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2819` | O/3 | Generated | `io_toVecExcpMod_excpInfo_bits_vlmul` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2773 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2820` | O/3 | Generated | `io_toVecExcpMod_excpInfo_bits_nf` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2774 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2821` | O/1 | Generated | `io_toVecExcpMod_excpInfo_bits_isStride` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2775 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2822` | O/1 | Generated | `io_toVecExcpMod_excpInfo_bits_isIndexed` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2776 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2823` | O/1 | Generated | `io_toVecExcpMod_excpInfo_bits_isWhole` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2777 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2824` | O/1 | Generated | `io_toVecExcpMod_excpInfo_bits_isVlm` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2778 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2825` | O/1 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_0_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2779 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2826` | O/7 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_0_bits` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2780 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2827` | O/1 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_1_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2781 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2828` | O/7 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_1_bits` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2782 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2829` | O/1 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_2_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2783 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2830` | O/7 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_2_bits` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2784 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2831` | O/1 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_3_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2785 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2832` | O/7 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_3_bits` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2786 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2833` | O/1 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_4_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2787 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2834` | O/7 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_4_bits` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2788 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2835` | O/1 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_5_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2789 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2836` | O/7 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_5_bits` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2790 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2837` | O/1 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_6_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2791 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2838` | O/7 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_6_bits` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2792 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2839` | O/1 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_7_valid` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2793 | 向量异常输出 | toVecExcpMod | `outputs/evidence/CtrlBlock.sv:2840` | O/7 | Generated | `io_toVecExcpMod_ratOldPest_vecOldVdPdest_7_bits` | 按有效条件解释映射与异常信息 | E-RTL-PORTS |
| IO-2794 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2841` | I/1 | Generated | `io_traceCoreInterface_fromEncoder_enable` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2795 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2842` | I/1 | Generated | `io_traceCoreInterface_fromEncoder_stall` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2796 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2843` | O/3 | Generated | `io_traceCoreInterface_toEncoder_priv` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2797 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2844` | O/64 | Generated | `io_traceCoreInterface_toEncoder_mstatus` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2798 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2845` | O/64 | Generated | `io_traceCoreInterface_toEncoder_trap_cause` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2799 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2846` | O/50 | Generated | `io_traceCoreInterface_toEncoder_trap_tval` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2800 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2847` | O/1 | Generated | `io_traceCoreInterface_toEncoder_groups_0_valid` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2801 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2848` | O/50 | Generated | `io_traceCoreInterface_toEncoder_groups_0_bits_iaddr` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2802 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2849` | O/5 | Generated | `io_traceCoreInterface_toEncoder_groups_0_bits_ftqOffset` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2803 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2850` | O/4 | Generated | `io_traceCoreInterface_toEncoder_groups_0_bits_itype` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2804 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2851` | O/8 | Generated | `io_traceCoreInterface_toEncoder_groups_0_bits_iretire` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2805 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2852` | O/1 | Generated | `io_traceCoreInterface_toEncoder_groups_0_bits_ilastsize` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2806 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2853` | O/1 | Generated | `io_traceCoreInterface_toEncoder_groups_1_valid` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2807 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2854` | O/50 | Generated | `io_traceCoreInterface_toEncoder_groups_1_bits_iaddr` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2808 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2855` | O/5 | Generated | `io_traceCoreInterface_toEncoder_groups_1_bits_ftqOffset` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2809 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2856` | O/4 | Generated | `io_traceCoreInterface_toEncoder_groups_1_bits_itype` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2810 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2857` | O/8 | Generated | `io_traceCoreInterface_toEncoder_groups_1_bits_iretire` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2811 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2858` | O/1 | Generated | `io_traceCoreInterface_toEncoder_groups_1_bits_ilastsize` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2812 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2859` | O/1 | Generated | `io_traceCoreInterface_toEncoder_groups_2_valid` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2813 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2860` | O/50 | Generated | `io_traceCoreInterface_toEncoder_groups_2_bits_iaddr` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2814 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2861` | O/5 | Generated | `io_traceCoreInterface_toEncoder_groups_2_bits_ftqOffset` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2815 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2862` | O/4 | Generated | `io_traceCoreInterface_toEncoder_groups_2_bits_itype` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2816 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2863` | O/8 | Generated | `io_traceCoreInterface_toEncoder_groups_2_bits_iretire` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2817 | 跟踪接口 | traceCoreInterface | `outputs/evidence/CtrlBlock.sv:2864` | O/1 | Generated | `io_traceCoreInterface_toEncoder_groups_2_bits_ilastsize` | 单独采样跟踪有效信息，不作为普通提交通知 | E-RTL-PORTS |
| IO-2818 | 差分观测 | diff | `outputs/evidence/CtrlBlock.sv:2865` | O/8 | Generated | `io_diff_vl_rat_0` | 仅解释当前构建导出的字段 | E-RTL-PORTS |
| IO-2819 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2866` | O/6 | Generated | `io_perf_0_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2820 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2867` | O/6 | Generated | `io_perf_1_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2821 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2868` | O/6 | Generated | `io_perf_2_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2822 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2869` | O/6 | Generated | `io_perf_3_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2823 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2870` | O/6 | Generated | `io_perf_4_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2824 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2871` | O/6 | Generated | `io_perf_5_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2825 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2872` | O/6 | Generated | `io_perf_6_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2826 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2873` | O/6 | Generated | `io_perf_7_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2827 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2874` | O/6 | Generated | `io_perf_8_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2828 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2875` | O/6 | Generated | `io_perf_9_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2829 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2876` | O/6 | Generated | `io_perf_10_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2830 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2877` | O/6 | Generated | `io_perf_11_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2831 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2878` | O/6 | Generated | `io_perf_12_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2832 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2879` | O/6 | Generated | `io_perf_13_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2833 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2880` | O/6 | Generated | `io_perf_14_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2834 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2881` | O/6 | Generated | `io_perf_15_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2835 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2882` | O/6 | Generated | `io_perf_16_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2836 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2883` | O/6 | Generated | `io_perf_17_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2837 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2884` | O/6 | Generated | `io_perf_18_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2838 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2885` | O/6 | Generated | `io_perf_19_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2839 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2886` | O/6 | Generated | `io_perf_20_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2840 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2887` | O/6 | Generated | `io_perf_21_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2841 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2888` | O/6 | Generated | `io_perf_22_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2842 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2889` | O/6 | Generated | `io_perf_23_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2843 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2890` | O/6 | Generated | `io_perf_24_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2844 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2891` | O/6 | Generated | `io_perf_25_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2845 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2892` | O/6 | Generated | `io_perf_26_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2846 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2893` | O/6 | Generated | `io_perf_27_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2847 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2894` | O/6 | Generated | `io_perf_28_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2848 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2895` | O/6 | Generated | `io_perf_29_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2849 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2896` | O/6 | Generated | `io_perf_30_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2850 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2897` | O/6 | Generated | `io_perf_31_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2851 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2898` | O/6 | Generated | `io_perf_32_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2852 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2899` | O/6 | Generated | `io_perf_33_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2853 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2900` | O/6 | Generated | `io_perf_34_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2854 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2901` | O/6 | Generated | `io_perf_35_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2855 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2902` | O/6 | Generated | `io_perf_36_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2856 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2903` | O/6 | Generated | `io_perf_37_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2857 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2904` | O/6 | Generated | `io_perf_39_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2858 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2905` | O/6 | Generated | `io_perf_40_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2859 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2906` | O/6 | Generated | `io_perf_41_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2860 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2907` | O/6 | Generated | `io_perf_42_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2861 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2908` | O/6 | Generated | `io_perf_43_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2862 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2909` | O/6 | Generated | `io_perf_44_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2863 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2910` | O/6 | Generated | `io_perf_45_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2864 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2911` | O/6 | Generated | `io_perf_46_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2865 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2912` | O/6 | Generated | `io_perf_47_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2866 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2913` | O/6 | Generated | `io_perf_48_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2867 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2914` | O/6 | Generated | `io_perf_49_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2868 | 性能观测 | perf | `outputs/evidence/CtrlBlock.sv:2915` | O/6 | Generated | `io_perf_50_value` | 事件观测不能代替事务握手 | E-RTL-PORTS |
| IO-2869 | 错误通知 | error | `outputs/evidence/CtrlBlock.sv:2916` | O/1 | Generated | `io_error_0` | 只用作错误观测，不当作请求完成 | E-RTL-PORTS |

## 寄存器说明

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| 软件寄存器映射 | None | 无软件寻址读写接口；CSR、ROB 指针是芯内通道，见 E-BOUNDARY、E-RTL-PORTS。 |

## 使用流程

### 初始化到首次结果

以下步骤区分上游提供输入和下游实际观察到结果，不把两者当作同一事件。

| 步骤 | 参与方 | 前置条件 | 操作 | 可观察结果 | 行为与证据 |
| --- | --- | --- | --- | --- | --- |
| 初始化 | 集成方、CtrlBlock | 主时钟运行；不送有效指令 | 建立复位采样历史，再释放复位；先检查控制有效位，不采信残留载荷 | 译码缓冲有效位清零；载荷不要求清零 | P-INPUT、E-RTL-INPUT |
| 首次输入 | 前端、CtrlBlock | 空译码缓冲，无重定向 | 在槽 0 提供一条合法有效指令，其他槽无效；核对入口容量及选源 | 指令可以进入译码或暂存；容量提示本身不代表译码完成 | P-INPUT、E-SRC-INPUT |
| 首次观察 | 派发、发射队列 | 选择非融合整数操作；提供合法的 ROB 与发射队列资源反馈，无冲刷 | 在主时钟采样沿监视各整数发射通道的有效、就绪和微操作标识 | 只对同时有效且就绪的通道记一次接受；这不是执行完成或退休 | P-DISPATCH、E-ISSUE-OUT |

## 验证说明

本文是昆明湖 V3 单核实例的静态设计规格，未运行仿真或形式化。OPEN-RUN、OPEN-HIER 见设计文档的开放项表。

检查点、覆盖目标和执行状态见[验证计划](CtrlBlock_verification_plan_zh.md)。

## 集成注意事项

前端容量、发射队列接受与 ROB 退休是三个观察点。集成方按各自有效条件采样；不要用入口容量替代发射握手，也不要将未验证的跨子模块行为当作保证（P-INPUT、P-DISPATCH、OPEN-HIER）。

### 编码、状态与复位

| 状态/编码 ID | 名称或编码 | 进入条件 | 退出条件 | reset 值 / 复位行为 | 证据 |
| --- | --- | --- | --- | --- | --- |

此处无单一对外公开的控制状态机编码；接口用有效位、ROB 指针、FTQ 标识及恢复事件解释。缓冲有效位在复位时清除，不能据此认定全部数据字段复位为零。

## 附录：文档控制与追溯

### 开放项

| ID | 缺口或问题 | 影响 | 关闭动作与所需证据 | 状态 |
| --- | --- | --- | --- | --- |
| OPEN-HIER | 单模块静态分析不能证明跨子模块的全部因果链 | 多候选、长期背压、ROB 环绕和异常恢复 | 用带子模块的 harness 复现优先级和边界，保存逐拍记录 | Open |
| OPEN-RUN | 未执行动态或形式化验证 | 测试计划和覆盖均未关闭 | 运行列出的激励、断言及覆盖并保留报告 | Open |

### 范围与文档控制

| 项目 | 内容 |
| --- | --- |
| 使用模板版本 | v14.0.0 |
| DUT / 顶层模块 | CtrlBlock |
| Elaborated RTL 顶层 | CtrlBlock |
| 文档状态 | Draft |
| RTL/source 基线 | aa6b52033add528a504bdb2c2b726100d89f070a |
| 适用配置 | DefaultConfig |
| RTL 生成状态 | success |
| RTL 证据 | outputs/evidence/manifest.json；2870 ports |
| 设计图数 | 5 |
| 生成日期 | 2026-12-16 |

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| DUT 边界 | 后端控制块 | 不含外部执行单元的运算正确性 |
| 相关模块源码 | 已登记来源见质量报告 | 不据此宣称各子模块已独立验证 |
| 未覆盖验证 | 动态、形式化与覆盖 | OPEN-RUN |
| 特性门控 | 当前单核展开与运行时 CSR 条件分开解释 | E-CONFIG、E-FUSION |

### 证据与版本变更

| Evidence ID | 类型 | 来源位置 | Commit / 配置 | 支持内容 |
| --- | --- | --- | --- | --- |
| E-RTL-PORTS | RTL | `outputs/evidence/ports.csv:1-20` | aa6b5203 / DefaultConfig | 全量以同文件 2870 条端口数据及各行定义位置为准 |
| E-PORT-FRONT-LANES | RTL | `outputs/evidence/ports.csv:6-202` | aa6b5203 / DefaultConfig | 前端有效槽位 0–7 |
| E-PORT-ISSUE-LANES | RTL | `outputs/evidence/ports.csv:435-2048` | aa6b5203 / DefaultConfig | 整数、浮点、向量三类的 valid 与偶数索引 ready 分布 |
| E-PORT-DISPATCH | RTL | `outputs/evidence/CtrlBlock.sv:480-512` | aa6b5203 / DefaultConfig | 首组整数通道的就绪、有效及通道 0 的 ROB 标识 |
| E-CHECK-INPUT-1 | RTL | `outputs/evidence/CtrlBlock.sv:7534-7582` | aa6b5203 / DefaultConfig | 缓冲与前端各槽未接收条件 |
| E-CHECK-INPUT-2 | RTL | `outputs/evidence/CtrlBlock.sv:7688-7707` | aa6b5203 / DefaultConfig | 旧缓冲与前端直接输入的选择 |
| E-REL-FUSIONDECODER | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/decode/FusionDecoder.scala:552-572` | aa6b5203 / DefaultConfig | 配对接受与运行时使能的采样；SHA-256 `2cb6af53d1453639ca9a9c4c71150a81c770e66dd7dc9852218bdca19c91e91d` |
| E-CHECK-DISPATCH-2 | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/decode/FusionDecoder.scala:625-639` | aa6b5203 / DefaultConfig | 融合结果清除相邻槽位；SHA-256 `2cb6af53d1453639ca9a9c4c71150a81c770e66dd7dc9852218bdca19c91e91d` |
| E-REL-DISPATCH | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/dispatch/Dispatch.scala:593-659` | aa6b5203 / DefaultConfig | 按入队宽度分组，取组首就绪并用队列阻塞条件限制输出有效；SHA-256 `6e43b69ee72477c0f721f59ae4094ba0a102c7cca3f43811c33d3e220bf3cd26` |
| E-CHECK-REDIRECT-1 | RTL | `outputs/evidence/CtrlBlock.sv:8749-8763` | aa6b5203 / DefaultConfig | 跨周期冲刷有效的寄存 |
| E-REL-REDIRECTGENERATOR | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/ctrlblock/RedirectGenerator.scala:27-39` | aa6b5203 / DefaultConfig | 候选年龄、冲刷筛选与寄存；SHA-256 `fd28ed517fb69286ef442ff401eb1787b0babd605dd05eb57572ba7b3d1329ae` |
| E-CHECK-COMMIT-1 | RTL | `outputs/evidence/CtrlBlock.sv:37405-37422` | aa6b5203 / DefaultConfig | 前端普通提交和独立逐槽反馈 |
| E-CHECK-LSQ-1 | RTL | `outputs/evidence/CtrlBlock.sv:32903-32918` | aa6b5203 / DefaultConfig | 分配请求对外连线 |
| E-REL-LSQENQCTRL | Scala | `third_party/XiangShan/src/main/scala/xiangshan/mem/lsqueue/LSQWrapper.scala:391-410` | aa6b5203 / DefaultConfig | 恢复停顿与指针有效的约束；SHA-256 `4e130692cccab39069751b8270c4d1a913a55d7789cf055648788436952af86d` |
| E-CHECK-LSQ-3 | Scala | `third_party/XiangShan/src/main/scala/xiangshan/mem/lsqueue/LSQWrapper.scala:451-488` | aa6b5203 / DefaultConfig | 指针更新与派发可接受条件；SHA-256 `4e130692cccab39069751b8270c4d1a913a55d7789cf055648788436952af86d` |
| E-CONFIG | Scala | `third_party/XiangShan/src/main/scala/top/Configs.scala:581-588` | aa6b5203 / DefaultConfig | 本实例配置构成 |
| E-BOUNDARY | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/CtrlBlock.scala:939-1001` | aa6b5203 / DefaultConfig | 顶层接口与集成方向 |
| E-FUSION | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/CtrlBlock.scala:113-129` | aa6b5203 / DefaultConfig | 运行时融合屏蔽条件 |
| E-SRC-INPUT | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/CtrlBlock.scala:549-590` | aa6b5203 / DefaultConfig | 前端接收与暂存的实现观察点 |
| E-RTL-INPUT | RTL | `outputs/evidence/CtrlBlock.sv:8734-8750` | aa6b5203 / DefaultConfig | 前端接收与暂存的实现观察点 |
| E-AUX-INPUT | RTL | `outputs/evidence/CtrlBlock.sv:37457-37458` | aa6b5203 / DefaultConfig | 前端接收与暂存的实现观察点 |
| E-SRC-DISPATCH | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/CtrlBlock.scala:670-701` | aa6b5203 / DefaultConfig | 重命名、融合与派发的实现观察点 |
| E-RTL-DISPATCH | RTL | `outputs/evidence/CtrlBlock.sv:25334-25399` | aa6b5203 / DefaultConfig | 整数通道 0、1 的有效位及组首就绪连接 |
| E-AUX-DISPATCH | RTL | `outputs/evidence/CtrlBlock.sv:37480-37490` | aa6b5203 / DefaultConfig | 重命名、融合与派发的实现观察点 |
| E-SRC-REDIRECT | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/CtrlBlock.scala:403-467` | aa6b5203 / DefaultConfig | 重定向选择与分拍冲刷的实现观察点 |
| E-PIPE-DISPATCH | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/CtrlBlock.scala:769-786` | aa6b5203 / DefaultConfig | 重命名输出到派发的流水连接 |
| E-PIPE-REDIRECT | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/CtrlBlock.scala:127-152` | aa6b5203 / DefaultConfig | ROB 请求寄存、选择及下一拍传播 |
| E-ISSUE-OUT | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/CtrlBlock.scala:846-858` | aa6b5203 / DefaultConfig | 发射队列连接、发射侧和数据通路冲刷观察点 |
| E-RTL-REDIRECT | RTL | `outputs/evidence/CtrlBlock.sv:37294-37328` | aa6b5203 / DefaultConfig | 重定向选择与分拍冲刷的实现观察点 |
| E-AUX-REDIRECT | RTL | `outputs/evidence/CtrlBlock.sv:37480-37502` | aa6b5203 / DefaultConfig | 重定向选择与分拍冲刷的实现观察点 |
| E-SRC-COMMIT | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/CtrlBlock.scala:404-425` | aa6b5203 / DefaultConfig | 写回过滤与 FTQ 提交的实现观察点 |
| E-RTL-COMMIT | RTL | `outputs/evidence/CtrlBlock.sv:10664-10675` | aa6b5203 / DefaultConfig | 写回过滤与 FTQ 提交的实现观察点 |
| E-AUX-COMMIT | RTL | `outputs/evidence/CtrlBlock.sv:16619-16625` | aa6b5203 / DefaultConfig | 写回过滤与 FTQ 提交的实现观察点 |
| E-SRC-RESOLVE | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/CtrlBlock.scala:878-890` | aa6b5203 / DefaultConfig | 分支解析直接反馈的实现观察点 |
| E-RTL-RESOLVE | RTL | `outputs/evidence/CtrlBlock.sv:37358-37373` | aa6b5203 / DefaultConfig | 分支解析直接反馈的实现观察点 |
| E-AUX-RESOLVE | RTL | `outputs/evidence/CtrlBlock.sv:37374-37405` | aa6b5203 / DefaultConfig | 分支解析通道 1、2 的同号转发 |
| E-SRC-LSQ | Scala | `third_party/XiangShan/src/main/scala/xiangshan/backend/CtrlBlock.scala:817-833` | aa6b5203 / DefaultConfig | 访存队列分配与恢复的实现观察点 |
| E-RTL-LSQ | RTL | `outputs/evidence/CtrlBlock.sv:32498-32524` | aa6b5203 / DefaultConfig | 访存队列分配与恢复的实现观察点 |
| E-AUX-LSQ | RTL | `outputs/evidence/CtrlBlock.sv:33032-33039` | aa6b5203 / DefaultConfig | 访存队列分配与恢复的实现观察点 |

| 版本变更 ID | 变更类型 | 本次变更 | 影响范围 | 依据 |
| --- | --- | --- | --- | --- |
| CHANGE-01 | Initial | 按本次构建的 RTL 核对接口和六类行为，补入边界图并关联验证观察点 | 全篇 | E-RTL-PORTS |
| CHANGE-02 | Review | 按 Databook 重排章节；将首次派发步骤、同配置物理端口和接入限制分别归入使用流程、信号说明和集成注意事项 | 文档结构，未改变 RTL 或验证状态 | E-RTL-PORTS、E-ISSUE-OUT、OPEN-RUN |
| CHANGE-03 | Review | 区分逐通道有效与分组就绪，补充受阻时的采样条件和第三路解析反馈 | 派发、分支解析与对应检查点 | E-REL-DISPATCH、E-PORT-ISSUE-LANES、E-AUX-RESOLVE |

<!-- rtl2spec: {"config": "DefaultConfig", "date": "2026-12-16", "generation_status": "success", "module": "CtrlBlock", "rtl_sha256": "b079ad990a9104870c6d6f6b24600c40323fa48d49a1d3fd65fc833121b69efa", "template_version": "v14.0.0", "xiangshan_commit": "aa6b52033add528a504bdb2c2b726100d89f070a"} -->
