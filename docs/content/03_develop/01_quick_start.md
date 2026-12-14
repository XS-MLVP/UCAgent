
# 定制开发入门

从一个阶段开始：让 Agent 读取 Calculator 的 README，写一份分析，并用 Checker 验收。定制工作流时常用四类资源：

- **工作流配置**：定义阶段顺序、任务、参考文件、输出和 Checker；
- **工具**：让 Agent 能读取、计算、测试或调用领域服务；
- **guide_doc/模板**：规定输出结构、标签和证据格式；
- **Checker**：用确定性规则验收阶段产物。

下面的一阶段配置复用 [Mini 示例](08_mini_example.md)的输入、工具和指导文件。

## 1. 最小目录

```text
examples/MiniWorkflow/
├── Calculator/README.md
├── guide_doc/project_analysis_guide.md
├── my_tools.py
├── my_checkers.py
└── quickstart.yaml          # 使用下方配置创建
```

只需新增 `quickstart.yaml`；工具、Checker 和输入使用仓库里的现有文件。

## 2. 工作流配置

将以下配置保存为 `examples/MiniWorkflow/quickstart.yaml`：

```yaml
applications: []
output: documents

ex_tools:
  - "my_tools.CountWords"

template_overwrite:
  PROJECT: "Calculator"
  DOC_GEN_LANG: "中文"

mission:
  name: "{PROJECT} 文档生成"
  prompt:
    system: "你是一位技术文档工程师。"

stage:
  - name: analyze_project
    desc: "分析项目"
    task:
      - "使用 ReadTextFile 阅读 {PROJECT}/README.md 和 guide_doc/project_analysis_guide.md"
      - "用 {DOC_GEN_LANG} 撰写分析，通过 EditTextFile 写入 {OUT}/{PROJECT}_analysis.md"
      - "使用 CountWords 核对字数，并用 SetCurrentStageJournal 记录阶段日志后调用 Complete"
    reference_files:
      - "{PROJECT}/README.md"
      - "guide_doc/project_analysis_guide.md"
    output_files:
      - "{OUT}/{PROJECT}_analysis.md"
    checker:
      - name: word_count_check
        clss: "my_checkers.WordCountChecker"
        args:
          file_path: "{OUT}/{PROJECT}_analysis.md"
          word_min: 500
          word_max: 2000
```

字段说明：

- `applications: []` 让这个配置只使用框架，不加载默认应用 ToffeeUT。
- `ex_tools` 注册外部工具类的完整导入路径。
- `template_overwrite` 提供 `{PROJECT}` 等自定义模板值；`output` 指定工作区内的产物目录，对应 `{OUT}`，可以用 `--output` 覆盖。
- `mission.prompt.system` 为整个任务提供系统提示。
- `stage` 按顺序列出阶段，也可以嵌套 `stage` 子阶段。
- `reference_files` 和 `output_files` 使用工作区相对路径；用 `ReadTextFile` 读取参考文件才能登记阅读记录。
- `checker[].args` 传给 Checker 构造函数，框架另外传入当前配置 `cfg`。`extra_args` 用于实例化后添加新属性，不能覆盖已有属性。

配置加载和列表替换规则见[工作流配置](03_workflow.md)。

## 3. 提供工具

示例中的 `my_tools.CountWords` 可以直接导入和无参实例化。编写自己的工具时，继承 `UCTool`，用 Pydantic `BaseModel` 定义参数，并在 `_run` 中实现工具的功能。

先参考[定制工具](05_customize.md)中的完整实现，验证本地调用和 MCP schema 转换，再在 `ex_tools` 中注册。只调整任务和文档规范时，可以使用已有工具，无需新建工具类。

## 4. 定义验收

示例按配置和指导文档要求编写中文分析。`WordCountChecker` 验收 500–2000 字，字数按中文字符和英文单词的总和计算。需要检查标题或其他业务规则时，再添加对应 Checker，例如 Mini 中的 `RequiredSectionsChecker`。

自定义 Checker 必须验证真实产物，在失败时说明位置、期望条件和修复动作。完整可用的文件存在性检查示例见[自定义 Checker](07_checkers.md)，不要用无条件返回 `True` 的占位实现验收阶段。

## 5. 编写 guide_doc 和技能

在 guide_doc 中写清当前阶段的产物格式，并附上完整示例。引用指导文件时使用运行时相对路径，如 `guide_doc/project_analysis_guide.md`。如果使用技能：

- `SKILL.md` 第一行必须是 `---`，frontmatter 至少含 `name` 和 `description`；
- 脚本放在 `scripts/`，通过 `RunSkillScript` 执行；
- `RunSkillScript` 为 Python 脚本准备与当前 UCAgent 一致的导入路径。脚本可用 `load_runtime_config(workspace)` 读取已解析的运行配置；
- 启用技能且阶段的 `skill_list` 非空时，`Complete` 默认要求技能使用记录；设置 `force_use_skill: false` 可将技能设为可选。技能关闭或目录不存在时，阶段仍应能用普通工具和 Checker 完成。

## 6. 启动自定义工作流

先完成[源码安装](../01_start/00_installation.md#路径-b源码安装)，并按[直接使用](../02_usage/01_direct.md#1-配置模型)配置 LangChain 模型。保存 `quickstart.yaml` 后，从仓库根目录执行：

```bash
cd examples/MiniWorkflow
make test
mkdir -p quickstart_workspace
cp -r Calculator quickstart_workspace/
cd quickstart_workspace
PYTHONPATH=.. python3 ../../../ucagent.py . Calculator \
  --config ../quickstart.yaml \
  --guide-doc-path ../guide_doc/ \
  --backend langchain --tui --loop
```

在仓库中，`make test` 装配的是自带的 `mini.yaml`，验证示例工具、Checker 和 Markdown 格式检查。后面的 `ucagent` 命令才加载新建的 `quickstart.yaml`。`PYTHONPATH=..` 让工作区外的 `my_tools` 和 `my_checkers` 可导入；`--guide-doc-path` 把指导文件带入工作区。分析文档生成在 `quickstart_workspace/documents/Calculator_analysis.md`。

启动后，可用 `task_status`、`current_tips` 和 `tool_list` 查看进度和工具。`Check` 可用于预检；记录阶段日志后，用 `Complete` 执行最终验收。两阶段配置和外部 Code Agent 的连接方式见 [Mini 示例](08_mini_example.md)。
