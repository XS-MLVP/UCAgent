
# 启动 run 构建工作流

下文假设构建任务编号为 task-1，增量任务编号为 task-2。请替换为 Master 实际输出的目录。评估时选择已停止的构建任务。

本节从零准备 DOCX 案例输入，并用监督模式运行 Workflow Builder。以下命令假设 UCAgent 仓库位于 `~/work/UCAgent`，业务根目录为 `~/work/ucagent_tasks/docx`。

## 1. 准备业务需求

先创建业务输入目录：

```bash
mkdir -p ~/work/ucagent_tasks/docx/input/test_input/assets
```

创建 `~/work/ucagent_tasks/docx/input/guide.md`，至少写清目标、输入、输出、工具、Checker、文档和验收。可采用以下最小示例并继续补充业务细节：

```markdown

# DOCX 说明文档工作流需求

## 目标

生成一个工作流，读取某个目标目录中的 Markdown 正文、图片和文档要求，输出可交付的 DOCX、处理报告和结构化检查结果。

## 输入

- `input/<TARGET>/content.md`：正文和标题层级。
- `input/<TARGET>/document_requirements.md`：纸张、页边距、字体、页眉页脚、目录和图片要求。
- `input/<TARGET>/assets/`：正文引用的本地图片。

## 输出

- `output/<TARGET>/document.docx`
- `output/<TARGET>/generation_report.json`
- `output/<TARGET>/validation_report.json`

## 工具与检查

工具负责解析需求、规划文档结构、生成 DOCX 和读取生成结果。Checker 检查输入完整性、DOCX 可打开、必需章节、图片、样式及报告字段。工具失败时必须返回结构化错误，不能留下伪成功文件。

## 文档与环境

提供完整用户文档、开发者文档、`requirements.txt`、`setup.py`、`Makefile`、示例输入及 `make check`、`make check_example`、`make run` 入口。
```

上面只是最小骨架。写正式需求时，尽量把每个工具的输入输出、异常处理、Checker 核验依据和业务验收标准写具体，否则 Agent 在第一阶段就得自己做很多设计决定。

## 2. 准备样例输入

在 `~/work/ucagent_tasks/docx/input/test_input/` 放入较小但完整的案例：

```text
test_input/
├── content.md
├── document_requirements.md
└── assets/
    └── architecture.png
```

