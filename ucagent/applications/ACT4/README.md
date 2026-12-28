
# UCAgent-ACT4

UCAgent-ACT4 是 UCAgent 中面向 RISC-V 架构测试的应用。它依据指令集规范检查 ACT4 项目的测试资产，在独立工作区补缺、修复和验证，交付报告、补丁及验证记录。它不会改写输入仓库，也不会替你提交 PR。

## 从这里开始

| 你的目标 | 阅读入口 |
| --- | --- |
| 第一次运行 | [安装与首次运行](docs/quickstart.md)：直接使用选 pip，修改工具选源码安装。 |
| 补齐上游缺失的资产，或审查已有套件 | [选择 suite](docs/test-suites.md) → [配置上游任务](docs/generation.md#1-准备运行配置) → [查看运行进度](docs/run-configuration.md#读取运行进度)。 |
| 复审本地修改、只重做测试计划或恢复任务 | [本地套件审查与常见用法](docs/review.md)。 |
| 收到审核包，想判断某份 PR 能否提交 | [专家如何审核](docs/generation.md#专家如何审核)：核对问题依据、单份补丁和验证记录。 |

## 选择工作流

两个生成入口都支持生成和修复。按要测的行为选择工作流，不要只看套件名称。香山交付使用独立入口。

| 工作流 | 适合的任务 |
| --- | --- |
| `privileged-suite-generation` | 从规范生成场景型测试资产，适合状态序列、异常和特权行为；[详情](docs/generation.md) |
| `unprivileged-suite-generation` | 从规范创建或完善指令测试计划，生成无 trap 的表驱动资产；[详情](docs/generation.md#非特权指令生成) |
| `xiangshan-v3-handoff` | 为指定香山模块选择、补全并适配整核 ACT 资产，交付可追溯源码及已成功构建的 ELF；[详情](docs/xiangshan.md) |

## 让 AI agent 代为运行

在 UCAgent 仓库目录打开能执行终端命令的 AI agent（例如 Codex、OpenCode），复制下面这句话，
将 **【】中的内容**替换为自己的需求，再交给 agent 执行：

```text
请先阅读 ucagent/applications/ACT4/docs/agent-run.md，使用 UCAgent-ACT4，以 codex 后端运行【工作流：privileged-suite-generation】，为【目标：Sstc】完成任务，请创建或复用【运行配置：run-Sstc.yaml】，工作区使用【工作区：output/act4-Sstc】，资产策略为【策略：改进上游套件资产，缺失则生成；共享输入仅修复明确缺陷】。请实际启动并跟踪任务，网页面板就绪后立即把监看地址发给我；结束后告诉我完成情况、最终报告与补丁或交付包的位置，以及尚未完成的事项及原因。
```

| 替换内容 | 怎么填写 |
| --- | --- |
| **工作流** | 从上表选择一个完整工作流名。 |
| **目标** | 两个生成工作流从 [Test Suite 目录](docs/test-suites.md) 选择，如 `Sstc`、`I`、`Vx32`；香山流程填写模块名，如 `Vector`。 |
| **运行配置** | 两个生成流程的运行选择集中到这份 YAML；[示例与字段](docs/run-configuration.md)。香山交付使用自己的输入设置。 |
| **工作区** | 本次任务的独立目录；恢复已有任务时填写原工作区。 |
| **策略** | 可按类别指定本地来源；只有[四类套件资产](docs/generation.md#5-九类资产的按需补全)可以从 ISA 重新生成。香山输入见其详情。 |

用户不需要手动拼接 UCAgent 命令或逐个推进阶段；agent 按 [执行指南](docs/agent-run.md) 准备环境、
使用 Codex 后端启动任务并跟踪结果。需要模型授权或确实缺少的外部输入时，agent 会说明需要你提供什么。

## 更多说明

- [规范驱动的补全范围](docs/support-boundaries.md)：哪些缺项由工作流补全，哪些需要外部信息。
- [环境与资源复用](docs/environment.md)、[开发与维护](docs/development.md)：操作细节与维护方法。

本插件沿用仓库根目录的 [许可证](../../../LICENSE)、[贡献流程](../../../CONTRIBUTING.md)和[漏洞报告渠道](../../../SECURITY.md)。
