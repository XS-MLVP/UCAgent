
# CtrlBlock 验证计划

> 模板结构版本：v14.0.0

适用范围、接口、行为、开放项和证据索引见同一基线的[设计文档](CtrlBlock_design_document_zh.md)。

## 验证策略与 Testplan

### 验证策略

优先检查取消是否污染退休，以及各消费者的周期是否对齐。分别记账前端接受、发射传输和退休；用 ROB 指针（含环绕）或 FTQ 指针加偏移关联。先比较孤立事件，再加入同拍竞争和背压。

### 验证架构与采样点

对照 FIG-BOUNDARY，在前端记录指令槽，在目标发射队列记录有效且就绪的传输，在 FTQ 单独记录有效的重定向通知。三个观察点分别对应 P-INPUT、P-DISPATCH 和 P-REDIRECT。

对照 FIG-DISPATCH，入口接受与目标队列握手分别记账，不逐拍比较两端有效位。对照 FIG-ROB-FLUSH，在孤立异常条件下以 ROB 发起为 T0，分别比较发射侧 T1、数据通路 T2 的有效事件和 FTQ T5 携带的目标与 T4 采样值。不要对图中未列的拍点断言低电平。

| 组件 | 责任 | 输入 / 输出 | 采样点或工件 |
| --- | --- | --- | --- |
| 激励器 | 产生连续指令组与局部背压 | 前端 / 发射队列 | 各上升沿 |
| 监视器 | 分别采集接受、提交和撤销 | 各接口有效位与标识 | 有效数据稳定时 |
| 计分板 | 区分存活和取消的事务 | ROB/FTQ 标识、优先级和延迟 | 按来源和目标周期比较 |
| 形式化环境 | 列出假设、界定可见性 | 单个实例与必要内部观察点 | 尚未运行 |

