
# MiniWorkflow：项目文档生成示例

本示例读取 `Calculator/README.md`，分两阶段生成中文项目分析和使用文档，展示 UCAgent 的工作流配置、工具、指导文件和 Checker。示例只处理 Markdown，不需要 Picker 或 RTL 仿真器。

## 运行

先安装 UCAgent、激活对应 Python 环境，并按[直接使用](https://ucagent.open-verify.cc/content/02_usage/01_direct/#1-配置模型)配置 LangChain 模型。在本目录执行：

```bash
make test
make run ARGS="--backend langchain --loop"
```

在仓库中，`make test` 使用 pytest 在临时目录装配两个阶段，检查工具、输入、字数、标题和换行，无需模型。独立复制本目录后，`make test` 只检查工具和检查器导入。`make clean` 只删除本目录的 `output/`。`make run` 在 `output/` 下新建编号任务并启动 TUI。续跑用 `ucagent resume task-1 --root output`。保留 `--backend langchain` 并省略 `--loop` 时，可在 TUI 中手动输入 `loop` 开始。

Makefile 优先使用仓库内的 `ucagent.py`，独立复制本目录后则使用已安装的 `ucagent` 命令。它会把本目录加入 `PYTHONPATH`，供配置导入 `my_tools` 和 `my_checkers`。

需要手动连接外部 Code Agent 时使用：

```bash
make run ARGS="--mcp full --backend=codex"
```

在 UCAgent 控制台输入 `mcp_server_status`，等 `state` 为 `ready`，在 `endpoint.url` 末尾加 `/mcp`。在另一个终端进入启动时显示的编号任务目录，配置 Codex 连接该地址。需要用完整文件工具组中的 `EditTextFile` 写入产物；连接方法见 [MCP 接入](https://ucagent.open-verify.cc/content/01_start/03_mcp_mode/#33-手动双终端接入以-codex-为例)。

## 阶段和结果

| 阶段 | 产物（相对于编号任务目录） | 验收 |
| --- | --- | --- |
| `analyze_project` | `documents/Calculator_analysis.md` | 500–2000 字、实际换行 |
| `generate_documentation` | `documents/Calculator_documentation.md` | 800–3000 字、四个必需章节、实际换行 |

字数按中文字符和英文单词的总和计算。用 `ReadTextFile` 阅读参考文件，基于 Calculator 的 README 写作。可用 `Check` 预检；每个阶段用 `SetCurrentStageJournal` 记录日志后，再调用 `Complete` 验收并推进。

```bash
cat output/task-1@Calculator@ucagent@yaml/documents/Calculator_analysis.md
cat output/task-1@Calculator@ucagent@yaml/documents/Calculator_documentation.md
```

## 修改入口

- `mini.yaml`：`stage` 定义阶段，`checker` 定义验收；构造参数放在 `checker[].args` 中。
- `my_tools.py`：`CountWords` 统计字数，`ExtractSections` 提取标题。
- `my_checkers.py`：`RequiredInputsChecker` 核对必读资料，`WordCountChecker` 检查字数，`RequiredSectionsChecker` 按顺序精确匹配必需标题，`MarkdownFormatChecker` 检查是否把换行误写成字面量 `\n`。自定义 Checker 的构造函数需要接收 `cfg`。
- `guide_doc/`：[项目分析指南](guide_doc/project_analysis_guide.md)和[项目文档模板](guide_doc/documentation_template.md)。
- `Calculator/README.md`：输入项目说明。

例如要处理 `MyProject/`，先确保该目录包含 `README.md`，更新 `mini.yaml` 中的 `template_overwrite.PROJECT` 和 `un_write_dirs`，再执行 `make run PROJECT=MyProject ARGS="--backend langchain --loop"`。

完整教程及配置字段见 [Mini 示例](../../docs/content/03_develop/08_mini_example.md)。
