

# 模板文件与生成产物

要告诉 Agent **怎样完成任务**，写指导文档（`guide_doc`）；要在工作区中**预先创建一组文件**，用工作区模板（`template`）；要**自动判断文件是否符合要求**，用[检查器](07_checkers.md)。三者可以分别配置。

## 工作区中的相关目录

以[两阶段文档工作流](08_mini_example.md)为例。它把项目资料和写作指南作为输入，第二阶段读取第一阶段生成的分析。运行后，工作区中的主要文件如下：

```text
output/
├── Calculator/README.md                # 项目资料
├── guide_doc/
│   ├── project_analysis_guide.md       # 分析指南
│   └── documentation_template.md       # 写作时参考的文档格式
└── documents/
    ├── Calculator_analysis.md          # 第一阶段写入
    └── Calculator_documentation.md     # 第二阶段写入
```

这里的 `documentation_template.md` 只是供 Agent 阅读的格式参考，框架不会根据它预先生成输出文件。工作流通过 `output: documents` 指定产物目录，启动时可用 `--output` 覆盖。

## guide_doc 和模板的区别

### guide_doc

`guide_doc/` 中的文件是运行时参考资料，由激活的应用和插件贡献，也可通过 `--guide-doc-path` 提供。目录参数定义基础文档集合（多个目录取最后一个），文件参数按文件名加入该集合；插件文档再按[文档复制策略](09_plugins.md#guide-doc-copy-policies)合入。阶段通过 `reference_files` 声明要用 `ReadTextFile` 阅读的文件。

guide_doc 应写清以下内容：

- 当前阶段要完成的目标、可使用的输入和允许写入的路径；
- 产物的完整格式、字段顺序、标签和证据要求；
- 一个从标题到结尾的完整参考示例；
- 失败时如何检查输入、修复产物并重新调用 `Check`。

运行时路径始终以工作区为根。例如在提示词中引用文件时写 `guide_doc/project_analysis_guide.md`，不要写本仓库的绝对路径。

### 生成模板

声明工作区模板后，UCAgent 在启动时用 Jinja2 渲染文件名和文本内容。比如，在下节的 `config.yaml` 顶层加 `template: report`，准备文件 `templates/report/{{ DUT }}.md`，内容写 `Project: {{ DUT }}`。启动命令加 `--template-dir ./templates`，目标名为 `Calculator` 时，在工作区内得到 `report/Calculator.md`，内容为 `Project: Calculator`。

模板文件里用双花括号 `{{ DUT }}`，阶段 YAML 里用单花括号 `{DUT}`。上例的模板目录 `report/` 和 Agent 写入分析文档的输出目录 `output/` 各自独立。应用工作流已声明模板目录时，不能用 `--template-dir` 换成另一个目录。

目标目录已存在时默认跳过渲染。受管任务保留已有内容。独立运行时可用 `--overwrite-template` 重新渲染。设有 `template_target` 时只覆盖模板提供的文件；未指定目标时，渲染器按模板目录名定位并替换整个目标目录。`--template-values <yaml-file>` 接收模板变量的 YAML 映射，只覆盖文件渲染使用的值，阶段配置和 Checker 规则不受影响。

应用也可以用专用工具创建文件。例如 `toffee-ut:ut` 声明 `template: null`，由 `UTProject(action="scaffold")` 初始化[单元测试工程](../04_case/toffee_ut/project.md#workspace)。

## 如何添加一个自定义 guide_doc

在工作流目录中创建文件，例如：

```text
MyWorkflow/
├── guide_doc/
│   └── project_analysis_guide.md
└── config.yaml
```

以下是在 `config.yaml` 中直接定义阶段的纯框架示例：

```yaml
applications: []
stage:
  - name: analyze_project
    desc: "分析项目"
    reference_files:
      - "{DUT}/README.md"
      - "guide_doc/project_analysis_guide.md"
    output_files:
      - "{OUT}/{DUT}_analysis.md"
    task:
      - "用 ReadTextFile 阅读 {DUT}/README.md 和 guide_doc/project_analysis_guide.md"
      - "按指南用 EditTextFile 将分析写入 {OUT}/{DUT}_analysis.md"
      - "用 Check 检查结果，修复问题后通过 SetCurrentStageJournal 记录工作，再调用 Complete"
```

准备好 `MyWorkflow/workspace/Calculator/README.md` 和上述指南，可直接用 [Mini 示例](08_mini_example.md)中的同名文件。连接模型后在 `MyWorkflow/` 中运行：

```bash
ucagent run --standalone ./workspace --dut Calculator --config ./config.yaml --guide-doc-path ./guide_doc --ui tui --loop
```

先打开 `workspace/guide_doc/project_analysis_guide.md`，确认模型读到的是预期版本。本例通过 `--guide-doc-path` 提供的同名文件在工作区已存在时不会被覆盖。修改源指南后，用新工作区重新准备输入再测试。

任务完成后打开 `workspace/output/Calculator_analysis.md`，按指南核对内容。这个例子只检查匹配文件的阅读记录和输出路径；`reference_files` 中没有匹配到文件的模式不会让检查失败。要强制要求输入存在或检查文档内容，请另加[检查器](07_checkers.md)。

## 编写模板的建议

1. 先定义机器需要检查的结构，再写解释性文字。字段名、标题级别和标签必须唯一且稳定。
2. 在完整示例中展示真实的结束状态；不要只给片段，让 Agent 自行猜测缺少的章节。
3. 明确可选章节何时出现，例如没有待办事项时，写明应省略该节还是标注“无”。
4. 模板应只描述当前生效的格式约定。格式变更时同步更新 guide_doc、任务提示、Checker、技能资产和测试。
5. 不要在模板中放 API Key、访问令牌或其他秘密；运行时快照也只保存非敏感配置。

## MiniWorkflow 示例

可运行的最小示例位于仓库的 [`examples/MiniWorkflow`](https://github.com/XS-MLVP/UCAgent/tree/main/examples/MiniWorkflow)。其中：

- `guide_doc/` 展示阶段参考文档；
- `mini.yaml` 定义两个阶段、工具和 Checker；
- `my_tools.py` 和 `my_checkers.py` 是扩展实现；
- `Makefile` 准备 `output/` 后启动 UCAgent。

先阅读 [定制开发入门](01_quick_start.md)，再运行 [Mini 示例](08_mini_example.md)。
如果需要修改工具或 Checker，分别参考[定制工具](05_customize.md)和[检查器](07_checkers.md)。
