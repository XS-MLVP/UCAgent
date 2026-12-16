
# RTL2Spec 质量复核报告

## 输入基线

本轮使用 Kunminghu V3、DefaultConfig 单核实例，提交 aa6b52033add528a504bdb2c2b726100d89f070a。XiangShan 应用重新生成目标 RTL；生成状态 success。当前文件 SHA-256 为 b079ad990a9104870c6d6f6b24600c40323fa48d49a1d3fd65fc833121b69efa，与独立留存的本机既有构建快照逐字节一致。端口共 2870 个，输入 824 个、输出 2046 个。

## 源码复核发现

**P-INPUT**：新旧组不会按槽任意穿插；前端第 0 槽无效时，即使有缓冲项，容量提示仍可为真。 参见 E-SRC-INPUT 与 E-RTL-INPUT。

**P-DISPATCH**：本次展开有 38 个微操作有效输出、19 个队列就绪输入。整数、浮点和向量的有效位与就绪位数量分别为 22/11、8/4、8/4。派发按队列读取首个入队口的就绪反馈，阻塞可抑制输出有效位。验证计划据此区分等待和接受的采样条件。参见 E-PORT-ISSUE-LANES、E-PORT-DISPATCH、E-RTL-DISPATCH 与 E-REL-DISPATCH。

**P-REDIRECT**：发射侧获得所选重定向，数据通路看到再寄存一拍的版本，FTQ 获得目标与标志。 参见 E-SRC-REDIRECT 与 E-RTL-REDIRECT。

**P-COMMIT**：普通提交通知 valid 延后一拍，载荷为按槽次序选择的 FTQ 指针；调用/返回另有独立的逐槽通知。 参见 E-SRC-COMMIT 与 E-RTL-COMMIT。

**P-RESOLVE**：逐路核对通道 0、1、2 的有效位和载荷，均直接连到 FTQ 同号输出；解析有效不等于误预测。参见 E-SRC-RESOLVE、E-RTL-RESOLVE 与 E-AUX-RESOLVE。

**P-LSQ**：输出为队列分配请求和关联的微操作信息，不是加载数据或存储退休确认。 参见 E-SRC-LSQ 与 E-RTL-LSQ。

逐一核对 FIG-BOUNDARY 的三个方向：前端指令进入缓冲或译码选择（E-SRC-INPUT），派发载荷送往目标发射队列（E-ISSUE-OUT），重定向另送前端 FTQ（E-SRC-REDIRECT）。FIG-DISPATCH 中每次队列传输还要看对应 ready；FIG-ROB-FLUSH 中的 T4、T5 只适用于图注给出的孤立异常。

Databook 补充复核：入口容量与前端槽位的接受不是同一个条件；普通提交、解析和重定向是不同通知。两张派发时序图按同一个 CK-DISPATCH 对比队列就绪与受阻；没有把资源恢复当成已接受，也没有为停顿声明固定时延。按展开端口复点前端 8 槽和整数/浮点/向量通道 22/8/8；这些数字不构成吞吐测试结果。

## 结构化事实统计

| 项目 | 数量 | 解释 |
| --- | ---: | --- |
| 可观察行为 | 6 | 前端接收、派发、重定向、退休反馈、分支解析、访存队列 |
| 源码复核项 | 42 | 每种行为分别检查接受、存储与背压、旁路、配置、恢复、环境假设和验证计划 |
| asserted | 0 | 捕获的 RTL 含预处理指令；本次香山流程未提供匹配的预处理视图，赋值事实提取器拒绝推断 |
| no_deterministic_fact | 6 | 已按实际源码逐项核对；不能把人工静态对照视为机器证明。关联 OPEN-HIER |
| 开放项 | 2 | OPEN-HIER 为跨层语义与可证明范围；OPEN-RUN 为未执行的动态及形式化验证 |

## OPEN 与限制

OPEN-HIER：单独一份 CtrlBlock.sv 包含未在本文件中定义的子模块，不能用一条赋值证明整个跨层响应。OPEN-RUN：硬件功能验证未执行。配置只覆盖当前构建，不能推广到所有香山配置。

## 未执行验证

未进行仿真、综合、回归、断言编译、formal 或覆盖率采集。文档列出的检查及场景仅为计划。

## 验收范围

可核对本次生成的 RTL、端口清单、源码位置与文档的关系；最终文档验收以应用签发的 validation.json 为准。端口匹配和编译成功均不构成功能正确性证明。

<!-- rtl2spec-related-sources:start -->

### Related module source references

The current document may cite these modules with the listed evidence IDs.

