
# UCAgent-ACT4

UCAgent-ACT4 是 UCAgent 的架构测试应用，帮助 AI 从规范生成 RISC-V ACT4 测试资产、审查并修复已有资产，以及为香山 Kunminghu V3 准备测试交付包。
工作流负责资源复用、工具准备和分阶段检查，最终给出报告、补丁或交付包，并说明未验证范围与遗留问题。

## 安装与使用

准备 Bash、Python 3.11+ 和 Git。**以下两种方式二选一**，不要在同一虚拟环境混装。
只安装 `UCAgent` 不会安装本应用，也不会提供 `act4-run` 和 `act4-status`。

### 方式一：通过 pip 安装，直接使用

在自己的项目目录执行。pip 从 GitHub 的 `act4` 分支安装应用，并自动从 PyPI 安装兼容的 UCAgent 及依赖，无需手动克隆仓库。

```bash
python3 -m venv ~/.venvs/ucagent-act4
source ~/.venvs/ucagent-act4/bin/activate
repo=https://github.com/XS-MLVP/UCAgent.git
app=ucagent/applications/ACT4
python -m pip install "git+$repo@act4#subdirectory=$app"
```

新终端进入同一项目目录，执行 `source ~/.venvs/ucagent-act4/bin/activate`，无需重新安装。

### 方式二：从源码安装，便于修改和调试

```bash
git clone -b act4 https://github.com/XS-MLVP/UCAgent.git
cd UCAgent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e . -e ./ucagent/applications/ACT4
```

已有 `act4` 分支源码时，直接进入仓库根目录，从创建虚拟环境开始。两个 `-e` 分别让主程序和应用使用本地源码。
修改 Python 代码后重新启动进程即可；修改依赖或命令入口后重新执行最后一行。新终端在仓库根目录执行 `source .venv/bin/activate`。

### 检查安装并运行

两种方式使用相同的命令。`ucagent --validate-plugin act4` 应列出应用 `act4` 的工作流，最后一条命令应显示当前虚拟环境中的两个命令路径。

```bash
ucagent --version
ucagent --validate-plugin act4
command -v act4-run act4-status
```

以 `Zicfiss` 影子栈测试为例，在当前目录新建 `run.yaml`。`workspace` 的相对路径从配置文件所在目录算起，请为新任务使用独立目录。

```yaml
schema_version: 1
suite: Zicfiss
workflow: privileged-suite-generation
workspace: output/act4-first
```

**终端 A：预览配置。** 核对目标、工作流和工作区。预览不会创建工作区，也不会调用模型。

```bash
act4-run run.yaml --print-command
```

确认 `codex` 命令可用且已授权后，在终端 A 正式启动，并保持终端打开：

```bash
act4-run run.yaml
```

**终端 B：查看进度。** 激活同一环境，进入 `run.yaml` 所在目录。这里传入的是工作区目录，不是配置文件：

```bash
act4-status output/act4-first
```

运行完成后查看 `output/act4-first/act4_assets/final.md` 和同目录的 `Zicfiss-expert-review.zip`。
更多选项见[运行配置](docs/run-configuration.md)。以下两个生成工作流都使用 `act4-run`；香山交付使用[独立入口](docs/xiangshan.md)。

## 选择工作流

两个生成入口都包含审查和增量修复；香山交付保持独立。按生成机制选择入口。

| 工作流 | 适合的任务 |
| --- | --- |
| `privileged-suite-generation` | 从规范生成场景型测试资产，适合状态序列、异常和特权行为；[详情](docs/generation.md) |
| `unprivileged-suite-generation` | 从规范创建或完善指令测试计划，生成无 trap 的表驱动资产；[详情](docs/generation.md#非特权指令生成) |
| `xiangshan-v3-handoff` | 为指定香山模块选择、补全并适配 ACT 资产，交付可追溯源码和 ELF；[详情](docs/xiangshan.md) |

## 一句话开始

在 UCAgent 仓库目录打开能执行终端命令的 AI agent（例如 Codex、OpenCode），复制下面这句话，
将 **【】中的内容**替换为自己的需求，再交给 agent 执行：

```text
请先阅读 ucagent/applications/ACT4/docs/agent-run.md，使用 UCAgent-ACT4，以 codex 后端运行【工作流：privileged-suite-generation】，为【目标：Sstc】完成任务，请创建或复用【运行配置：run-Sstc.yaml】，工作区使用【工作区：output/act4-Sstc】，资产策略为【策略：默认改进上游已有资产，缺失则生成】。请实际启动并跟踪任务，网页面板就绪后立即把监看地址发给我；结束后告诉我完成情况、最终报告与补丁或交付包的位置，以及尚未完成的事项及原因。
```

| 替换内容 | 怎么填写 |
| --- | --- |
| **工作流** | 从上表选择一个完整工作流名。 |
| **目标** | 两个生成工作流从 [Test Suite 目录](docs/test-suites.md) 选择，如 `Sstc`、`I`、`Vx32`；香山流程填写模块名，如 `Vector`。 |
| **工作区** | 本次任务的独立目录；恢复已有任务时填写原工作区。 |
| **运行配置** | 两个生成流程的运行选择集中到这份 YAML；[示例与字段](docs/run-configuration.md)。 |
| **策略** | 默认改进上游资产；可逐类指定本地输出目录或从 ISA 重生成。香山输入见其详情。 |

用户不需要手动拼接 UCAgent 命令或逐个推进阶段；agent 按 [执行指南](docs/agent-run.md) 准备环境、
使用 Codex 后端启动任务并跟踪结果。需要模型授权或确实缺少的外部输入时，agent 会说明需要你提供什么。

## 更多说明

- [本地套件审查与常见用法](docs/review.md)：复审已有资产、混用本地与上游来源、补缺、重做计划或续跑。
- [Test Suite 完整目录](docs/test-suites.md)：可选目标及名称说明。
- [规范驱动的补全范围](docs/support-boundaries.md)：哪些缺项由工作流补全，哪些需要外部信息。
- [环境与资源复用](docs/environment.md)、[开发与维护](docs/development.md)：操作细节与维护方法。

本插件沿用仓库根目录的 [许可证](../../../LICENSE)、[贡献流程](../../../CONTRIBUTING.md)和[漏洞报告渠道](../../../SECURITY.md)。
