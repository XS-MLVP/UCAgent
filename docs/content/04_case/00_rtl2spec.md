
# RTL2Spec 文档生成

RTL2Spec 是按需安装的 UCAgent 应用，位于 `ucagent/applications/RTL2Spec/`。它从香山
Chisel/Scala 源码及同提交、同配置生成的 RTL，或从用户提供的 Verilog/SystemVerilog，
生成中文设计文档、功能检测点、验证计划和质量报告。

默认的文档工作流有四个阶段：

1. **获取证据**：核对输入，生成或捕获 RTL，记录端口与输入基线。
2. **编写文档**：按模板整理模块行为、接口和验证计划，无法确认的内容保留为 `OPEN-*`。
3. **源码复核**：逐项核对行为、源码引用和验证计划，记录结论与证据缺口。
4. **最终验收**：检查文档结构、证据及引用的一致性，记录当前交付物。Mermaid 图保留在 Markdown 中。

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