| Evidence ID | Module | Source location | Source SHA-256 | Document references |
| --- | --- | --- | --- | --- |
| E-REL-DEFAULTCONFIG | DefaultConfig | `third_party/XiangShan/src/main/scala/top/Configs.scala:581` | `c147b7dc0069c205c9e91e1416cce6d1e70268cbcbc52ebc3c5a207e94819b9d` | not cited yet |
| E-REL-BACKENDINLINED | BackendInlined | `third_party/XiangShan/src/main/scala/xiangshan/backend/Backend.scala:69` | `88e153c26b3abf26ec5532fe4800df10737e29e76623d76e66876dae6208bdbc` | not cited yet |
| E-REL-REDIRECTGENERATOR | RedirectGenerator | `third_party/XiangShan/src/main/scala/xiangshan/backend/ctrlblock/RedirectGenerator.scala:10` | `fd28ed517fb69286ef442ff401eb1787b0babd605dd05eb57572ba7b3d1329ae` | CtrlBlock_design_document_zh.md lines 202, 3233 |
| E-REL-MEMCTRL | MemCtrl | `third_party/XiangShan/src/main/scala/xiangshan/backend/ctrlblock/MemCtrl.scala:12` | `7f4bb87b8d19b7eda3cb6cbfc285e3a7ea91b8b62902751e008763f2b6cab2bd` | not cited yet |
| E-REL-FUSIONDECODER | FusionDecoder | `third_party/XiangShan/src/main/scala/xiangshan/backend/decode/FusionDecoder.scala:511` | `2cb6af53d1453639ca9a9c4c71150a81c770e66dd7dc9852218bdca19c91e91d` | CtrlBlock_design_document_zh.md lines 186, 3229 |
| E-REL-SNAPSHOTPTR | SnapshotPtr | `third_party/XiangShan/src/main/scala/xiangshan/backend/rename/Snapshot.scala:10` | `464d3da8f0aa6f0f575fda839df2ad300b84922c595781372bc6fb1c96c942b3` | not cited yet |
| E-REL-DISPATCH | Dispatch | `third_party/XiangShan/src/main/scala/xiangshan/backend/dispatch/Dispatch.scala:53` | `6e43b69ee72477c0f721f59ae4094ba0a102c7cca3f43811c33d3e220bf3cd26` | CtrlBlock_design_document_zh.md lines 91, 142, 154, 186, 261, 270, 278, 3231, 3267, CtrlBlock_verification_plan_zh.md lines 34 |
| E-REL-LSQENQCTRL | LsqEnqCtrl | `third_party/XiangShan/src/main/scala/xiangshan/mem/lsqueue/LSQWrapper.scala:351` | `4e130692cccab39069751b8270c4d1a913a55d7789cf055648788436952af86d` | CtrlBlock_design_document_zh.md lines 250, 3236 |
| E-REL-ROB | Rob | `third_party/XiangShan/src/main/scala/xiangshan/backend/rob/Rob.scala:54` | `262b63bea7be13d5f76cb28f76fc36110b3f7f1408fe8870db19de762b4708b5` | not cited yet |
| E-REL-TRACE | Trace | `third_party/XiangShan/src/main/scala/xiangshan/backend/trace/Trace.scala:28` | `c5ead4190e3ef1d5c05dd31a12149ce3d732df31d41c02c1fe8bbc4ffb62dcc2` | not cited yet |
| E-REL-TRACEBUFFER | TraceBuffer | `third_party/XiangShan/src/main/scala/xiangshan/backend/trace/TraceBuffer.scala:9` | `6fdad3985ea8ed89815942f2019a7117d3da60b6d3e39d702b7c1c0d3e328ae0` | not cited yet |
| E-REL-GPAMEM | GPAMem | `third_party/XiangShan/src/main/scala/xiangshan/backend/GPAMem.scala:13` | `790d6d3c57f43f3db1037fdf9f57489c2da8dacb465381d1dc4f258e1ade280b` | not cited yet |

<!-- rtl2spec-related-sources:end -->

<!-- rtl2spec: {"config": "DefaultConfig", "date": "2026-12-16", "generation_status": "success", "module": "CtrlBlock", "rtl_sha256": "b079ad990a9104870c6d6f6b24600c40323fa48d49a1d3fd65fc833121b69efa", "template_version": "v14.0.0", "xiangshan_commit": "aa6b52033add528a504bdb2c2b726100d89f070a"} -->

<!-- rtl2spec-acceptance:start -->

## 自动验收结果

以下结果仅证明文档结构、证据和复核记录完整性；不代表行为已通过仿真或形式化证明。

| 检查项 | 结果 | 说明 |
| --- | --- | --- |
| 结构与精确端口 | Pass | 信号说明中的端口与当前 RTL 证据逐项一致 |
| 源码复核记录 | Pass | 每个 P-* 的结构化事实或不适用理由、复核项、引用与当前文档/源码摘要一致 |
| 动态验证与形式化 | Unrun | 本工作流未运行综合、仿真、回归、SVA 或 formal |

<!-- rtl2spec-acceptance:end -->
