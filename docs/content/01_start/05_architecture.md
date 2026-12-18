---
hide: [navigation]
---

# 认识 UCAgent

**UCAgent 是一个让 AI 按团队的工作流程完成任务的平台。** 你提供目标和项目资料，AI 助手（Agent）在项目里读文件、写文档、改代码或运行程序。你可以看到它做到了哪一步，打开它生成的文件，也可以在关键步骤参与决策。

## 已经有了大模型，为什么还需要 UCAgent？

让 AI 完成任务需要接入**大语言模型**。模型理解你的要求，根据项目里的具体情况决定怎么做。比如，同样是写一份设计文档，不同项目的接口、功能和限制都要重新分析。

但团队对这份工作的要求往往是固定的：必须读哪些资料、用哪个模板、检查哪些内容、哪一步要请人确认。**UCAgent 让团队把这些要求定义一次，在不同项目里反复执行。**

例如，在[项目文档工作流](../03_develop/08_mini_example.md)中，AI 先阅读项目说明，写出分析，再根据分析编写使用文档。即使模型说“已完成”，如果实际文件里缺少规定的“使用方法”一节，UCAgent 也会指出缺项，让 AI 补齐后再提交。内容是否准确，仍需对照项目本身判断。

## 应用、工作流和任务是什么关系？

- **应用**解决一类问题。它可以提供专业工具、参考资料、模板和多套工作流。
- **工作流**是一套可复用的做法。它规定工作分几个阶段、每个阶段要交付什么，以及怎样才算完成。
- **任务**是一次具体的执行。同一套工作流用在两个项目上，就是两个任务，各有自己的进度、文件和运行记录。

UCAgent 负责运行这些工作流。任务可以由一个 AI 助手执行，也可以由多个助手分工协作。你可以在终端或浏览器里查看进度、补充要求、审批结果，或从中断处继续。

## 我可以用它做什么？

**使用现成应用。** 目前的应用主要面向芯片研发。例如，[RTL2Spec](../04_case/00_rtl2spec.md) 能从源码整理设计文档，[DesignWithPPA](../04_case/design_with_ppa.md) 能实现设计并比较不同方案，[ToffeeUT](../04_case/toffee_ut/overview.md) 能编写和运行单元测试。进入[用户手册](../user.md)，按想得到的结果选择应用。

## 选择工作流

应用是安装和发现的单位，一个应用可以提供多个工作流。工作流标识为 `应用ID:工作流名`，例如 `toffee-ut:ut`。先查看当前环境的应用与帮助：

```bash
ucagent --list-apps
ucagent toffee-ut --help
```

当前源码默认将新单任务指向 `toffee-ut:ut`（可通过用户配置覆盖）；pip 安装版以帮助输出和可用工作流为准。首次运行时建议直接写明应用前缀 `ucagent toffee-ut ...`，这样会选用该应用的默认工作流。例如下面两条命令等价（假设已按[普通模式](02_normal_mode.md)准备好 `workspace/task-1@Adder@toffee-ut@ut`）：

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --agent-mode single \
  --backend opencode --mcp-server --mcp-server-port -1 --tui --loop
```

```bash
ucagent workspace/task-1@Adder@toffee-ut@ut Adder --application toffee-ut:ut --agent-mode single \
  --backend opencode --mcp-server --mcp-server-port -1 --tui --loop
```

命令行显式指定工作流后会直接运行所选流程，不会先跑一遍默认 UT。需要调整工作流参数时，通过 `--config <file>` 传入项目配置覆盖即可，不用把整份框架配置复制出来改。

### 首次验证与已有工程

框架 wheel 内置 ToffeeUT。

| 标识 | 适用任务与输入 |
| --- | --- |
| `toffee-ut:ut` | 首次验证优先选它：提供 RTL、设计要求与验证目标；流程覆盖规划、规格与检查点、测试环境和用例、原生构建与仿真、覆盖率复盘和交付 |

ToffeeUT 的主验证之外还附带了几个专项入口，平时上手不用先跑它们：

| 标识 | 前提与边界 |
| --- | --- |
| `toffee-ut:adopt` | 盘点已有工程中与任务有关的资产，提出范围和复验计划并等待人工确认；不构建或执行测试 |
| `toffee-ut:review` | 已有运行记录与登记的失败 CASE；复跑原用例并记录复核，不修改 RTL |
| `toffee-ut:fix` | 已有验收通过的复现记录，且操作者明确授权试修；在隔离副本中试修与复验，不替代全量回归 |
| `toffee-ut:bug_review` | 从报告准备独立调试工作区；依赖独立插件环境的 `toffee-ut prepare-review`，框架主包的新手路径不提供此辅助命令 |

要续跑已有任务，只需保持工作区、DUT、工作流、配置和输出目录和上次一致；如果换了工作流，就会开启一个新任务。想基于现有的 ToffeeUT 工程重跑时，可参考 [ToffeeUT 用户指南](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md)先备份进度，再加 `--no-history` 启动。

### 扩展应用与 Global 选择

Formal（形式化验证）、RTL2Spec（RTL 设计文档）、DesignWithPPA（设计与 PPA 迭代）和 ACT4（RISC-V 测试套件）随源码仓库提供，不在框架 wheel 中分发。使用前除了安装或配好插件搜索路径，还要准备好各自依赖的 EDA 工具和模型——能被 `--list-apps` 列出只表示插件已发现，具体安装和环境要求见[应用与插件](../03_develop/09_plugins.md)。

Global 是自然语言任务入口，打开后不会擅自启动默认 UT。你可以在对话里直接点名应用（例如“用 ToffeeUT 验证……”）；如果没指定工作流，新的单元验证任务会优先选用 `toffee-ut:ut`，续跑任务则沿用原来的工作流。目录和任务选择规则见 [Global Agent](../02_usage/13_global_agent.md)。

## 配置与启动入口

- `ucagent/setting.yaml` 提供后端、工具和启动等全局默认设置。
- 框架语言配置提供公共提示和默认应用；工作流基线由所选应用提供。
- 用户配置、工作区配置、项目 `--config` 和 CLI 覆盖共同决定本次运行的配置，加载顺序见[工作流配置](../03_develop/03_workflow.md#3-配置加载和模板变量)。
- 源码仓库的 `Makefile` 封装工作区准备和 CLI 命令；通过 pip 安装后，可以直接使用 `ucagent` 命令。

简单来说，TUI 和 Web 是你操作 UCAgent 的界面，后端负责和模型通信，真正决定阶段顺序和验收规则的是工作流——换用哪种界面都不会改变验收标准。如果想扩展框架本身，可以继续看[架构与工作原理](../03_develop/02_architecture.md)。

**把团队自己的方法固化下来。** 如果团队里已经有成熟的操作规范、脚本和审核要求，完全可以把它们组合成工作流，打包成应用交给同事复用。[开发者手册](../03_develop/00_index.md)会从一个只处理文档的例子带你起步。
