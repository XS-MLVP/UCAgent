
# 工作流配置

本页的阶段配置适用于共用的验收引擎；模型直接调用 `Check` / `Complete` 的示例以 single 为前提。multi 的工具调用者与提交边界见 [角色工具矩阵](../02_usage/11_multi_agent.md#role-tool-matrix)。

工作流由一组按顺序执行的阶段组成。每个阶段描述任务、参考文件、预期产物和 Checker；Agent 可调用 `Check` 查看反馈，再用 `Complete` 执行最终验收并推进。阶段失败时应先按 Checker 的诊断修复，再重试。

完成阶段前须用 `SetCurrentStageJournal` 记录工作摘要、产物、检查结果及未解决事项。`Check` 通过但尚无 journal 时会提示先填写；`Complete` 缺少 journal 时直接返回，不运行 Checker。补齐后再调用 `Complete`，继续执行最终验收和适用门禁。

## 1. 单元测试工作流示例

例如，在准备好的 `./workspace` 中用 `ucagent toffee-ut ./workspace Adder` 新建单元测试任务，选择默认工作流 `toffee-ut:ut`。下表按该工作流 YAML 的顺序列出 21 个顶层阶段。运行时会先排列子阶段，再排列有自身门禁的父阶段；仅用于分组的父阶段不占运行时索引。`--skip`、`hmcheck_set` 和 `GoToStage` 使用本次运行的 `task_status` 或 `Status` 中的索引。

| 顶层索引 | 阶段 | 默认状态 |
| ---: | --- | --- |
| 0 | `requirement_analysis_and_planning` | 执行 |
| 1 | `dut_function_understanding` | 执行 |
| 2 | `functional_specification_analysis`：行为组、要求、检查点、逐行映射子阶段 | 无输入文档时跳过逐行映射 |
| 3 | `functional_specification_refine` | 执行 |
| 4 | `static_bug_analysis` | 执行 |
| 5 | `dut_wrapper_implementation`：DUT 创建、pytest fixture | 执行 |
| 6 | `coverage_model_implementation`：覆盖组、覆盖点和批量实现 | 执行 |
| 7 | `test_environment_implementation`：env、Bundle、Mock 和 fixture | 默认跳过人工审核与 Mock 子阶段 |
| 8 | `basic_api_implementation` | 执行 |
| 9 | `reference_model_implementation` | `runtime_options.ut_reference_model=true` 时执行 |
| 10 | `reference_model_fixture_imp` | `runtime_options.ut_reference_model=true` 时执行 |
| 11 | `basic_api_functional_test` | 执行 |
| 12 | `create_test_case_templates` | 执行 |
| 13 | `comprehensive_verification_and_bug_analysis`：批量实现测试用例 | 执行 |
| 14 | `refine_test_cases_based_on_functional_points` | 执行 |
| 15 | `static_bug_validation` | 执行 |
| 16 | `generate_random_test_cases` | 执行 |
| 17 | `line_coverage_analysis_and_improvement` | `runtime_options.ut_line_coverage` 默认为 `null`，此时仅 Verilator、VCS 启用 |
| 18 | `verification_review_and_summary` | 执行 |
| 19 | `record_and_report_bugs` | 执行 |
| 20 | `follow_up_failed_cases` | `runtime_options.ut_case_followup` 为 `reproduce` 或 `fix` 时执行 |

人工环境规格审核、人工环境实现审核和 Mock 阶段分别由 `runtime_options.ut_human_env_spec_review`、`runtime_options.ut_human_env_review`、`runtime_options.ut_mock_components` 控制，默认关闭。没有文档时生成的候选要求保持 inferred/open；阶段存在或被跳过不代表已验证。Formal 等独立应用工作流按自己的阶段验收。

## 2. 阶段字段

下面复用 [Mini 示例](08_mini_example.md)的参考文档和 Checker；运行时需按该示例设置 `PYTHONPATH` 和 `--guide-doc-path`。

```yaml
stage:
  - name: analyze_project
    desc: "分析项目并生成报告"
    task:
      - "用 ReadTextFile 阅读 {DUT}/README.md 和 guide_doc/project_analysis_guide.md"
      - "将结果写入 {OUT}/{DUT}_analysis.md"
    reference_files:
      - "{DUT}/README.md"
      - "guide_doc/project_analysis_guide.md"
    output_files:
      - "{OUT}/{DUT}_analysis.md"
    checker:
      - name: word_count
        clss: "my_checkers.WordCountChecker"
        args:
          file_path: "{OUT}/{DUT}_analysis.md"
          word_min: 200
    skill_list: []
    force_use_skill: false
    skip: false
```

- `name`：稳定的阶段标识。LLM 建议过滤、历史记录和日志都使用它。
- `desc`：阶段标题；可以包含由 Checker 提供的模板变量。
- `task`：给 Agent 的任务列表。应写清输入、动作、输出格式和完成标准。
- `reference_files`：工作区相对路径或文件匹配模式。`Check` 和 `Complete` 要求通过 `ReadTextFile` 登记当前阶段的每个匹配文件；后端原生读取不计入。必须存在的输入还应由 Checker 验证，因为未匹配到文件的模式不会产生阅读记录要求。
- `output_files`：工作区相对路径或文件匹配模式。每个模式都要匹配到路径；通过 Checker 后，`Check` 和 `Complete` 都会检查该字段。
- `checker`：按顺序执行的验证门，遇到未通过的 Checker 时停止。所有适用门禁通过后，`Complete` 才能推进。
- `stage`：子阶段列表。父阶段有 Checker、参考文件或输出文件时，排在其子阶段之后验收；否则只作分组。
- `skip`：默认跳过阶段及其子阶段，仍保留对应的运行时条目；`ignore: true` 会直接省略整棵子树。
- `need_human_check`：通过 Checker 后等待人工审核。
- `skill_list`：当前阶段的专用技能。技能启用且列表非空时，`Complete` 默认要求经验证的使用证据：列出并读取技能后，登记实际使用，或在当前 `Check` 通过后填写不适用理由。`force_use_skill: false` 使这些技能可选。

### 阶段历史中的文件与链接

阶段历史保存产物树中的普通文件和软链接本身。目录软链接不会被递归展开；文件链接、悬空链接、绝对链接及外部链接均保存原始目标字符串，历史差异与文件展示也显示该字符串。链接目标位于产物树内时，其真实路径正常归档；外部目标不会自动加入快照，因此保存链接不证明目标可用或命令执行通过。同步根目录及其父路径必须为真实目录，源和目标不能重叠。归档期间应避免其他进程同时修改产物树。

## 3. 配置加载和模板变量 {#3-配置加载和模板变量}

配置按以下顺序加载，后面的层覆盖前面的层：

1. `ucagent/setting.yaml`
2. `~/.ucagent/setting.yaml`
3. `ucagent/core/locales/<lang>.yaml`
4. 任务工作流基线：由 `applications` 选择的应用工作流，或 `workflow_config_file` 指定的文件；该层追加 `mission.prompt.system`、`mission.prompt.tips.always` 和 `mission.prompt.tips.random`
5. 工作区 `./.ucagent/setting.yaml`
6. `--config` 指定的文件（未指定时会查找 `config.yaml`）
7. CLI 参数和 `--override`

用户配置按启动目录、`~/.ucagent/`、包内 `ucagent/launcher/presets/<lang>/` 的顺序查找；相对 `--config` 路径不以工作区为基准。未指定 `--config` 且找不到 `config.yaml` 时，直接使用其他配置层。显式指定的文件必须存在。源码与安装包使用相同的搜索规则，不额外搜索包的父目录；需要读取其他位置的配置时传入明确路径。

`applications` 是启动期应用选择列表，详见[应用选择与组合](09_plugins.md#application-selection)。语言层默认 `[toffee-ut]`。纯框架运行时，省略应用前缀和 `--application`，在工作区配置或 `--config` 文件中写 `applications: []`，或传 `--override 'applications=[]'`。显式 CLI 应用列表会替换配置列表。

`workflow_config_file` 是选择文件基线的配置键或 API 参数，建议传绝对路径，不能同时选择另一应用工作流。任务启动入口和 `resolve_task_configuration` 先在 `ucagent/core/locales/` 下查找相对路径，再从 `ucagent` 包的父目录解析，并支持下文的跨应用引用。直接调用 `get_config(workflow_config_file=...)` 时，相对路径按进程当前目录解析。

列表字段（尤其是 `stage`、`checker`、`reference_files`）由后层整体替换。需要复用已有阶段时，可以用下文的 `ref` 和 `expand` 组成所需的完整列表。

项目根在发现工作区配置前确定，默认 `<启动目录>/workspace`；显式 `--config` 仍遵循上述搜索规则。运行中的工作流 `{WORKSPACE}` 指实际执行目录：single 为项目根，multi 为 Super 工作区。更换项目根不会改变 `{OUT}` 的名称。详见[项目工作区](../02_usage/15_workspaces.md)。

常用模板变量：

| 变量 | 含义 |
| --- | --- |
| `{DUT}` | DUT 子目录名 |
| `{OUT}` | 工作区下的输出目录，ToffeeUT 默认 `ut_project` |
| `{WORKSPACE}` | 当前工作区绝对路径 |
| `{GUIDE_DOC}` | 工作区运行时 `guide_doc` 路径 |
| `{DOC_GEN_LANG}` | 文档语言，来自模板配置 |

`{OUT}` 优先取 `--output`，其次取合并配置中的 `output`（通常由工作流声明），最后回退为 `output`。更改本次任务的输出路径请使用 `--output`。

环境变量替换发生在 YAML 加载时，例如 `$(PROJECT_LABEL: demo)`；`{DUT}` 和 `{OUT}` 等模板变量在配置解析时渲染。运行时应读取已解析的配置值。

### UCAgent 验证子进程沙箱

默认情况下，验证命令在本机运行。启用 `sandbox.enabled` 后，`RunBashCommand`、Skill 脚本和 Bash 检查器通过 `SandboxExecutor` 执行。应用程序自行启动的验证进程仍在本机运行。

在 `~/.ucagent/setting.yaml`、工作区外的可信启动配置文件或启动覆盖项中设置沙箱。运行中的 Agent 在宿主进程内保存策略。工作区内的运行快照无法更改策略。

```yaml
sandbox:
  enabled: true
  backend: docker
  image: "ghcr.nju.edu.cn/xs-mlvp/ucagent:latest"
  network_mode: bridge
```

启用后，每个顶层命令使用一个临时容器；该命令启动的子进程沿用当前容器，避免嵌套 Docker。任务工作区以读写方式挂载；位于工作区外的 UCAgent 和已选插件 Python 源码根目录以只读方式挂载。容器根文件系统只读，临时目录使用 tmpfs，并移除 Linux capabilities。`bridge` 保留容器的出站网络访问；将 `network_mode` 设为 `none` 可禁网，`host` 可使用宿主网络。`extra_mounts` 可显式添加宿主机路径，默认只读。

镜像需要预先构建或拉取到本机，并预装与当前 UCAgent 构建一致的项目依赖、pytest 和所需的编译器/仿真器。沙箱不会调用宿主机安装的可执行文件；可用 `container_path` 指定镜像内的额外工具目录。宿主环境变量默认不传入容器；许可证等确实需要的变量应逐项加入 `environment_allowlist`。插件可通过公开 API `register_sandbox_backend` 注册其他后端。当前仍在宿主机执行的边界包括 Code Agent 后端自身进程、`act4-run` 启动的 UCAgent 进程、插件发现/版本探测、应用内部管理仓库快照和索引的 Git 操作，以及 ToffeeUT 的 USDB 波形读取 CLI。通过 `RunBashCommand` 发出的命令仍交由沙箱执行。沙箱启用但 Docker daemon 或镜像不可用时，命令会失败并报告原因，不会改为本机执行。

### 组合 YAML 片段 { #yaml-fragments }

将可复用的阶段放在声明文件旁的 `shared_stages.yaml` 中。目标文件以 YAML 映射为根，引用可以选取映射、列表或标量。

```yaml
stages:
  inspect:
    name: "inspect_{DUT}"
    desc: "检查 {DUT} 的接口"
    task:
      - "阅读 {DUT}/README.md"
  review:
    - name: "review_{DUT}"
      desc: "复核 {DUT} 的时钟和复位"
      task:
        - "记录时钟和复位信号，标签为 {LABEL}"
    - name: "summarize_{DUT}"
      desc: "汇总复核结果"
      task:
        - "将结果写入 {OUT}/{DUT}_review.md"
```

在工作流中组合一个阶段和一组阶段。下列 `stage` 依次包含 `inspect_Adder`、`review_Mux` 和 `summarize_Mux`。

```yaml
stage:
  - '$(ref: ./shared_stages.yaml::stages.inspect, DUT=Adder)'
  - '$(expand: ./shared_stages.yaml::stages.review, DUT=Mux, LABEL="fast,debug")'
```

- `$(ref: 文件.yaml::键路径)` 保留目标的 YAML 类型，适用于映射值和列表项。若目标是列表，`ref` 将它作为一个值放入当前位置。
- `$(expand: 文件.yaml::键路径)` 在列表中使用，将目标列表的元素按原顺序插入当前位置，展开一层。空列表会移除该占位项。
- 键路径用点分隔映射键，用从零开始的索引访问列表，例如 `stages.review[0].name`。每条指令占据一个完整的 YAML 标量。给指令加上 YAML 引号，指令内部的字符串可以用另一种引号。
- `./` 和 `../` 从声明该指令的文件目录解析。普通相对路径先查该目录，再查启动目录、`~/.ucagent/` 和当前语言的启动预设目录。也支持绝对路径。
- `$(expand: app1:workflows/shared.yaml::stages.review)` 从应用 `app1` 的 `Plugin.root` 读取。应用 ID 复用已选应用、安装入口点和 `plugin.search_paths` 的发现机制。路径和符号链接必须留在该应用根目录内。引用只读取配置，应用的工作流、工具和运行时 hook 由调用方另行选择。应用发布时应把引用文件作为包数据安装。
- 在目标后追加 `NAME=value` 可覆盖本次渲染。值按 YAML 解析，例如 `CC=123` 为整数、`CC="123"` 为字符串、`PORTS=[clk, rst]` 为列表。参数右值都在调用方上下文中求值，例如 `SOURCE={DUT}, DUT=Mux` 使 `SOURCE` 保留调用方的 DUT。覆盖后的值用于文件名、键路径、目标内容和目标中的嵌套引用。示例中的 `DUT=Mux` 只影响该引用的渲染。
- 加载时先替换环境变量，再渲染模板，随后取值和组合。工作区、`--config` 和 CLI 覆盖仍按原顺序生效。对 `stage[1]` 的按索引覆盖使用展开后的下标。

启动期用于选择工作流、应用搜索目录或 Agent 角色的配置应直接提供。工作流的模板工厂可以为引用补充变量，其输入需要在这些变量生成前可用。`output` 可引用独立于 `{OUT}` 和工厂变量的路径。缺失的文件、键或索引、指向非列表的 `expand` 以及循环引用会在启动时报告声明文件和配置位置。

## 4. 跳过、切换阶段和人工审核

启动时跳过或取消跳过指定阶段。以下以 `./workspace` 中的 `Adder` 为例；将 `2` 换成本次运行的目标阶段索引，按需选择一条命令：

```bash
ucagent toffee-ut ./workspace Adder --skip 2
ucagent toffee-ut ./workspace Adder --unskip 2
```

运行中的控制台命令示例：

```text
skip_stage 2
unskip_stage 2
tool_invoke GoToStage '{"index":2}'
hmcheck_set 2 true
```

示例中的 `2` 应替换为本次运行的目标索引。`skip_stage` 和 `unskip_stage` 只修改后续阶段。`GoToStage` 可切换到已经到达且未跳过的阶段；它不会回滚产物或自动重新验收。`hmcheck_set` 设置人工审核要求；实际审核用 `hmcheck_pass` 或 `hmcheck_fail` 处理当前阶段。只有确认阶段不适用时才跳过，因为后续 Checker 可能需要该阶段的产物。

## 5. Checker 配置

Checker 类通过 `clss` 指定。短名优先从已加载插件的 Checker 注册表解析，未命中时再从 `ucagent.core.checkers` 查找；完整路径可指向自定义模块。使用插件短名必须先加载提供方：

```yaml
checker:
  - name: required_sections
    clss: "my_checkers.RequiredSectionsChecker"
    args:
      file_path: "{OUT}/{DUT}_documentation.md"
      required_sections: ["项目概述", "功能说明"]
      need_human_check: false
```

`args` 传给构造函数，框架总会传入当前 `cfg`，构造函数须接受该参数或 `**kwargs`。`extra_args` 在实例化后通过 `set_extra` 设置新属性，不能覆盖已有属性，也不能替代构造参数或专用 setter。上例的 `RequiredSectionsChecker` 处理 `args.need_human_check`；也可以直接在阶段上设置 `need_human_check: true`。

自定义 Checker 的完整实现、生命周期和结构化诊断见[自定义 Checker](07_checkers.md)。

## 6. 批量阶段

功能覆盖、测试模板、测试用例和行映射等阶段使用 `BatchTask` 管理进度。配置批任务时：

- 在构造 `BatchTask` 前设置 `batch_size`；
- 以当前源文档和测试文件为事实来源，checkpoint 只用于恢复；
- 源文件变化后重新同步 source/generated task，删除或标记过期任务；
- 用 `Check` 完成当前批次并暴露下一批；single 由 Agent 调用 `Complete`，multi 按授权范围完成子阶段并提交，由框架收尾，不为每批重新创建 Sub；
- 失败诊断只返回有界的缺失范围和下一步，不要把整个源码或日志塞入提示。

ToffeeUT 按登记的实际输入文档检查逐行映射，格式见运行时 `guide_doc/ut_stages.md`。设计需求和验证场景的规格格式见 `guide_doc/ut_contracts.md`。

## 7. 自定义工作流

在项目配置中复制需要改动的完整 `stage` 列表，或使用 `--override` 做小范围临时覆盖。以下用当前目录的 `config.yaml` 为 `./workspace` 中的 `Adder` 启用参考模型：

```bash
ucagent toffee-ut ./workspace Adder \
  --config ./config.yaml \
  --override 'runtime_options.ut_reference_model=True'
```

新增阶段时同时提供任务、参考文档、输出和 Checker；如果阶段需要技能，确保禁用技能时仍能用普通工具和 Checker 完成同一目标。阶段专属技能、guide_doc、模板和脚本共同构成运行时契约，任何一层改动后都应同步测试。

## 8. 运行时快照

配置解析后，UCAgent 在工作区写入 `.ucagent/runtime_config.json`。它只包含已解析的非敏感字段，例如 `DUT`、`OUT`、`runtime_options` 和 `ucagent_python_path`。Skill 脚本应通过 `load_runtime_config(workspace)` 读取快照。`ucagent_python_path` 是包含当前 `ucagent/__init__.py` 的绝对导入根；存在来源为本地源码的插件时，快照还可包含 `plugin_python_paths`。

工作区 `.ucagent/` 及其全部内容对 Agent/LLM 只读。统一系统提示禁止模型通过文件工具、后端原生工具、shell 或脚本创建、修改、删除、移动这些文件或更改其权限，用户自定义系统提示也保留此规则。内置文件工具强制拒绝写入，opencode 生成配置同时禁止原生编辑该目录；读取仍然可用。UCAgent 及公开工作流工具仍可维护配置快照、进度与证据。遇到运行环境阻塞时，模型应报告诊断和所需人工操作；由操作者修正配置或环境并重启 UCAgent，不让模型修改运行状态或框架/插件源码来修复环境。已启动的进程不会自动重新加载配置、系统提示或后端权限。

## 9. 循环停滞保护 {#9-循环停滞保护}

`single.direct.max_stalled_rounds` 是非负整数，默认 `0`，表示关闭基于 Checker 诊断的暂停阈值。single 的 `--loop` 在模型轮次结束后查看最新校验；同一阶段反复出现同一显式失败诊断时累计。没有新校验的轮次不计入；文件改动本身也不重置计数。

记录了新校验的轮次中，阶段切换、检查通过或批次推进会清零；没有显式诊断也会清零。失败按阶段、门禁索引、`error_code` 和 `error` 识别；有 `failure_key` 时使用它代替 `error`。失败身份改变时从 `1` 重新计数。

普通循环达到阈值后暂停并保留任务和产物。处理对应失败后，可在控制台输入 `loop` 继续。启用 `single.direct.autonomous_stage_work` 时，阶段工作列表可先处理其他独立事项或安排一次恢复尝试。单次后端调用的阻塞仍由后端超时和中断机制处理。

下一步：先运行 [Mini 示例](08_mini_example.md)，再根据需要学习[定制工具](05_customize.md)、[模板文件](04_template.md)和[插件](09_plugins.md)。
