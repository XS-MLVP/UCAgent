
# RTL2Spec 文档生成

RTL2Spec 是位于 `ucagent/applications/RTL2Spec/` 的按需安装应用，支持两种输入：香山 Chisel/Scala 源码（搭配同一提交和配置生成的 RTL），或用户提供的 Verilog/SystemVerilog。它会自动提取模块信息，生成中文设计文档、功能检测点、验证计划和质量报告。

## 选择来源

| 来源 | 工作流 | 创建配置 |
| --- | --- | --- |
| 通用 RTL | `rtl2spec:generic-design-document` | `rtl2spec --init generic` |
| 香山源码与对应 RTL | `rtl2spec:xiangshan-design-document` | `rtl2spec --init xiangshan` |

两条文档路径都包含四个阶段：

1. **获取证据**：核对输入文件，生成或收集 RTL，记录端口列表与输入基线。
2. **编写文档**：按模板整理模块行为、接口和验证计划，暂时无法确认的内容保留为 `OPEN-*`。
3. **源码复核**：逐项对照源码核对行为描述、源码引用和验证计划，记录结论与证据缺口。
4. **最终验收**：核对文档结构、证据与源码引用是否一致，汇总当前交付物（Mermaid 图直接保留在 Markdown 中）。

## 生成并核对文档

开发版请按[同源码配套安装](../01_start/00_installation.md#local-wheels)，再执行下方的校验命令。独立安装请在同一虚拟环境中使用 Python 3.11+ 和 `UCAgent>=2.6.0,<4.0.0`。只生成文档时无需安装 FM-Agent。

```bash
python -m pip install ./ucagent/applications/RTL2Spec
ucagent --validate-plugin rtl2spec
```

1. 在新的任务目录中运行表里的一条配置命令，生成 `rtl2spec.yaml`（如果目录里已有同名文件，命令不会覆盖它）。
2. 按模板准备输入文件，检查 `rtl2spec.workspace`、`module`、`output` 和模型后端配置（相对工作区路径以 YAML 所在目录为基准）。通用模板默认读取 `generic-spec-workspace/inputs/GenericBlock/` 并使用 Codex；启动前请确认本地已安装并授权 Codex，或改成你已配置好的后端。
3. 运行 `rtl2spec --config rtl2spec.yaml`。输入根目录下会创建 `task-N@<DUT>@rtl2spec@<workflow>/`，结果默认写入该编号目录下的 `outputs/`。续跑未完成的普通任务时，在原 YAML 中将 `rtl2spec.workspace` 指向实际编号目录，保留模块、工作流和输出配置，再执行同一命令。已有证据必须与当前输入一致。
4. 生成完成后，去对应的输出目录里对照 `evidence/ports.md` 和 RTL 核对端口。以通用示例为例，设计说明在 `GenericBlock_design_document_zh.md`，质量复核在 `GenericBlock_document_quality_review.md`。逐项检查所有 `OPEN-*` 待定项的状态与影响，最后查看 `validation.json` 确认最终校验结果。

默认情况下，流程还会把设计说明和规格导出到工作区的 `<模块名>_Doc/` 目录。如果之后重新运行，而旧导出目录里已有内容不同的同名文件，会触发 `Document target conflict` 错误。遇到这种情况，建议保留旧目录、在新工作区里重新准备输入；如果只想生成新一轮输出而不导出副本，可以在配置里设置 `rtl2spec.export_docs: false`。

在 Web Master 的 Launch 中，可以直接选择 `rtl2spec:generic-design-document`，选取模块目录内的 RTL、依赖和已有的 `rtl2spec.json`，也可保留 `inputs/<DUT>/` 结构。若标记 **Main RTL**，该文件必须声明所选顶层模块。使用 `-fmagent` 工作流时，在 **Config Path** 指定的业务配置中设置 `fmagent.enabled: true`。香山工作流需要保留 Git 检出及子模块，请使用专用命令行入口。

完整的输入准备方式、GenericBlock 与 Sbuffer 示例、可选 FM-Agent 配置及产物路径，请参阅 [RTL2Spec README](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RTL2Spec/README.md)。文档通过验收只代表内容与源码证据一致，设计意图仍需人工审核；如需验证功能或证明属性，需另跑仿真、SVA 编译或形式化验证。

如果想顺带做单元测试，请先按[安装与环境自检](../01_start/00_installation.md)配好 ToffeeUT 依赖，确保 `PATH` 中有 `picker` 和所选仿真器（默认 `verilator`）。随后在启动 YAML 里开启 `toffee_ut.enabled: true`，并把 `toffee_ut.workspace` 指向一个独立的新目录（默认 `verification/`），与输入、输出目录隔开。文档生成完毕后，RTL2Spec 会自动准备环境并拉起独立的 [ToffeeUT 主验证](toffee_ut/ut.md)。默认在 `verification/task-N@<DUT>@toffee-ut@ut/` 中查看验证结果。需要形式化验证则另选 [Formal](formal.md)。

扩展插件请参考[插件开发与发布](../03_develop/09_plugins.md)。
