
# 按任务选择应用

先根据目标产物选好应用，再进入对应的应用指南挑工作流。同一份源码既能用来生成设计文档，也可以用来跑验证测试，两项工作互不干扰。

| 想做什么 | 准备什么 | 从这里进入 |
| --- | --- | --- |
| 在真实 DUT 上验证行为，或接手测试与缺陷 | RTL 和独立需求，或已有 Toffee 工程、CASE | [ToffeeUT 单元验证](toffee_ut/overview.md) |
| 生成 UVM 测试平台，运行回归并补测覆盖缺口 | RTL、设计规格和 VCS 或 Verilator | [UniUVM 功能验证](uniuvm.md) |
| 用 SVA 检查属性，分析反例 | 可独立编译的 RTL、时钟复位和环境约束 | [Formal 形式化验证](formal.md) |
| 从源码提炼接口、行为和验证计划 | 通用 RTL，或香山源码及对应 RTL | [RTL2Spec 文档生成](00_rtl2spec.md) |
| 独立审查一条 RTL 指控 | `case.json` 和登记的文本证据 | [RCA v1 审查](https://github.com/XS-MLVP/UCAgent/tree/main/ucagent/applications/RCA) |
| 主动补证、跨报告归并和 RTL 反事实验证 | `analysis.json`、原始报告与证据，可附 `trial.json` | [RCA 调查与复算](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RCA/docs/workflows.md) |
| 实现模块或比较性能、功耗、面积和时序 | 单元需求与规格，或目标仓库和任务说明 | [DesignWithPPA 设计与优化](design_with_ppa.md) |
| 生成 RISC-V 测试资产或准备香山交付包 | Test Suite 标识或目标模块、运行配置 | [ACT4 架构测试](act4.md) |

如果想把业务需求和样例输入组装成新的工作流，可以参考仓库里的 [Workflow Builder](03_workflow_builder/00_index.md) 开发示例，它有独立的 [Make 入口](03_workflow_builder/01_quickstart/00_overview.md)。

## 确认应用可用

先在准备运行任务的 Python 环境中检查应用是否就绪（以 ToffeeUT 为例）：

```bash
ucagent apps
ucagent plugin validate toffee-ut
```

第一条命令会列出当前环境已发现的应用 ID；把第二条里的 `toffee-ut` 换成目标 ID，即可查看它的默认工作流 `default_workflow` 和可用工作流 `workflows`。其中 ToffeeUT 已内置在框架安装包里，表中其余应用需要源码加载或单独安装。启动前记得先确认模型可用，并按对应指南备齐所需工具。

## 选择一次任务要运行的工作流

直接启动时，`ucagent run <SOURCE> --app toffee-ut` 会走应用的默认入口；如果想显式指定，可以写成 `ucagent run <SOURCE> --app toffee-ut:ut`。使用时把尖括号及里面的占位文字换成实际路径和 DUT 名称，配置里的 `{WORKSPACE}`、`{DUT}`、`{OUT}` 则会在任务运行时自动展开。

显式指定其他工作流会覆盖默认流程。如果需要把上游产物交给下游任务，先确认接收方所需的输入，再参照[工作流接力](../02_usage/12_workflow_handoff.md)配置；如果只是继续没跑完的任务，直接[恢复原任务](../02_usage/00_lifecycle.md)即可。
