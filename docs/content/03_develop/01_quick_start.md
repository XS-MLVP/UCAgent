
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
      - "用 CountWords 核对字数，调用 Check 并修复问题。通过后用 SetCurrentStageJournal 记录阶段日志，再调用 Complete"
    reference_files: &analysis_inputs
      - "{PROJECT}/README.md"
      - "guide_doc/project_analysis_guide.md"
    output_files:
      - "{OUT}/{PROJECT}_analysis.md"
    checker:
      - name: analysis_inputs_check
        clss: "my_checkers.RequiredInputsChecker"
        args:
          files: *analysis_inputs
      - name: word_count_check
        clss: "my_checkers.WordCountChecker"
        args:
          file_path: "{OUT}/{PROJECT}_analysis.md"
          word_min: 500
          word_max: 2000
      - name: required_sections_check
        clss: "my_checkers.RequiredSectionsChecker"
        args:
          file_path: "{OUT}/{PROJECT}_analysis.md"
          required_sections: [项目基本信息, 功能概述, 技术特性, 使用场景, 分析总结]
      - name: markdown_format_check
        clss: "my_checkers.MarkdownFormatChecker"
        args:
          file_path: "{OUT}/{PROJECT}_analysis.md"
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

示例中的 `my_tools.CountWords` 可以直接导入并无参实例化。编写自己的工具时，继承 `UCTool`，用 Pydantic `BaseModel` 定义参数，并在 `_run` 中实现具体逻辑。

先参考[定制工具](05_customize.md)中的完整实现，验证本地调用和 MCP schema 转换，再在 `ex_tools` 中注册。只调整任务和文档规范时，可以使用已有工具，无需新建工具类。

## 4. 定义验收

本例按 `guide_doc/project_analysis_guide.md` 编写中文分析。指导文档告诉模型怎样写，下面四个 Checker 决定哪些错误会被自动拦截：

| Checker | 验收条件 |
| --- | --- |
| `RequiredInputsChecker` | 两份必读资料都存在、可读且非空。`*analysis_inputs` 复用上面的 `reference_files` 列表。 |
| `WordCountChecker` | 中文字符和英文单词合计 500–2000 个。 |
| `RequiredSectionsChecker` | 五个指定的二级标题按顺序各出现一次。缺少「技术特性」时，即使字数达标也会返回 `REQUIRED_SECTIONS_INVALID`。 |
| `MarkdownFormatChecker` | 逐行拒绝字面量 `\n`，包括代码块中的示例。 |

这些检查不判断一级标题或内容是否准确。验收时还要对照 README 核实技术描述。

自定义 Checker 必须验证真实产物，在失败时说明位置、期望条件和修复动作。完整可用的文件存在性检查示例见[自定义 Checker](07_checkers.md)，不要用无条件返回 `True` 的占位实现验收阶段。

## 5. 编写 guide_doc 和技能

在 guide_doc 中写清当前阶段的产物格式，并附上完整示例。引用指导文件时使用运行时相对路径，如 `guide_doc/project_analysis_guide.md`。如果使用技能：

- `SKILL.md` 第一行必须是 `---`，frontmatter 至少含 `name` 和 `description`；
- 脚本放在 `scripts/`，通过 `RunSkillScript` 执行；
- `RunSkillScript` 会为 Python 脚本自动配置与当前 UCAgent 一致的导入路径。脚本可用 `load_runtime_config(workspace)` 读取已解析的运行配置；
- 启用技能后，阶段启动时会检查 `skill_list` 中每项对应的目录和 `SKILL.md`。默认情况下，缺少任意一项都会阻止启动，`Complete` 也会校验技能使用记录；
- 如果技能只提供辅助说明，可设置 `force_use_skill: false`，这样即使技能缺失也会跳过。关闭技能后，阶段会退回普通工具和 Checker 来完成，详见[技能配置与验证](../02_usage/08_skill.md)。

## 6. 启动自定义工作流

完成[源码安装](../01_start/00_installation.md#路径-b源码安装)和[模型连接](../01_start/00_installation.md#3-配置模型后端)。保存 `quickstart.yaml` 后，在仓库根目录执行下列命令。新练习使用空工作区；若目录已存在，换一个名字。

```bash
cd examples/MiniWorkflow
mkdir quickstart_workspace
cp -r Calculator quickstart_workspace/
cd quickstart_workspace
PYTHONPATH=.. python3 ../../../ucagent.py run --standalone . --dut Calculator \
  --config ../quickstart.yaml \
  --guide-doc-path ../guide_doc/ \
  --backend opencode --ui tui
```

`PYTHONPATH=..` 让 Python 能导入上一级目录的 `my_tools` 和 `my_checkers`。`--guide-doc-path` 把指导文件带入工作区。这里先不加 `--loop`，在 TUI 底部逐条输入：

1. `task_status`：确认只有一个阶段 `analyze_project`。若有两个阶段，核对 `--config`。仓库中的 `make test` 检查的是自带的 `mini.yaml`。
2. `list_checkers`：确认本阶段加载了第 4 节的四个 Checker。再用 `tool_list CountWords` 检查自定义工具。
3. `loop`：让模型读取资料、撰写分析并调用 `Check`。预检通过后，Agent 记录阶段日志并调用 `Complete`。

待 `task_status` 显示阶段已完成，用编辑器打开当前工作目录下的 `documents/Calculator_analysis.md`，对照 README 检查五个章节。若要新增第二个阶段复用分析结果，参见 [Mini 示例](08_mini_example.md)。
