
# 两阶段示例：生成项目文档

`examples/MiniWorkflow/` 用两个阶段展示自定义工作流：第一个阶段读取 Calculator 的 README 并写出分析，第二个阶段用这份分析编写使用文档。示例只处理 Markdown，不依赖 RTL 编译或仿真。

## 1. 目录和输入

```text
examples/MiniWorkflow/
├── Calculator/README.md
├── guide_doc/
│   ├── project_analysis_guide.md
│   └── documentation_template.md
├── mini.yaml
├── my_tools.py
├── my_checkers.py
└── Makefile
```

`mini.yaml` 中的 `applications: []` 让任务直接使用框架，`output: documents` 指定产物目录。Makefile 使用 `output/` 作为管理根，第一次运行时产物默认位于 `examples/MiniWorkflow/output/task-1@Calculator@ucagent@yaml/documents/`。需要更改产物目录时，可在 `ARGS` 中加 `--output <name>`。

## 2. 运行

完成[源码安装](../01_start/00_installation.md#路径-b源码安装)，激活虚拟环境，沿用[开发入门](01_quick_start.md)中配置好的 OpenCode。下面从仓库根目录运行。`make test` 用 pytest 检查阶段装配和 Markdown 格式；`make run` 每次创建新任务。续跑用 `ucagent resume task-1 --root output`。

```bash
python -m pip install pytest
cd examples/MiniWorkflow
make test
make run ARGS="--backend opencode --loop"
```

如果要通过 [LangChain 直连模型](../02_usage/01_direct.md#1-配置模型)，把 `--backend opencode` 换成 `--backend langchain`。Makefile 复制 Calculator 资料，设置 Python 导入路径并启动 UCAgent。下面是手动启动的等效命令，在 `examples/MiniWorkflow/` 的空工作区上使用，和 `make run` 二选一：

```bash
PYTHONPATH=. python3 ../../ucagent.py run ./Calculator --root ./output \
  --config ./mini.yaml \
  --guide-doc-path ./guide_doc/ \
  --stream --ui tui --backend opencode --loop
```

省略 `--loop` 时，可在 TUI 中输入 `loop` 开始。`PYTHONPATH=.` 用于导入当前目录的 `my_tools` 和 `my_checkers`，Makefile 会自动加入该路径。

要在另一终端手动连接 Codex 时，改用：

```bash
make run ARGS="--mcp full --backend=codex"
```

该命令不自动进入模型循环。另一个终端先进入启动时打印的编号任务目录（例如 `examples/MiniWorkflow/output/task-1@Calculator@ucagent@yaml/`），再按 [MCP 接入](../01_start/03_mcp_mode.md#33-手动双终端接入以-codex-为例)配置并启动 Codex。Mini 的任务要求使用 `EditTextFile`，因此这里启用完整 MCP 文件工具。

也可以复制整份 `MiniWorkflow/` 到其他目录运行。如果副本找不到仓库里的 `ucagent.py`，`make run` 会改用已安装的 `ucagent`，而 `make test` 只检查部分工具和 Checker 能否导入；即便副本仍引用到原仓库，pytest 跑的也还是原目录的用例。要验证副本中的改动，请在副本目录执行 `make run` 并核对两个阶段及生成的产物。

## 3. 工作流做了什么

阶段 `analyze_project`：

1. 读取 `Calculator/README.md` 和 `guide_doc/project_analysis_guide.md`；
2. 生成 `documents/Calculator_analysis.md`（相对于 workspace）；
3. 使用 `CountWords` 提供统计信息；
4. 用 `WordCountChecker` 验收 500–2000 字。`MarkdownFormatChecker` 逐行查找字面量 `\n`，连代码块也会检查。若报告 `MARKDOWN_ESCAPED_NEWLINE`，按返回的文件名和行号定位；示例中确实需要展示转义序列时，应调整检查器规则并补测试。

阶段 `generate_documentation`：

1. 读取分析文档和 `guide_doc/documentation_template.md`；
2. 生成 `documents/Calculator_documentation.md`（相对于 workspace）；
3. 使用 `ExtractSections` 查看标题层级；
4. 用 `WordCountChecker` 验收 800–3000 字，用 `RequiredSectionsChecker` 按顺序精确核对「项目概述」「功能说明」「技术架构」「使用方法」四个二级标题，各出现一次，再用 `MarkdownFormatChecker` 检查换行。

用 `ReadTextFile` 读取参考文件，用 `EditTextFile` 写入产物。工具路径相对当前任务工作区。`reference_files` 核对匹配文件的阅读记录，`RequiredInputsChecker` 另行检查必读文件存在、可读且非空。按 `Check` 返回的诊断修复；每个阶段都要先用 `SetCurrentStageJournal` 记录日志，再调用 `Complete` 验收并推进。

## 4. 查看结果

```bash
cat output/task-1@Calculator@ucagent@yaml/documents/Calculator_analysis.md
cat output/task-1@Calculator@ucagent@yaml/documents/Calculator_documentation.md
```

本例的字数按中文字符与英文单词的总和计算；各阶段的通过范围由 `mini.yaml` 中的 Checker 参数指定。

## 5. 修改示例

### 增加阶段

例如，在 `mini.yaml` 的 `stage` 列表末尾追加一段，复用上一阶段的产物：

```yaml
- name: summarize_documentation
  desc: "总结项目文档"
  task:
    - "使用 ReadTextFile 读取 {OUT}/{PROJECT}_documentation.md"
    - "使用 EditTextFile 写入 {OUT}/{PROJECT}_summary.md"
    - "使用 SetCurrentStageJournal 记录阶段日志后调用 Complete"
  reference_files:
    - "{OUT}/{PROJECT}_documentation.md"
  output_files:
    - "{OUT}/{PROJECT}_summary.md"
```

这个阶段会核对参考文件的阅读记录和输出路径。要检查摘要字数或内容，再添加相应的 Checker。

### 增加工具

在 `my_tools.py` 中定义继承 `UCTool` 的类，用 Pydantic 模型定义 `args_schema`，然后在 `mini.yaml` 的 `ex_tools` 中注册完整导入路径。新文件工具应使用工作区路径和读写策略，见[定制工具](05_customize.md#文件路径与权限)。

### 增加 Checker

在 `my_checkers.py` 中继承 `Checker`。构造函数先调用 `super().__init__()`，并能接收框架传入的 `cfg`（如使用 `**kwargs`）。在 `do_check` 中返回 `(bool, result)`，失败结果应包含稳定的 `error_code`、具体的 `error` 和 `next_action`。最后在阶段的 `checker` 列表中填入类的导入路径和参数。

示例检查器的失败结果包含稳定错误码、具体产物和下一步动作。新增失败分支时保持同一结构，并用失败输入验证 `Check` 返回的 `failure_summary` 能指出下一步。

## 6. 进一步学习

- [定制开发入门](01_quick_start.md)：从零搭建配置、工具和 Checker。
- [工作流配置](03_workflow.md)：阶段、模板变量、批处理和阶段索引。
- [定制工具](05_customize.md)：本地工具和 MCP schema。
- [检查器](07_checkers.md)：生命周期、诊断和批任务约定。
- [插件开发与发布](09_plugins.md)：把工作流资源封装为可安装插件。
