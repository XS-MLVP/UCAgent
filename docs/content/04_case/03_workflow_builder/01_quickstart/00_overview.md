
# 快速启动总述：以 DOCX 工作流为例

本组文档带领用户从空业务目录开始，生成一个“根据文字、图片和版式要求生产 DOCX 说明文档”的 UCAgent 工作流，然后执行静态评估、审批问题、运行增量修复，并通过图形化控制台观察全过程。案例重点是 Workflow Builder 的使用方式，不负责规定 DOCX 生成工具的唯一实现。

## 需要的依赖

| 依赖 | 用途 | 检查命令 |
| --- | --- | --- |
| Linux 或兼容 shell 环境 | Makefile、tmux 和 UCAgent 命令运行 | `bash --version` |
| GNU Make | 统一启动构建、评估、增量和控制台 | `make --version` |
| Python 3.11 或更新版本 | 运行 UCAgent、配置程序和控制台 | `python3 --version` |
| 已安装的 UCAgent 虚拟环境 | 执行实际 Agent 流程 | `test -x "$UCAGENT_VENV/bin/python"` |
| tmux | 共享终端、构建阶段的子工作流监督和运行评估 | `tmux -V` |
| PyYAML 等 UCAgent 依赖 | 解析配置和结构化数据 | 使用 UCAgent 自身安装方式安装 |

DOCX 业务工作流最终可能使用 `python-docx`、Pillow、LibreOffice 或字体包，但这些属于生成工作流的业务依赖，应由生成产物的 `requirements.txt`、`setup.py` 和文档声明。Workflow Builder 启动前不要求预装所有未来业务依赖。

## 开始前应存在的文件

```text
docx/                       # 本例的业务根目录
└── input/
    ├── guide.md
    └── test_input/
        ├── content.md
        ├── document_requirements.md
        └── assets/
```

`guide.md` 描述要生成怎样的工作流；`test_input/` 是给构建流程理解输入契约和创建示例目标使用的样例，不是最终业务工作流的输出目录。样例素材应尽量小、可公开、可重复使用，不应包含真实秘密或大体积生产文件。

## 四步阅读顺序

1. [启动 run 构建工作流](01_build_workflow.md)：准备 DOCX 需求并生成 `workspace/workflow/`。
2. [启动评估工作流](02_evaluate_workflow.md)：分别审查工具、Checker、流程和环境。
3. [启动增量工作流](03_incremental_workflow.md)：只处理已批准问题和用户建议。
4. [使用构建与评估控制台](04_console.md)：阅读报告、批量审批、查看构建设计和版本。

## 环境配置

以下假设源码位于 `~/work/UCAgent`，案例业务根目录为 `~/work/ucagent_tasks/docx`。路径不同请替换，并在配置时确认 Python 和工作区。

在 Workflow Builder 目录执行：

```bash
cd ~/work/UCAgent/examples/workflow_builder
export UCAGENT_HOME="$HOME/work/UCAgent"
export UCAGENT_VENV="$UCAGENT_HOME/.venv"
source "$UCAGENT_VENV/bin/activate"
python setup.py --non-interactive --set UCAGENT_HOME="$UCAGENT_HOME" --set UCAGENT_VENV="$UCAGENT_VENV" \
  --set PYTHON="$UCAGENT_VENV/bin/python" --set WS="$HOME/work/ucagent_tasks/docx/workspace"
make configure-check
make configure-show
```

配置模型连接的方法见[直接使用](../../../02_usage/01_direct.md#1-配置模型)。Builder 的 `setup.py` 把本机配置保存到 `.workflow_builder/local.mk`，不修改 `~/.bashrc`。后续运行时，Make 命令行的 `WS=...` 优先于保存的默认工作区。

## 成功完成的判定

完成本组文档后，应能确认以下事实：

- `~/work/ucagent_tasks/docx/workspace/workflow/` 存在，包含配置、工具、Checker、GuideDoc、用户文档和环境设施。
- 构建过程不是通过人工代写业务产物“伪造通过”，各阶段由实际 Agent 完成并被 Checker 验证。
- `eval/` 中存在按评估类型保存的结构化报告，关键问题可以在控制台审批。
- 增量流程有独立 run id、候选目录和历史版本，修复后确定性检查通过。
- 用户可以区分构建工作流的 Makefile 与生成工作流自己的 Makefile。

![构建工作区常见结构](../resource/build_workspace_structure.png)

## 推荐安装顺序

Workflow Builder 需要 UCAgent 源码和可用的 Python 环境。先完成[源码安装](../../../01_start/00_installation.md#路径-b源码安装)，再配置本目录。使用其他虚拟环境时，把 `UCAGENT_VENV` 改为该环境的实际路径，并在交互配置中确认 `PYTHON`。基础系统工具可以按发行版安装，例如 Ubuntu/Debian 使用：

```bash
sudo apt-get update
sudo apt-get install -y make tmux python3 python3-venv
cd ~/work/UCAgent
test -x .venv/bin/python
```

LibreOffice、字体等业务依赖在运行业务工作流前按生成工作流的环境说明安装；其中的 `requirements.txt` 列出 Python 依赖。

## 本案例的两层输入

以下路径以业务根目录 `~/work/ucagent_tasks/docx/` 为起点。第一层输入是给 Workflow Builder 的构建需求，位于 `input/`；第二层是生成工作流将来处理的业务目标，位于 `workspace/workflow/input/<TARGET>/`。构建样例会被转换为生成工作流的 `input/example/`，但用户不应在构建前手工创建整个 `workflow/`。

| 时刻 | 用户准备 | Agent 生成 |
| --- | --- | --- |
| 构建前 | `input/guide.md`、`input/test_input/` | 无 |
| 构建中 | 审查需求和 TUI | `workspace/wfgen/`、`workspace/workflow/` |
| 业务运行前 | 配置生成工作流；使用 `example`，或创建 `workspace/workflow/input/<TARGET>/` | 无 |
| 业务运行后 | 审查结果 | `workspace/workflow/output/<TARGET>/`（默认输出根目录） |

## 建议保留的运行记录

第一次跑新业务时记录构建开始时间、工作区、tmux session、UCAgent 版本、当前阶段、阶段失败次数和最终返回码。若某阶段超过十分钟，再记录最近工具调用和目标文件时间戳。这些信息能帮助区分正常长生成、Checker重试、上下文空转和模型连接异常。

## 快速启动不代表跳过验收

进入 `~/work/ucagent_tasks/docx/workspace/workflow`，首次使用时执行 `make configure`。生成工作流的 `.workflow/local/environment.yaml` 与 Builder 的 `.workflow_builder/local.mk` 分开保存。接着按[构建后的检查](01_build_workflow.md#6-构建结束后的检查)依次执行 `make configure-check`、`make check` 和 `make check_example`。完整业务运行还需由 Checker 重新打开 DOCX 并验证结构和报告。
