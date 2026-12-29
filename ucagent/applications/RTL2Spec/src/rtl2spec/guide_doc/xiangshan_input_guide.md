
# 香山输入与证据

工作区提供干净的 `third_party/XiangShan` Git checkout 及递归子模块。DUT 使用准确的 Chisel class 名，配置使用实际配置 class。有 `initial-spec/index.json` 时，先按 `guide_doc/initial_specifications.md` 盘点原意；核对适用版本后再和当前实现比较。

## 先辨认微架构和资料版本

先在 `third_party/XiangShan/` 查当前提交的 `README.zh-cn.md`、其中的架构图和模块设计资料。需要且允许联网时再查[香山项目](https://github.com/OpenXiangShan/XiangShan)和 README 指向的设计文档。核对分支、提交、图题和资料标注的代际；资料不可用就直接读 RTL，不猜图意，不要求下载。

例如昆明湖 V3 可从[中文 README](https://github.com/OpenXiangShan/XiangShan/blob/kunminghu-v3/README.zh-cn.md)和[总体架构图](https://github.com/OpenXiangShan/XiangShan/blob/kunminghu-v3/images/xs-arch-kunminghu.svg)辨认上下游。分支名不保证图也属于 V3：若图题标为 V2，只借用术语和系统背景，不照搬通道数、队列深度、连线或时序。

## 标出模块在核中的位置

概览先举一个程序或硬件场景。术语表后写 `## 系统位置`，从香山核讲到子系统、目标实例和直接对端。查父模块的实例化、接线及本次生成的 RTL，先确定职责再选标记。沿编号说明谁送来什么、模块做了什么、结果或反馈去了哪里，最后回答开头的问题。

昆明湖底图适用时，用一个顶层 `xiangshan-arch` 围栏。只填本次 `module` 和按读图顺序排列的 `regions`（1–3 个不同功能区）。例如，CtrlBlock 的译码、重命名与派发、按序提交在原图中分属三处：

````markdown
```xiangshan-arch
{"module":"CtrlBlock","regions":["decode","rename-dispatch","rob"]}
```

[图 1 CtrlBlock 在香山核中的位置](#图示依据) 先看译码和派发，再到右上方找负责按序提交的重排序缓冲区。
````

可选区域按原图含义划分：

- 预测和取指：`bpu` 分支预测、`ftq` 取指目标队列、`icache` 指令缓存、`ifu` 取指、`ibuffer` 指令缓冲。
- 指令处理：`decode` 译码、`rename-dispatch` 重命名与派发、`rob` 重排序缓冲区、`integer` 整数、`float` 浮点、`vector` 向量执行区。
- 访存：`lsq` 访存队列、`sbuffer` 已提交存储缓冲区、`dcache` 数据缓存、`l2` 二级缓存、`l3` 三级缓存。

原图没有单独画出目标时，只圈能证实的所属区域，明确标记是功能位置而非精确实例边界。例如 V2 图把译码放在前端色块里，若本次译码实际在后端的 CtrlBlock 内，就在图前说明差别。不要圈整个后端，也不要照抄示例区域。

正文链接 `[底图与版本](#参考资料)`。附录“参考资料”用 `https://github.com/OpenXiangShan/XiangShan/blob/` 加清单中的完整提交号和 `/images/xs-arch-kunminghu.svg` 组成原图的 Markdown 链接，注明项目、图题版本、改动和差异。“图示依据”按 guide_doc/design_document_guide.md 登记图号、范围与支持定位的 `BEH-*`、`E-*`。网站和图片不作实现证据。

运行 `metadata`，查看正文中自动标注的离线图，核对编号和位置。原图或授权文件缺失、版式不匹配或无法对应目标时，改用 `mermaid` 按本次实现重绘位置图，目标节点写明“目标模块”和本次模块名，只连已核实的对端。若连位置也无法确认，不猜拓扑，在“系统位置”说明 `OPEN-LOCATION` 缺少什么证据，在设计附录的开放项表登记为 Open 或 Deferred。不手改项目原图，不直接嵌入远程图片。

## 本阶段操作

1. 先用 ReadTextFile 读取本阶段 reference_files。确认 `{OUT}` 无旧产物；已有结果按用户授权清理或另选输出目录。
2. 运行 `RTL2SpecCommand(action="evidence", module="Sbuffer", config="DefaultConfig")`，替换为本次模块和配置。此操作包含构建条件预检；需要单独诊断输入或环境时使用 `action="preflight"`。
3. 读取 `{OUT}/evidence/manifest.json`、`ports.csv`、`{DUT}.sv` 和 `{DUT}.preprocessed.sv`，确认提交、配置、生成状态与当前输入一致。按定义了 `SYNTHESIS` 的预处理视图核对生效的端口和逻辑；原文件行号相同，不把仿真专用分支当成实现依据。
4. 读取 DUT Scala 和支撑结论的相关模块。使用 `action="related_sources", related_modules=["RelatedClass"]` 登记确实参考的模块；没有参考的模块不登记。
5. 运行 `action="ports"` 生成 `{OUT}/evidence/ports.md`；记录本阶段结果并 Complete。

构建得到目标 RTL 但后续编译失败时，证据状态为 partial；草稿可以继续用于记录已有模块证据，但 final 必须在开放项表中加入 `OPEN-GENERATION-PARTIAL` 并保持 `Open` 或 `Deferred`，同时在质量报告说明失败范围和受限结论，不能声称整个设计成功编译。生成和源文件检查都不证明仿真、形式化或覆盖率已完成。

## 本阶段完成产物

```text
outputs/
  evidence/
    Sbuffer.sv
    ports.csv
    ports.md
    manifest.json
  logs/
    actions.jsonl
```

manifest 由工具生成并校验；不得手工修改。下一阶段分别按 guide_doc/design_document_guide.md 和 guide_doc/verification_plan_guide.md 编写两份文档；两份指南各含对应模板的完整成品示例。
