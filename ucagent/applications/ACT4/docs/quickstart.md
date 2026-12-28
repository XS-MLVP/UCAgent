
# 安装与首次运行 UCAgent-ACT4

准备 Bash、Python 3.11+、Git 和可访问 GitHub、Python 包索引的网络。只安装 UCAgent 不包含本应用，也不会提供 `act4-run` 和 `act4-status`。以下两种安装方式**任选一种**，不要在同一环境混装。

## 通过 pip 安装

只使用工具时，在自己的项目目录执行。pip 从 `act4` 分支安装应用并解析 UCAgent 及其他依赖，无需手动克隆仓库。

```bash
python3 -m venv ~/.venvs/ucagent-act4
source ~/.venvs/ucagent-act4/bin/activate
repo=https://github.com/XS-MLVP/UCAgent.git
app=ucagent/applications/ACT4
python -m pip install "git+$repo@act4#subdirectory=$app"
```

新开终端时，回到同一项目目录，执行 `source ~/.venvs/ucagent-act4/bin/activate` 即可。

## 从源码安装

需要修改或调试工具时，将 UCAgent 和应用都安装为可编辑版本。已有 `act4` 分支源码时，进入仓库根目录，从创建环境开始。

```bash
git clone -b act4 https://github.com/XS-MLVP/UCAgent.git
cd UCAgent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e . -e ./ucagent/applications/ACT4
```

新终端在仓库根目录执行 `source .venv/bin/activate`。修改 Python 代码后重启进程；修改依赖或命令入口后重新执行最后一行。

## 检查安装

```bash
ucagent --version
ucagent --validate-plugin act4
command -v act4-run act4-status
```

应能看到 `act4` 的工作流和当前环境中的两个命令路径。找不到命令时，先核对虚拟环境和 `python -m pip show ucagent-act4` 的安装位置。

## 第一次运行

以审查上游影子栈套件 `Zicfiss` 为例。它需要设置状态并检查异常，选择特权工作流。在项目目录保存 `run.yaml`：

```yaml
schema_version: 1
suite: Zicfiss
workflow: privileged-suite-generation
workspace: output/act4-first
```

`workspace` 相对配置文件所在目录解析。新任务用新目录。省略 `assets` 会检查已有资产并尝试补缺、修复；这不是只读审查，改动保存在工作区副本中。换目标时查[套件目录](test-suites.md)和[上游任务示例](generation.md#1-准备运行配置)。

**终端 A：先预览。** 核对 `configuration` 中的套件、工作流、工作区及九类资产策略。预览不会创建工作区、下载资产或调用模型。

```bash
act4-run run.yaml --print-command
```

**终端 A：正式启动。** 确认 `codex` 命令可用并已授权，然后执行下列命令，保持终端打开。工具会按任务需要[准备或复用资源](environment.md)，首次运行可能需要下载工具和源码。

```bash
act4-run run.yaml
```

**终端 B：查进度。** 激活相同的虚拟环境，进入 `run.yaml` 所在目录。工作区创建后，把工作区路径而非 YAML 文件名传给 `act4-status`：

```bash
act4-status output/act4-first
```

查看[预览截图、网页监看与进度字段](run-configuration.md)。若任务中断，先确认进程已停止，再按[续跑说明](review.md#7-续跑与重新审查)处理。

## 查看结果

`all_completed: true` 表示工作流阶段完成，不代表所有测试通过或所有场景都已覆盖。打开 `act4-status` 返回的 `workspace` 下的 `act4_assets/`，例如 `output/act4-first/task-1@Zicfiss@act4@privileged-suite-generation/act4_assets/`：

- 自己核对：打开 `final.md`，先看结论和限制，再看资产清单和 **PR index**。无需改动时可以没有 PR。
- 交给同事：发送 `Zicfiss-expert-review.zip`。按[专家审核步骤](generation.md#专家如何审核)核对单份补丁的验证证据。
