
# UCAgent 用户手册

这本手册介绍怎样用现有应用完成任务。先按目标选择应用，再按它的要求准备项目资料和工具。运行中可以查看进度、补充要求，结束后到任务工作区查看文件和报告。

## 从哪里开始？

- **第一次体验 UCAgent**：[安装并连接大语言模型](01_start/00_installation.md)，跟随[快速开始](01_start/first_verification.md)用内置应用 ToffeeUT 完成一次单元验证。教程提供输入文件，最后带你[核对报告](01_start/first_verification.md#read-delivery)。
- **已经有明确目标**：[按任务选择应用](04_case/applications.md)，查看对应的输入、工具要求和运行方法。可以直接从自己的项目开始。
- **接着做上次的任务**：打开[原任务工作区](02_usage/15_workspaces.md)，查找任务并[恢复执行](02_usage/00_lifecycle.md)。

## 运行和管理任务

| 现在要做什么 | 从哪里开始 |
| --- | --- |
| 确定如何启动 | [选择运行模式](01_start/01_modes_overview.md) · [用自然语言提交任务](02_usage/13_global_agent.md) · [连接外部 AI 助手](01_start/03_mcp_mode.md) |
| 查看进度、补充要求或恢复中断的任务 | [任务生命周期](02_usage/00_lifecycle.md) · [终端界面](02_usage/04_tui.md) · [人工介入](02_usage/02_assit.md) |
| 把一项任务的结果交给下一项，或同时处理多个项目 | [工作流接力](02_usage/12_workflow_handoff.md) · [并发运行](04_case/01_multirun.md) · [批处理](04_case/02_batchrun.md) |
| 管理多个项目和运行环境 | [启动 Web Master](01_start/04_master_mode.md) · [集群部署](02_usage/11_docker_swarm.md) |
| 查参数和可用工具 | [命令行参数](02_usage/03_option.md) · [工具列表](03_develop/06_tool_list.md) |
| 模型没有回复、任务停住或检查失败 | [按症状排查](02_usage/14_troubleshooting.md) · [常见问题](02_usage/05_faq.md) |

## 应用指南

- 设计与文档：[根据源码生成设计说明](04_case/00_rtl2spec.md) · [实现和优化设计](04_case/design_with_ppa.md)
- [ToffeeUT 单元验证](04_case/toffee_ut/overview.md)：[验证自己的电路](01_start/02_normal_mode.md) · [接手已有工程](04_case/toffee_ut/adopt.md) · [核对交付报告](01_start/06_summary.md) · [排查失败](04_case/toffee_ut/failures.md)
- [UniUVM 功能验证](04_case/uniuvm.md) · 规划用例、生成 UVM 测试平台、运行回归和定向补测
- 其他测试与分析：[形式化验证](04_case/formal.md) · [RISC-V 架构测试](04_case/act4.md)

了解平台、应用和工作流之间的关系，见[认识 UCAgent](01_start/05_architecture.md)。要定义自己的工作流，请转到[开发者手册](03_develop/00_index.md)。