以下两轮联调均使用含译码、重命名与派发子模块的同配置环境，排除冲刷与其他资源阻塞。按[发射队列接线示例](CtrlBlock_design_document_zh.md#分组信号与端口索引)设置监视器：每组取偶数索引的就绪反馈，分开采样两路有效位和各自的 ROB 标识。不要为奇数通道另造就绪信号。

| 场景 | 图号 | 驱动与前置条件 | 采样点与预期 | CASE 与 CK |
| --- | --- | --- | --- | --- |
| 正常 | FIG-DISPATCH-READY | 先建立复位历史。在前端槽 0 送一个非融合整数加立即数操作（如 `0x00100093`），其余槽无效；整数队列反馈可接收 | 在主时钟采样沿分别记录入口接受与发射队列有效且就绪；对后者核对操作标识且只记一次，不等同提交 | CASE-NORMAL、CK-DISPATCH |
| 对照 | FIG-DISPATCH-WAIT | 重建相同初始状态和指令；先撤销所有可选整数队列的就绪反馈，确认该操作在派发端受阻后再恢复 | 受阻期间不得记接受；恢复后跟踪实际选中的通道，按标识只记一次握手，不要求固定等待拍数 | CASE-NORMAL、CK-DISPATCH |

等待和接受分开采样。依据 E-REL-DISPATCH，目标受阻时派发输出可以无效。若看不到待派发操作和对应的队列阻塞条件，就不能只凭输出静默宣称命中背压覆盖；应保留该分箱待测（OPEN-HIER）。

### 功能分组

`<FG-CTRL>`

- FC-INPUT：前缀只接收一次。
- FC-DISPATCH：发射握手与背压。
- FC-REDIRECT：同拍冲刷优先级。
- FC-COMMIT：冲刷门控普通提交。
- FC-RESOLVE：解析不等同重定向。
- FC-LSQ：访存队列恢复。

### Testplan

| 优先级 | FC | CK | Style | 关联行为 | 检查机制 | 激励 / 前置条件 | 可观察结果 | Coverage / 场景 | 关闭标准 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| P0 | FC-INPUT | CK-INPUT | Seq | P-INPUT | 逐事件计分板 | 前端送来一组有效指令，译码只能消化部分连续槽位。 | 已接收指令序列与译码有效序列按顺序对比 | COV-INPUT / CASE-BOUNDARY | 前缀只接收一次符合预期 |
| P1 | FC-DISPATCH | CK-DISPATCH | Seq | P-DISPATCH | 逐事件计分板 | 译码产生有效操作并遇到下游可用或背压的发射通道。 | 按每队列握手记账，并按 ROB 标识检查未撤销微操作 | COV-DISPATCH / CASE-NORMAL | 发射握手与背压符合预期 |
| P0 | FC-REDIRECT | CK-REDIRECT | Seq | P-REDIRECT | 逐事件计分板 | 执行端最旧重定向、访存重放或 ROB 冲刷成为候选。 | 逐个接收方核对 valid 周期、ROB 标识和目标地址 | COV-REDIRECT / CASE-RECOVERY | 同拍冲刷优先级符合预期 |
| P0 | FC-COMMIT | CK-COMMIT | Seq | P-COMMIT | 逐事件计分板 | ROB 处于提交且至少一个提交槽有效；另设一组同周期 ROB 冲刷对照。 | 固定其他输入，仅切换当拍 ROB 冲刷，比较下一拍普通通知 | COV-COMMIT / CASE-RECOVERY | 冲刷门控普通提交符合预期 |
| P1 | FC-RESOLVE | CK-RESOLVE | Seq | P-RESOLVE | 逐事件计分板 | 一个分支执行单元给出有效解析及 FTQ 指针、偏移、方向和目标。 | 有效时同 lane 比较 FTQ 指针、分支结果与目标 | COV-RESOLVE / CASE-NORMAL | 解析不等同重定向符合预期 |
| P1 | FC-LSQ | CK-LSQ | Seq | P-LSQ | 逐事件计分板 | 派发提出访存队列分配；访存侧返回出队数量、恢复指针或停顿。 | 分别施加 LQ/SQ 恢复停顿，按对应指针和分配记录检查 | COV-LSQ / CASE-BOUNDARY | 访存队列恢复符合预期 |

### Coverage Summary

| Coverage ID | 目标行为 | 观察事件 | 重要取值 / 分箱 | 依赖 / 交叉 | 非法 / 忽略条件 | 有效性保护 | 关闭标准 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| COV-INPUT | P-INPUT | 前缀只接收一次 | 空缓冲、部分接收、缓冲非空且前端无效 | 输入条件 × 观察时点 | 无效载荷不采样 | 检查 CK-INPUT 后计数 | 每个列明的分箱命中 | Planned |
| COV-DISPATCH | P-DISPATCH | 有待派发操作且目标队列阻塞时记等待；通道有效且组就绪时记接受 | 直接接受、受阻、恢复后接受、融合启停、冲刷取消 | 队列就绪 × 通道有效 | 空闲不算等待，无效载荷不采样 | CK-DISPATCH 分事件核对，等待不要求握手 | 各分箱有相符记录，未撤销操作无漏记或重复 | Planned |
| COV-REDIRECT | P-REDIRECT | 同拍冲刷优先级 | 单一来源、来源竞争、重放自身与下一条 | 输入条件 × 观察时点 | 无效载荷不采样 | 检查 CK-REDIRECT 后计数 | 每个列明的分箱命中 | Planned |
| COV-COMMIT | P-COMMIT | 冲刷门控普通提交 | 无提交、单槽、多槽、提交遇冲刷 | 输入条件 × 观察时点 | 无效载荷不采样 | 检查 CK-COMMIT 后计数 | 每个列明的分箱命中 | Planned |
| COV-RESOLVE | P-RESOLVE | 组合稳定后逐路核对解析输入和 FTQ 输出 | 预测正确、误预测、连续有效、同拍多路有效 | 通道 0、1、2 × 预测结果 | 无效载荷不采样 | CK-RESOLVE 通过后按通道计数，不要求重定向 | 三路分别覆盖两类结果，另有连续与并行情形 | Planned |
| COV-LSQ | P-LSQ | 访存队列恢复 | 只有 LQ、只有 SQ、二者竞争 | 输入条件 × 观察时点 | 无效载荷不采样 | 检查 CK-LSQ 后计数 | 每个列明的分箱命中 | Planned |

## 形式化属性契约

### 契约边界与执行条件

| 项目 | 约束或定义 | 依据 / 状态 |
| --- | --- | --- |
| 时钟与复位 | 先建立有效复位历史，以主时钟上升沿关联寄存输出 | E-RTL-PORTS |
| X 态与未知值 | 只比较有效载荷；不得假定输出正确 | OPEN-RUN |
| 公平性与等待界限 | 不为不受限的下游背压设有限等待上界 | OPEN-HIER |
| Harness 边界 | 在 CtrlBlock 绑定，必要时显式绑定 ROB 产生端作为对照 | OPEN-RUN |

### 属性实现状态

| CK | 类型 | 契约 | 当前实现 | 属性状态 | 签核状态 |
| --- | --- | --- | --- | --- | --- |
| CK-INPUT | Assert | 已接收指令序列与译码有效序列按顺序对比 | 未实现 | Planned | OPEN |
| CK-DISPATCH | Assert | 按每队列握手记账，并按 ROB 标识检查未撤销微操作 | 未实现 | Planned | OPEN |
| CK-REDIRECT | Assert | 逐个接收方核对 valid 周期、ROB 标识和目标地址 | 未实现 | Planned | OPEN |
| CK-COMMIT | Assert | 固定其他输入，仅切换当拍 ROB 冲刷，比较下一拍普通通知 | 未实现 | Planned | OPEN |
| CK-RESOLVE | Assert | 有效时同 lane 比较 FTQ 指针、分支结果与目标 | 未实现 | Planned | OPEN |
| CK-LSQ | Assert | 分别施加 LQ/SQ 恢复停顿，按对应指针和分配记录检查 | 未实现 | Planned | OPEN |

### Assume

假设产生者遵守通道有效条件，对要求保持的输入在采样前稳定。不能假设重定向选择正确，也不能为未约束的接收端假设每拍就绪。

### Assert

对有接受的指令核对次序；对有效的普通提交核对上一拍来源；对冲刷分别按每个消费者的时序核对。未实现或执行这些属性。

### Cover

覆盖部分接收、同拍冲突、压缩与非压缩恢复目标、普通提交与冲刷竞争、分支预测正确时的解析，以及独立 LQ/SQ 恢复停顿。

## 签核状态

| 项目 | 状态 | 依据 |
| --- | --- | --- |
| I/O mapping | Pass | 按当前产生的端口清单逐项映射，E-RTL-PORTS |
| Testplan | Review | 尚待执行检查和覆盖计划 |
| Formal / assertion | Unrun | OPEN-RUN |
| Regression / coverage | Unrun | OPEN-RUN |
| 当前文档状态 | Draft | 评审用设计规格，不是硬件签核 |

## 附录 A：CK 追溯矩阵

### 功能组与 FC

| FC | 所属 FG | 验证目标 | 关联行为 | Testplan 行 |
| --- | --- | --- | --- | --- |
| FC-INPUT | FG-CTRL | 前缀只接收一次 | P-INPUT | 1 |
| FC-DISPATCH | FG-CTRL | 发射握手与背压 | P-DISPATCH | 2 |
| FC-REDIRECT | FG-CTRL | 同拍冲刷优先级 | P-REDIRECT | 3 |
| FC-COMMIT | FG-CTRL | 冲刷门控普通提交 | P-COMMIT | 4 |
| FC-RESOLVE | FG-CTRL | 解析不等同重定向 | P-RESOLVE | 5 |
| FC-LSQ | FG-CTRL | 访存队列恢复 | P-LSQ | 6 |

### CK 追溯

| CK | FC | 检查目标 | Style | 属性状态 | Test Case | Coverage | 签核状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CK-INPUT | FC-INPUT | 已接收指令序列与译码有效序列按顺序对比 | Seq | Planned | CASE-BOUNDARY | COV-INPUT | OPEN |
| CK-DISPATCH | FC-DISPATCH | 按每队列握手记账，并按 ROB 标识检查未撤销微操作 | Seq | Planned | CASE-NORMAL | COV-DISPATCH | OPEN |
| CK-REDIRECT | FC-REDIRECT | 逐个接收方核对 valid 周期、ROB 标识和目标地址 | Seq | Planned | CASE-RECOVERY | COV-REDIRECT | OPEN |
| CK-COMMIT | FC-COMMIT | 固定其他输入，仅切换当拍 ROB 冲刷，比较下一拍普通通知 | Seq | Planned | CASE-RECOVERY | COV-COMMIT | OPEN |
| CK-RESOLVE | FC-RESOLVE | 有效时同 lane 比较 FTQ 指针、分支结果与目标 | Seq | Planned | CASE-NORMAL | COV-RESOLVE | OPEN |
| CK-LSQ | FC-LSQ | 分别施加 LQ/SQ 恢复停顿，按对应指针和分配记录检查 | Seq | Planned | CASE-BOUNDARY | COV-LSQ | OPEN |

## 附录 B：场景视角 Test Case

### CASE-NORMAL：正常分派与分支解析

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 前端、后端与测试监视器 | 译码产生有效操作并遇到下游可用或背压的发射通道。 | 有无背压、融合启停、正常与冲刷 | 按每队列握手记账，并按 ROB 标识检查未撤销微操作 | FC-DISPATCH / CK-DISPATCH |
| 分支执行单元、FTQ 与监视器 | 建立复位历史，准备不同的 FTQ 指针和偏移 | 分别驱动 0、1、2 路的正确预测与误预测，再测连续有效和同拍多路有效 | 同号输出有效位与输入一致；有效时比较 FTQ 标识、方向与目标，不串路 | FC-RESOLVE / CK-RESOLVE |

**操作与验收**：派发先按 FIG-DISPATCH-READY 和 FIG-DISPATCH-WAIT 分两轮检查，再单独切换融合、冲刷条件，区分融合清除、取消和队列等待。分支解析在组合稳定后逐路比较，即使没有重定向也要核对有效解析。

### CASE-BOUNDARY：入口暂存与访存资源边界

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 前端、后端与测试监视器 | 前端送来一组有效指令，译码只能消化部分连续槽位。 | 空缓冲、部分接收、缓冲非空且前端无效 | 已接收指令序列与译码有效序列按顺序对比 | FC-INPUT / CK-INPUT |
| 前端、后端与测试监视器 | 派发提出访存队列分配；访存侧返回出队数量、恢复指针或停顿。 | 只有 LQ、只有 SQ、二者竞争 | 分别施加 LQ/SQ 恢复停顿，按对应指针和分配记录检查 | FC-LSQ / CK-LSQ |

**操作与验收**：先限制译码可消费的前缀长度，再恢复接收，对照输入序号检查剩余指令没有重复或遗漏。恢复停顿分为仅 LQ、仅 SQ 和两者同时三轮，检查各自的指针反馈与分配记录，不用一侧的恢复推断另一侧已就绪。

### CASE-RECOVERY：冲刷优先级与提交通知

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 前端、后端与测试监视器 | 执行端最旧重定向、访存重放或 ROB 冲刷成为候选。 | 单一来源、来源竞争、重放自身与下一条 | 逐个接收方核对 valid 周期、ROB 标识和目标地址 | FC-REDIRECT / CK-REDIRECT |
| 前端、后端与测试监视器 | ROB 处于提交且至少一个提交槽有效；另设一组同周期 ROB 冲刷对照。 | 无提交、单槽、多槽、提交遇冲刷 | 固定其他输入，仅切换当拍 ROB 冲刷，比较下一拍普通通知 | FC-COMMIT / CK-COMMIT |

**操作与验收**：先按 FIG-ROB-FLUSH 建立孤立异常参照，再加入竞争来源，分接收方核对选中的标识和目标。普通提交另做有、无同拍 ROB 冲刷的对照，在下一拍比较通知；不要把上一拍已触发的通知判为本拍漏取消。

<!-- rtl2spec: {"config": "DefaultConfig", "date": "2026-12-16", "generation_status": "success", "module": "CtrlBlock", "rtl_sha256": "b079ad990a9104870c6d6f6b24600c40323fa48d49a1d3fd65fc833121b69efa", "template_version": "v14.0.0", "xiangshan_commit": "aa6b52033add528a504bdb2c2b726100d89f070a"} -->
