
# 香山昆明湖 V3 · CtrlBlock 专家评审示例

**评审目标**：请判断规格是否准确描述了这次构建中的 CtrlBlock，尤其是各接口在什么条件、哪一拍发生了什么。包内材料可离线阅读；这不是一套可独立编译或仿真的工程。

**基线**：香山 `kunminghu-v3`，提交 `aa6b52033add528a504bdb2c2b726100d89f070a`，`DefaultConfig` 单核实例。目标 RTL 有 2,870 个端口（824 个输入、2,046 个输出）。结论不自动适用于其他配置。

## 建议阅读顺序

在[时序与状态](outputs/CtrlBlock_design_document_zh.md#时序与状态)可以对照两种图：孤立 ROB 冲刷图由 RTL 推导；[多路重定向竞争参考草图](figures/sketches/01-OPEN-HIER.svg)则用虚线把已知输出连到需要专家核对的采样问题，没有假定多个接收端的响应拍点。草图不属于五张正式设计图，`OPEN-HIER` 仍需同配置联调记录才能关闭。

先用[接口边界图](figures/FIG-BOUNDARY.svg)辨认谁提供指令、谁接收微操作、谁接收重定向，再用[派发通路图](figures/FIG-DISPATCH.svg)追踪一条普通指令。核对延迟时，打开[孤立 ROB 异常冲刷时序图](figures/FIG-ROB-FLUSH.svg)，从 T0 跟到 FTQ 的 T5 通知。[图册](figures/README.md)保留了这次专家包中的图源、适用条件和证据编号。

想复现第一次派发，可以直接跳到[使用流程](outputs/CtrlBlock_design_document_zh.md#使用流程)，无需翻过 2,870 行端口表。按[数据与控制通路](outputs/CtrlBlock_design_document_zh.md#数据与控制通路)定位握手，并排看[队列就绪](figures/FIG-DISPATCH-READY.svg)与[队列受阻](figures/FIG-DISPATCH-WAIT.svg)。[验证架构与采样点](outputs/CtrlBlock_verification_plan_zh.md#验证架构与采样点)用相同图号给出两轮激励和 `CK-DISPATCH` 的判定条件。

核对集成时，先读[参数说明](outputs/CtrlBlock_design_document_zh.md#参数说明)确认当前配置，再查[信号说明](outputs/CtrlBlock_design_document_zh.md#信号说明)定位物理端口；[集成注意事项](outputs/CtrlBlock_design_document_zh.md#集成注意事项)解释为什么不能把前端容量、发射队列接受和 ROB 退休当成同一个事件。

1. [模块导读](reference/CtrlBlock_模块导读.md)：先看模块边界和 ROB 冲刷逐拍示例。
2. [完整设计规格](outputs/CtrlBlock_design_document_zh.md)：按 `P-INPUT`、`P-DISPATCH`、`P-REDIRECT`、`P-COMMIT`、`P-RESOLVE`、`P-LSQ` 查阅六类行为及其观察点。
3. [验证计划](outputs/CtrlBlock_verification_plan_zh.md)：按同一个 `P-*` 查对应的检查点、覆盖、形式化属性和场景，不把计划当作已验证结果。
4. [质量复核报告](outputs/CtrlBlock_document_quality_review.md)：查看 42 项静态复核覆盖了什么、哪些结论仍开放。[逐项复核记录](outputs/semantic_review.json)保留了每类行为的检查内容。
5. 核对依据：[CtrlBlock.scala](third_party/XiangShan/src/main/scala/xiangshan/backend/CtrlBlock.scala)、[生成的 CtrlBlock.sv](outputs/evidence/CtrlBlock.sv)、[完整端口表](outputs/evidence/ports.csv)、[构建与源码清单](outputs/evidence/manifest.json)。正文证据表中以 `outputs/` 或 `third_party/` 开头的位置均从解压后的包根目录查找，冒号后的数字为行号。

## 请专家重点判断

- **接收与背压**：文档有没有混淆“还能接收”“本拍已传输”和“已经退休”？[分组信号与端口索引](outputs/CtrlBlock_design_document_zh.md#分组信号与端口索引)中的 38 路有效位如何对应 19 组就绪反馈？背压抑制输出有效位时，验证计划能否识别派发端的等待？
- **重定向优先级与延迟**：ROB 冲刷与另一重定向同时发生时，发射侧、数据通路和前端 FTQ 分别在哪一拍看到结果？导读的逐拍例子是否写清了适用条件？
- **提交与跨模块边界**：普通 FTQ 提交通知、调用/返回通知、分支解析、LSQ 分配请求的触发条件是否被正确区分？哪些结论还需要子模块、波形或断言支持？

反馈建议采用：`行为编号 / 文档小节 → 有疑问的表述 → 源码位置或反例 → 建议改法或补测场景`。

## 验收范围与文件校验

[文档验收记录](outputs/validation.json)绑定两份文档、质量报告、语义复核和共享证据。需要发送 ZIP 时，按[示例复现说明](../README.md#本次生成与复现)运行工作流，从任务工作区取出 `outputs/CtrlBlock_ExpertReview.zip`。文档结构、端口和复核记录通过检查，**不表示硬件功能通过验证**。`OPEN-HIER`：跨子模块行为尚未证明；`OPEN-RUN`：未运行仿真或形式化验证。导读中的测试场景是建议，不是测试结果。

在本示例目录执行 `sha256sum -c SHA256SUMS` 可核对仓库中的评审材料。[四阶段记录](outputs/logs/stages.jsonl)和[工具记录](outputs/logs/actions.jsonl)对应本次重新编译、采证、文档修订、复核和打包。重新生成的 `CtrlBlock.sv` 和 `ports.csv` 与相同基线的原快照逐字节一致。单独收到 ZIP 时，解压后在包根目录执行同一命令核对包内文件。随附[上游许可证](third_party/XiangShan/LICENSE)。
