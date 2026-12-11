
# RTL2Spec 文档生成

RTL2Spec 是按需安装的 UCAgent 应用。输入可以是已有的 Verilog/SystemVerilog，也可以是固定提交和配置的香山 Chisel/Scala 源码。它分别交付中文设计文档和验证计划：前者解释模块如何工作，后者用相同的行为编号说明如何检查。两者共用证据和一份质量报告。

工作流分为四个阶段：

1. **采集证据**：捕获用户提供的 RTL，或从香山源码生成目标 RTL，记录当前基线和端口清单。
2. **编写文档**：证据就绪后，从模板创建缺失的草稿，不覆盖已有编辑。分别填写设计文档、验证计划和质量报告，无法确认的内容登记为 `OPEN-*`。
3. **源码复核**：逐个行为核对实现和验证计划中的检查点。
4. **验收**：检查两份文档、证据和引用的一致性，生成专家评审包。

启用 FMAgent 时，会在这四步前增加模块规格准备阶段。接口事务分析和检查点设计可借助 Skill；不使用 Skill 也执行相同的验收。

先安装 UCAgent，再从仓库根目录安装插件：

```bash
python -m pip install ./ucagent/applications/RTL2Spec
ucagent --validate-plugin rtl2spec
```

完整输入准备、Sbuffer 运行示例、产物路径及环境要求统一维护在
[RTL2Spec README](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RTL2Spec/README.md)。
文档验收通过后，仍需人工审核设计意图；它不代表 SVA 编译或 formal 证明通过。

扩展插件请参考[插件开发与发布](../03_develop/09_plugins.md)。
