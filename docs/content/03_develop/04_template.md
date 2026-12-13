

# 模板文件与生成产物

模板和 guide_doc 是阶段任务的输入。它们告诉 Agent 要生成什么、使用什么格式，以及
Checker 会检查哪些条件；它们本身不是测试结果，也不能替代 Checker 或测试证据。

## 工作区中的相关目录

以 `output/` 为工作区、`toffee-ut:ut` 默认的单元测试工程 `ut_project/` 为例。下图展示初始化和运行后常见的目录：

```text
output/
├── <DUT>/                  # DUT 源码、README 和输入资料
├── guide_doc/              # 运行时复制的指导文档
├── ut_project/             # Toffee 验证工程
│   ├── docs/               # 设计与验证规格、逐例缺陷、交付总结
│   ├── dut/                # Picker 原生 DUT
│   ├── env/                # DUT 环境
│   ├── tests/              # pytest/Toffee 用例
│   └── results/            # RunToffee 托管运行的报告与证据
└── .ucagent/               # 运行配置快照、历史和状态
```

`--output` 可指定工作区内的工作流产物目录。具体文件由所选工作流和任务生成；已有工程的布局以项目登记为准。

## guide_doc 和模板的区别

### guide_doc

`guide_doc/` 中的文件是运行时参考资料，由激活的应用和插件贡献，也可通过
`--guide-doc-path` 提供。目录参数定义基础文档集合（多个目录取最后一个），文件参数按文件名加入该集合；插件文档再按[文档复制策略](09_plugins.md#guide-doc-copy-policies)合入。阶段通过 `reference_files` 声明要用 `ReadTextFile` 阅读的文件。

guide_doc 应写清以下内容：

- 当前阶段要完成的目标、可使用的输入和允许写入的路径；
- 产物的完整格式、字段顺序、标签和证据要求；
- 一个从标题到结尾的完整参考示例；
- 失败时如何检查输入、修复产物并重新调用 `Check`。

运行时路径始终以工作区为根。例如在提示词中引用文件时写
`guide_doc/ut_environment.md`，不要写本仓库的绝对路径。

### 生成模板

声明工作区模板的工作流会在启动时渲染模板文件名和文本内容。自定义工作流可设置 `template: report`，并传入 `--template-dir ./templates`；渲染器会查找 `./templates/report/`。已声明模板目录的应用工作流不能用 `--template-dir` 换成另一个目录。

目标目录已存在时默认跳过渲染；`--template-overwrite` 会重新渲染。设有 `template_target` 时只覆盖模板提供的文件；未指定目标时，渲染器按模板目录名定位并替换整个目标目录。`--template-cfg-override <yaml-file>` 接收模板变量的 YAML 映射，只覆盖文件渲染使用的值，阶段配置和 Checker 规则不受影响。

`toffee-ut:ut` 声明 `template: null`。新工程由 `UTProject(action="scaffold")` 调用 Toffee 初始化，并补齐应用提供的规格模板和运行配置；已有工程的文件会保留。

## 常见产物

单元测试工程的规格位于 `docs/spec/design/` 和 `docs/spec/verification/`，逐例缺陷与复现、试修记录位于 `docs/bugs/`，覆盖率审阅等工作记录在 `docs/reviews/`。已有 Toffee 工程可按 `workspace.json` 的登记在 `testbenches/<testbench>/` 下组织环境和测试；名称不必与 DUT 名相同。`RunToffee` 将新运行的报告、覆盖率和可用波形写入 `results/<run-id>/`，详见[仿真器与运行结果](../02_usage/15_simulators.md)。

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
      - "guide_doc/project_analysis_guide.md"
    output_files:
      - "{OUT}/{DUT}_analysis.md"
    task:
      - "用 ReadTextFile 阅读 guide_doc/project_analysis_guide.md"
      - "将分析结果写入 {OUT}/{DUT}_analysis.md"
```

假设 `MyWorkflow/workspace/Calculator/` 已准备好项目资料，在 `MyWorkflow/` 中运行：

```bash
ucagent ./workspace Calculator --config ./config.yaml --guide-doc-path ./guide_doc
```

阶段路径相对于工作区；`{DUT}`、`{OUT}` 等变量由配置解析器渲染。已匹配的参考文件未登记读取，或输出模式没有匹配到文件时，阶段检查会报告相应路径。请确认指南已复制到工作区；`reference_files` 中未匹配的模式不会让检查失败。

## 编写模板的建议

1. 先定义机器需要检查的结构，再写解释性文字。字段名、标题级别和标签必须唯一且稳定。
2. 在完整示例中展示真实的结束状态；不要只给片段，让 Agent 自行猜测缺少的章节。
3. 对可选分支明确写出何时使用，避免把“没有 Bug”“没有覆盖数据”等正常结果误写成失败。
4. 模板只描述当前契约。格式变更时同步修改 guide_doc、任务提示、Checker、技能资产和测试。
5. 不要在模板中放 API Key、访问令牌或其他秘密；运行时快照也只保存非敏感配置。

## MiniWorkflow 示例

可运行的最小示例位于仓库的 [`examples/MiniWorkflow`](https://github.com/XS-MLVP/UCAgent/tree/main/examples/MiniWorkflow)。其中：

- `guide_doc/` 展示阶段参考文档；
- `mini.yaml` 定义两个阶段、工具和 Checker；
- `my_tools.py` 和 `my_checkers.py` 是扩展实现；
- `Makefile` 准备 `output/` 后启动 UCAgent。

先阅读 [定制开发入门](01_quick_start.md)，再运行 [Mini 示例](08_mini_example.md)。
如果需要修改工具或 Checker，分别参考[定制工具](05_customize.md)和[检查器](07_checkers.md)。