将本页的[样例正文](#sample-body)保存为 `test_input/content.md`。在同一目录创建 `document_requirements.md`，例如：

```markdown
使用 A4 纵向纸张，四边页边距 2.5 cm。保留一级和二级标题，按两级标题生成目录。
正文用宋体，缺失时改用 Noto Serif CJK SC，并在生成报告中记录字体选择。
表格首行加粗，页脚居中显示页码。图片保留替代文字，等比缩放到不超过 15 cm 宽。
缺少引用的图片时停止生成，在检查报告中列出缺失路径。成功时输出 document.docx。
```

使用本页后面的样例正文时，可以复制文档截图作为 `assets/architecture.png`：

```bash
assets=~/work/UCAgent/docs/content/04_case/03_workflow_builder/resource
cp "$assets/workflow_builder_running.png" \
  ~/work/ucagent_tasks/docx/input/test_input/assets/architecture.png
```

## 3. 检查环境

首次使用时先按[环境配置](00_overview.md#环境配置)保存 Builder 的源码、虚拟环境和工作区路径到 `.workflow_builder/local.mk`。在新终端中，以下命令沿用已设置的路径；若使用自定义路径，请将默认值改为配置时的路径：

```bash
export UCAGENT_HOME="${UCAGENT_HOME:-$HOME/work/UCAgent}"
export UCAGENT_VENV="${UCAGENT_VENV:-$UCAGENT_HOME/.venv}"
cd "$UCAGENT_HOME/examples/workflow_builder" || exit 1
source "$UCAGENT_VENV/bin/activate" || exit 1
make configure-check
inputs="$HOME/work/ucagent_tasks/docx/input"
for file in guide.md test_input/content.md test_input/document_requirements.md test_input/assets/architecture.png; do
  test -s "$inputs/$file" || echo "Missing or empty: $inputs/$file"
done
```

`make configure-check` 应通过，循环应没有输出。出现 `Missing or empty` 时，先补齐对应文件。需要代理时按[环境配置](00_overview.md#环境配置)启用。

## 4. 启动监督模式

直接启动 TUI：

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" run
```

`run` 默认附带 `--loop`，Agent 会自动领取并推进任务。想在另一个终端旁观，可以在 tmux 里执行同一条命令（见下文）。监督模式下不要替 Agent 手写业务文件；如果连续失败，去查母工作流的输入约定、指导文档和 Checker。

![Workflow Builder 运行界面](../resource/workflow_builder_running.png)

## 5. 观察进度

第一个阶段在 `workspace/task-1@workflow@ucagent@yaml/wfgen/` 中生成 `requirements_manifest.yaml`、`input_example_manifest.yaml` 和 `workflow_implementation_plan.md`。第二个阶段生成 `workflow_build.yaml`，随后在 `workspace/task-1@workflow@ucagent@yaml/workflow/` 生成工程骨架并逐步补齐。计划中的阶段记录只追加本阶段内容，保留前序记录。

每隔一段时间检查：

```bash
find ~/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml/wfgen -maxdepth 1 -type f -print
find ~/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml/workflow -maxdepth 2 -type f | head
```

单次模型调用耗时长不用急着中断。真正需要排查的信号是：连续多次失败、同一项检查反复跑但文件时间戳毫无变化、上下文连续被压缩，或者直接抛出了异常堆栈。

## 6. 构建结束后的检查 {#6-构建结束后的检查}

下面切换到生成的项目。先检查它的 README 中列出的系统依赖，例如本例的中文字体。如果工作流通过 LibreOffice 渲染页面，再确认它已安装。Python 依赖以生成的 `requirements.txt` 为准。首次配置时，`setup.py` 会写入独立的 `.workflow/local/environment.yaml` 并更新 `Makefile` 和 `ucagent_setup.sh` 的配置区。

```bash
export UCAGENT_HOME="${UCAGENT_HOME:-$HOME/work/UCAgent}"
export UCAGENT_VENV="${UCAGENT_VENV:-$UCAGENT_HOME/.venv}"
source "$UCAGENT_VENV/bin/activate" || exit 1
cd ~/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml/workflow || exit 1
python -m pip install -r requirements.txt
python3 setup.py --non-interactive --set ucagent_home="$UCAGENT_HOME" \
  --set ucagent_venv="$VIRTUAL_ENV" --set python="$VIRTUAL_ENV/bin/python"
make configure-check
make check
make check_example
```

**需要代理时**，生成项目使用自己的配置，不读取 Builder 的 `.workflow_builder/local.mk`。设置 `HTTP_PROXY` 和 `HTTPS_PROXY`，在上面的 `python3 setup.py` 命令后追加 `--set proxy_enabled=true --set http_proxy="$HTTP_PROXY" --set https_proxy="$HTTPS_PROXY"` 再运行配置和检查。生成的启动脚本会清除 `ALL_PROXY`。

`make configure-check` 验证本机设置，`make check` 运行静态检查和单元测试，`make check_example` 只检查示例输入。三项通过仍不代表已生成 DOCX。

**改用 LangChain 时**，生成项目的 `make run` 不读取 Builder 的 `RUN_EXTRA`。在当前终端加载[模型 API 配置](../../../02_usage/01_direct.md#1-配置模型)，在生成项目的 `config.yaml` 中按以下层级设置 `key_name`。合并到已有的 `common.agent`，保留 `loop_settings` 等其他字段：

```yaml
common:
  agent:
    backend:
      key_name: langchain
```

在生成项目目录执行 `python -m ucagent config explain agent.backend.key_name --role single --config ./config.yaml`，确认 `agent.backend.key_name` 的值为 `langchain`，再运行 `make check`。下文的 `example` 换成生成项目的实际示例名。

在当前目录按生成的 README 确认示例名。若目录是 `input/example/`，执行 `make run TARGET=example`，也可以按[运行评估](02_evaluate_workflow.md#运行评估)验证。在生成项目中执行 `ucagent tasks --root .` 查找本次任务编号。进入相应的 `task-N@example@ucagent@yaml/` 目录，打开 `output/example/document.docx`，对照 `generation_report.json` 和 `validation_report.json` 核对表格、图片和字体。失败时保留返回码和日志。

## 常见失败

- `missing guide file`：`WS` 应指向业务根目录下的 `workspace/`，而不是业务根目录。
- TUI 没有自动开始：确认启动的是 Builder 的 `run`，且没有清空 `RUN_LOOP_ARGS`。
- `make run` 会新建编号任务。在生成项目的根目录使用 `ucagent resume TASK --root .` 续跑已停止的任务。打包和增量评估均排除编号任务目录。
- 引用文件不存在：看看 workflow build spec 是不是把后续阶段才生成的文件提前写成了当前引用。
- 阶段反复失败：先看 TUI 中 Checker 的准确描述，再查 `workflow_implementation_plan.md` 的“问题与处理”。

## 可直接使用的样例正文 {#sample-body}

`input/test_input/content.md` 可以包含：

```markdown

# Workflow Builder 使用说明

## 目标

本文档向第一次使用 UCAgent 的工程师说明工作区、生成、评估和增量修复流程。

## 操作步骤

1. 准备需求和样例输入。
2. 启动构建工作流并观察阶段。
3. 运行静态评估并审批问题。

## 结果表

| 动作 | 主要结果 |
| --- | --- |
| 构建 | workflow/ |
| 评估 | eval/*.json |

![工作流架构](assets/architecture.png)
```

## tmux 启动与查看

先在 tmux 中启动，再从另一个终端只读观察：

```bash
tmux new-session -s ucagent_workflow_builder -c "$HOME/work/UCAgent/examples/workflow_builder"
# 在 tmux 中执行：
make WS="$HOME/work/ucagent_tasks/docx/workspace" run
# 在另一个终端执行：
tmux attach -t ucagent_workflow_builder -r
```

只读 attach 不会把按键传给 TUI。要停掉运行，切回可写会话，在 UCAgent 里输入 `stop` 并等进程彻底退出；`Ctrl+C` 只会取消前台操作，TUI 里按 `q` 也只是退出界面。别直接删掉 tmux session，以免任务继续在后台运行。

## 阶段观察表

| 观察结果 | 判断 | 下一步 |
| --- | --- | --- |
| 工具调用持续变化，文件增加 | 正常执行 | 继续监督 |
| 同一 Checker 失败 1–2 次且内容变化 | Agent 正在修复 | 暂不干预 |
| 同一错误连续多次，文件无变化 | 可能是规则或指导文档有问题 | 检查阶段 GuideDoc 和 Checker |
| 出现模型流异常后自动 retry | 外部调用中断 | 观察重试是否恢复 |
| 压缩后立即再次全文读取 | 上下文策略问题 | 限制读取并修母指导 |

## 产物抽查顺序

构建完成后，建议按这个顺序抽查：先看 `workflow_implementation_plan.md` 是否覆盖全部阶段和问题记录，再看 `workflow_build.yaml` 里的工具和 Checker 有没有比原始需求细化到位。接着核对 `workflow/` 的对外文件、config 注册项、开发者文档的源码分析和环境入口，最后再跑 Make 验收。先查设计再跑验收，可以省掉设计有明显缺漏时反复跑耗时检查的工夫。
