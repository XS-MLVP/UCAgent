
# 快速启动总述：以 DOCX 工作流为例

这组文档带你从空业务目录出发，生成一个“根据文字、图片和版式要求制作 DOCX 文档”的 UCAgent 工作流，接着跑一遍静态评估、问题审批和增量修复，并在图形控制台里查看全过程。重点是介绍 Workflow Builder 的用法，DOCX 生成工具本身不限于某一种实现。

## 需要的依赖

| 依赖 | 用途 | 检查命令 |
| --- | --- | --- |
| Linux 或兼容 shell 环境 | Makefile、tmux 和 UCAgent 命令运行 | `bash --version` |
| GNU Make | 统一启动构建、评估、增量和控制台 | `make --version` |
| Python 3.11 或更新版本 | 运行 UCAgent、配置程序和控制台 | `python3 --version` |
| 已安装的 UCAgent 虚拟环境 | 执行实际 Agent 流程 | `test -x "$UCAGENT_VENV/bin/python"` |
| tmux | 共享终端、构建阶段的子工作流监督和运行评估 | `tmux -V` |
| PyYAML 等 UCAgent 依赖 | 解析配置和结构化数据 | 使用 UCAgent 自身安装方式安装 |

DOCX 业务工作流最终可能会用到 `python-docx`、Pillow、LibreOffice 或字体包，但这些属于生成后工作流自身的业务依赖，会写在生成产物的 `requirements.txt`、`setup.py` 和文档里。启动 Workflow Builder 前不需要提前装好所有业务依赖。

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

`guide.md` 说明要生成怎样的工作流；`test_input/` 用来向构建流程展示输入格式并创建示例目标，并非最终业务工作流的输出目录。样例素材尽量精简、可公开、可复用，不要放真实敏感信息或大体积生产文件。

## 四步阅读顺序

1. [启动 run 构建工作流](01_build_workflow.md)：准备 DOCX 需求并生成 `workspace/task-1@workflow@ucagent@yaml/workflow/`。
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

使用默认后端时，先[在 OpenCode 中连接模型](../../../01_start/00_installation.md#3-配置模型后端)。若选 LangChain，先按[模型 API 配置](../../../02_usage/01_direct.md#1-配置模型)设置，再给 Builder 的 `make run` 和评估命令追加 `RUN_EXTRA='--backend langchain'`。增量命令已有 `RUN_EXTRA` 时，将 `--backend langchain` 加进同一对引号。

Builder 的 `setup.py` 把本机配置保存到 `.workflow_builder/local.mk`，不修改 `~/.bashrc`。后续运行时，Make 命令行的 `WS=...` 优先于保存的默认工作区。

如果模型连接依赖代理，在上面的 `python setup.py` 命令末尾加上 `--set WORKFLOW_BUILDER_PROXY_ENABLED=1 --set HTTP_PROXY="$HTTP_PROXY" --set HTTPS_PROXY="$HTTPS_PROXY"`，然后重跑配置和检查。注意先配置好不含账号密码的代理地址（启用代理时 `HTTP_PROXY` 必填）。默认配置会清掉 Make 子进程里的 HTTP、HTTPS 和 ALL_PROXY 代理变量，因此终端里能连通模型，不代表 `make run` 也能直接连通。

## 成功完成的判定

走完这组文档后，可以核对以下几项：

- `~/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml/workflow/` 已生成，里面包含配置、工具、Checker、GuideDoc、用户文档和环境脚本。
- 构建过程由实际 Agent 跑通并经过 Checker 验证，不是靠人工手写业务产物凑出来的。
- `eval/` 中保存了按评估类型分类的结构化报告，关键问题可以在控制台里审批。
- 增量流程有独立的 run id、候选目录和历史版本，修复后确定性检查能够通过。
- 能分清构建工作流的 Makefile 和生成工作流自带的 Makefile。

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

以下路径都以业务根目录 `~/work/ucagent_tasks/docx/` 为起点。第一层输入是给 Workflow Builder 看的构建需求，放在 `input/`；第二层是生成后的工作流将来要处理的业务目标，放在 `workspace/task-1@workflow@ucagent@yaml/workflow/input/<TARGET>/`。构建样例会被转成生成工作流的 `input/example/`，构建前不要手动去建整个 `workflow/`。

| 时刻 | 用户准备 | Agent 生成 |
| --- | --- | --- |
| 构建前 | `input/guide.md`、`input/test_input/` | 无 |
| 构建中 | 审查需求和 TUI | `workspace/task-1@workflow@ucagent@yaml/wfgen/`、`workspace/task-1@workflow@ucagent@yaml/workflow/` |
| 业务运行前 | 配置生成工作流；使用 `example`，或创建 `workspace/task-1@workflow@ucagent@yaml/workflow/input/<TARGET>/` | 无 |
| 业务运行后 | 审查结果 | `workspace/task-1@workflow@ucagent@yaml/workflow/task-N@<TARGET>@ucagent@yaml/output/<TARGET>/`（默认输出根目录） |

## 建议保留的运行记录

第一次跑新业务时，建议记下开始时间、工作区、tmux session、UCAgent 版本、当前阶段、阶段失败次数和最终返回码。如果某个阶段卡了超过十分钟，再补充记下最近的工具调用和目标文件时间戳——这能帮你快速区分正常长生成、Checker 重试、上下文空转和模型连接异常。

## 快速启动不代表跳过验收

进入 `~/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml/workflow`，首次使用时先运行 `make configure`。生成工作流的 `.workflow/local/environment.yaml` 与 Builder 的 `.workflow_builder/local.mk` 分开保存。接着按[构建后的检查](01_build_workflow.md#6-构建结束后的检查)依次执行 `make configure-check`、`make check` 和 `make check_example`。真跑完整业务时，Checker 还会重新打开生成的 DOCX，校验文档结构和报告。
