
# RTL2Spec 文档生成

RTL2Spec 是按需安装的 UCAgent 应用。输入可以是已有的 Verilog/SystemVerilog，也可以是固定提交和配置的香山 Chisel/Scala 源码。它分别交付中文设计文档和验证计划：前者解释模块如何工作，后者用相同的行为编号说明如何检查。两者共用证据和一份质量报告。

工作流分为四个阶段：

1. **采集证据**：捕获用户提供的 RTL，或从香山源码生成目标 RTL，记录当前基线和端口清单。
2. **编写文档**：证据就绪后，从模板创建缺失的草稿，不覆盖已有编辑。分别填写设计文档、验证计划和质量报告，无法确认的内容登记为 `OPEN-*`。
3. **源码复核**：逐个行为核对实现和验证计划中的检查点。
4. **验收**：检查两份文档、证据和引用的一致性，生成专家评审包。

`generic` 和 `xiangshan` 模板默认在采证前用 FM-Agent 准备模块规格。不使用 FM-Agent 时，设置 `fmagent.enabled: false`。独立的 `xiangshan-fmagent-analysis` 工作流则在采证后分析模块层次和端口。接口事务分析和检查点设计可借助 Skill；不使用 Skill 也执行相同的验收。

需要 Python 3.11+ 和 UCAgent `>=2.0.0,<3.0.0`。在同一 Python 环境中先安装 UCAgent，
再从仓库根目录安装应用。只生成文档时无需安装 FM-Agent：

```bash
python -m pip install ./ucagent/applications/RTL2Spec
ucagent --validate-plugin rtl2spec
```

`rtl2spec --init generic` 或 `rtl2spec --init xiangshan` 导出任务 YAML；准备输入并编辑配置后，运行 `rtl2spec --config rtl2spec.yaml`。

完整输入准备、GenericBlock 和 Sbuffer 示例、可选 FM-Agent 配置及产物路径见
[RTL2Spec README](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RTL2Spec/README.md)。
文档验收后，仍需人工审核设计意图；它不代表仿真、SVA 编译或形式化证明通过。
需要接续单元测试时，在启动 YAML 设置 `toffee_ut.enabled: true`，由 RTL2Spec 准备并启动独立的 `toffee-ut:ut`；形式化验证另选 `formal:formal`。

扩展插件请参考[插件开发与发布](../03_develop/09_plugins.md)。
