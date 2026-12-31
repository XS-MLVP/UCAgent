
# 工作流配置

要定义一个工作流，先列出输入和最终要交付的文件，再确定哪些中间结果需要单独检查。把这些检查点划成阶段，按执行顺序写入 YAML 的 `stage` 列表。每个阶段说明 Agent 要做什么、读哪些文件、生成什么，以及如何验收。

## 1. 选择配置方式

- **从零编写**：在项目配置里用 `applications: []` 关闭默认应用，再声明 `stage` 和需要的工具。一个阶段即可运行，见[定制开发入门](01_quick_start.md)。
- **调整已有工作流**：先选应用和工作流，再用 `--config` 覆盖参数。若在配置中重写 `stage`，必须提供完整列表，见[配置加载规则](#3-配置加载和模板变量)。
- **分发给其他项目**：将工作流、工具、检查器和指导资料打包为[应用](09_plugins.md)。

阶段数量和名称由工作流定义。比如，[文档生成](08_mini_example.md)有两个阶段；[ToffeeUT 主验证](../04_case/toffee_ut/options.md#ut-stages)有 21 个顶层阶段。运行时先执行子阶段，再验收有自身检查条件的父阶段。仅用于分组的父阶段不占索引。

在 single 中，Agent 用 `Check` 预检，按诊断修复问题，再用 `SetCurrentStageJournal` 记录工作、产物、检查结果和未决事项。`Complete` 先核对阶段日志，再执行最终检查和必要的审核，通过后才推进。multi 中由不同角色分担这些操作，见[角色工具矩阵](../02_usage/11_multi_agent.md#role-tool-matrix)。

## 2. 阶段字段

下面是阶段配置片段，复用 [Mini 示例](08_mini_example.md)的参考文档和检查器。`{DUT}` 在这里代表要分析的项目名，`{OUT}` 是输出目录。运行时按该示例设置 `PYTHONPATH` 和 `--guide-doc-path`。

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
- `skip`：默认为 `false`。设为 `true` 时跳过阶段及其子阶段，仍保留运行时条目；`ignore: true` 会直接省略整棵子树。
- `need_human_check`：通过 Checker 后等待人工审核。
- `skill_list`：当前阶段的专用技能。启用技能且列表非空时，先用 `ListSkill` 列出技能，再用 `ReadTextFile` 读取 `SKILL.md` 并执行适用的步骤。当前阶段 `Check` 通过后，才能用 `SetSkillUsage` 登记实际使用或不适用理由，再调用 `Complete`。`force_use_skill: false` 使这些技能可选。

### 阶段历史中的文件与链接

阶段历史会保存产物树中的普通文件和软链接本身，处理规则如下：

- 目录软链接不会递归展开；文件链接、悬空链接、绝对链接和外部链接都会保留原始目标字符串，历史 diff 与文件查看也直接展示该字符串。
- 链接目标位于产物树内部时，其指向的真实文件会正常归档；外部目标不会自动打包进快照，因此快照里存在软链接并不代表目标有效或执行成功。
- 同步根目录及其父路径必须是真实目录，且源目录与目标目录不能重叠；归档期间应避免其他进程同时修改产物树。

## 3. 配置加载和模板变量 {#3-配置加载和模板变量}

源码和安装包都从首次调用目录选择 `./config.yaml`。`--config FILE` 替换自动候选，文件必须存在。管理根默认为 `./workspace`。后台 Master 保留项目来源。DUT 内的 config.yaml 默认作为输入数据。include、ref、插件搜索目录和 profile 文件以声明文件为基准。

任务在每个作用域内按下列顺序加载，后层覆盖前层。

1. `ucagent/setting.yaml` 发行默认与 `core/locales/<lang>.yaml` 语言文本
2. 所选工作流基线，追加 `mission.prompt.system` 和 `mission.prompt.tips` 中的指定提示
3. `~/.ucagent/setting.yaml` 个人偏好
4. 管理根的 `management.task_defaults` 与允许继承的父级声明
5. 选中的项目或任务文件
6. 任务工作区 `.ucagent/setting.yaml`
7. 所选 profile 的显式字段
8. 本次请求的显式设置

管理策略按发行默认、个人、项目、管理根、显式管理请求依次覆盖。新建受管任务时，按以下顺序为第 5 层选择**一份文件**。首个声明生效，已声明的文件不存在会报错。

1. 为本次任务显式选择的文件
2. `management.target_configs` 中对应工作流的文件
3. `management.profiles.<name>.config`
4. `management.task_config`
5. 启动时绑定的项目文件

各作用域内部先按层合并，再按[角色继承规则](../02_usage/11_multi_agent.md#参数归属继承和覆盖)从 `common.agent` 解析到具体角色。`UC_ENV_CMD_BACKEND_EX_ARGS` 等环境变量在声明处提供默认值，更具体的配置可以覆盖或清空它。

| 配置区域 | 管理的内容 |
| --- | --- |
| `common.agent`、`single.agent`、`global.agent`、`multi.super.agent`、`multi.sub.agent` | 共享及各角色的后端、连接、限制与模型设置 |
| `single.execution`、`global.execution`、`multi.super.execution` | 循环启动、初始消息、完成退出与嵌入工具 |
| `single.direct`、`multi.super.delegation`、`multi.sub.profiles` | Single 交互策略、Super 调度与 Sub 预设 |
| `skill`、`tools`、`runtime_options` | 工作流能力与运行期开关 |
| `management` | 工作流目录、任务默认值、启动预设、容量与 Web 启动偏好 |
| `deployment` | 执行方式、集群、工作区传输与环境变量 |
| `services`、`ui`、`logging` | 服务监听、界面和日志 |

`applications` 是启动期应用选择列表，详见[应用选择与组合](09_plugins.md#application-selection)。发行默认值为 `[toffee-ut]`。纯框架运行时，可省略`--app`，在工作区配置或 `--config` 文件中设置 `applications: []`，或传 `--override 'applications=[]'`；通过 CLI 显式指定的应用列表会替换配置文件中的列表。

`workflow_config_file` 用于直接指定工作流基线文件（可通过配置键或 API 参数传入），建议传绝对路径，且不能同时选择另一个应用工作流。文件内的相对路径以声明文件为基准，直接传入 Python API 的相对路径以调用目录为基准。用 `模块名:相对路径` 选择包内工作流时，路径须留在模块目录内。

列表字段（尤其是 `stage`、`checker`、`reference_files`）由后层整体替换。需要复用已有阶段时，可以用下文的 `ref` 和 `expand` 组成所需的完整列表。

编号 Single 和 Super 的 `{WORKSPACE}` 都指向各自的任务目录。更换管理根不会改变 `{OUT}` 的名称。详见[任务工作区](../02_usage/15_workspaces.md)。

常用模板变量：

| 变量 | 含义 |
| --- | --- |
| `{DUT}` | 启动时指定的目标名，例如项目名或电路模块名 |
| `{OUT}` | 工作区下的输出目录，例如文档生成工作流的 `documents` |
| `{WORKSPACE}` | 当前工作区绝对路径 |
| `{GUIDE_DOC}` | 工作区运行时 `guide_doc` 路径 |
| `{DOC_GEN_LANG}` | 文档语言，来自模板配置 |

`{OUT}` 优先取 `--output`，其次取合并配置中的 `output`（通常由工作流声明），最后回退为 `output`。更改本次任务的输出路径请使用 `--output`。

环境变量替换发生在 YAML 加载时，例如 `$(PROJECT_LABEL: demo)`；`{DUT}` 和 `{OUT}` 等模板变量在配置解析时渲染。运行时应读取已解析的配置值。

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
      desc: "复核 {DUT} 的使用说明"
      task:
        - "阅读 {DUT}/README.md，记录缺少的使用步骤，标签为 {LABEL}"
    - name: "summarize_{DUT}"
      desc: "汇总复核结果"
      task:
        - "将结果写入 {OUT}/{DUT}_review.md"
```

下列配置从同一文件引入一个阶段和一组阶段，分别处理两个项目。展开后的 `stage` 依次包含 `inspect_Client`、`review_Server` 和 `summarize_Server`。

```yaml
stage:
  - '$(ref: ./shared_stages.yaml::stages.inspect, DUT=Client)'
  - '$(expand: ./shared_stages.yaml::stages.review, DUT=Server, LABEL="fast,debug")'
```

- `$(ref: 文件.yaml::键路径)` 保留目标的 YAML 类型，适用于映射值和列表项。若目标是列表，`ref` 将它作为一个值放入当前位置。
- `$(expand: 文件.yaml::键路径)` 在列表中使用，将目标列表的元素按原顺序插入当前位置，展开一层。空列表会移除该占位项。
- 键路径用点分隔映射键，用从零开始的索引访问列表，例如 `stages.review[0].name`。每条指令占据一个完整的 YAML 标量。给指令加上 YAML 引号，指令内部的字符串可以用另一种引号。
- 所有相对路径均从声明指令的文件所在目录解析。也支持绝对路径。
- `$(expand: app1:workflows/shared.yaml::stages.review)` 从应用 `app1` 的 `Plugin.root` 读取。应用 ID 沿用已选应用、安装入口点和 `plugin.search_paths` 的发现规则，引用的文件和符号链接必须留在应用根目录内。注意这种引用只读取配置片段，应用的工作流、工具和运行时 hook 仍由调用方另行启用；发布应用时应把被引用文件作为包数据一起打包。
- 在目标后追加 `NAME=value` 可覆盖本次渲染的变量值。值按 YAML 类型解析，例如 `CC=123` 为整数、`CC="123"` 为字符串、`FILES=[a.md, b.md]` 为列表。参数右值都在调用方上下文中求值，例如 `SOURCE={DUT}, DUT=Server` 使 `SOURCE` 保留调用方的目标名。覆盖后的值用于文件名、键路径、目标内容和嵌套引用；示例中的 `DUT=Server` 只影响该引用的渲染。
- 加载时先替换环境变量，再渲染模板，随后取值和组合。工作区、`--config` 和 CLI 覆盖仍按原顺序生效。对 `stage[1]` 的按索引覆盖使用展开后的下标。

工作流选择、应用搜索目录或 Agent 角色等启动期配置应直接写明。工作流的模板工厂可以为引用补充变量，但其依赖的输入必须提前就绪；`output` 也可引用独立于 `{OUT}` 和工厂变量的路径。遇到缺失的文件、键或索引、目标非列表的 `expand` 以及循环引用时，启动阶段会直接报错并指出声明文件与配置位置。

## 4. 跳过、切换阶段和人工审核

先在 single 控制台用 `task_status` 查看阶段索引。子阶段展开后，运行时索引可能和 YAML 顶层顺序不同。要在启动时跳过或恢复某个阶段，在原命令后追加 `--skip 2` 或 `--unskip 2`，把 `2` 换成实际索引。运行中按需选择以下命令：

```text
skip_stage 2
unskip_stage 2
tool_invoke GoToStage '{"index":2}'
hmcheck_set 2 true
```

示例中的 `2` 应替换为本次运行的目标索引。`skip_stage` 和 `unskip_stage` 只修改后续阶段。`GoToStage` 可切换到已经到达且未跳过的阶段；它不会回滚产物或自动重新验收。`hmcheck_set` 设置人工审核要求；实际审核用 `hmcheck_pass` 或 `hmcheck_fail` 处理当前阶段。只有确认阶段不适用时才跳过，因为后续 Checker 可能需要该阶段的产物。

## 5. Checker 配置

Checker 类通过 `clss` 指定。短名优先从已加载插件的 Checker 注册表解析，未命中时再从 `ucagent.core.checkers` 查找；完整路径可指向自定义模块。使用插件短名必须先加载提供方。

以下示例使用 Mini 示例的 `my_checkers`。把 `checker` 放在对应的阶段内，与 `task` 同级。作为独立配置试用时，用新的工作区，按第 2 节设置导入路径。

```yaml
applications: []
stage:
  - name: document_project
    desc: "编写项目文档"
    task:
      - "读取 {DUT}/README.md，在 {OUT}/{DUT}_documentation.md 中依次写出二级标题「项目概述」「功能说明」及正文。"
    reference_files: ["{DUT}/README.md"]
    output_files: ["{OUT}/{DUT}_documentation.md"]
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

当一个阶段要逐批处理多份文件或多个条目时，可用 `BatchTask` 管理进度。配置批任务时：

- 在构造 `BatchTask` 前设置 `batch_size`；
- 以当前输入和实际产物为准，检查点只用于恢复；
- 源文件变化后重新同步 source/generated task，删除或标记过期任务；
- 用 `Check` 验收当前批次并推进到下一批；在 single 模式下由 Agent 调用 `Complete` 结束，multi 模式下则由 Sub 按授权范围完成子阶段并提交、框架负责收尾，无需为每一批重建 Sub；
- 失败诊断只返回有界的缺失范围和下一步，不要把整个源码或日志塞入提示。

## 7. 覆盖参数与新增阶段

要临时改一个参数，可用 `--override` 指定配置路径。例如，在 `examples/MiniWorkflow/` 中，给[两阶段示例](08_mini_example.md)的第一阶段加上人工审核，启动前先准备好 `output/Calculator/README.md`：

```bash
PYTHONPATH=. python3 ../../ucagent.py run ./Calculator --root ./output \
  --config ./mini.yaml --guide-doc-path ./guide_doc \
  --override 'stage[0].need_human_check=True' --ui tui --loop
```

`stage[0]` 指展开引用后配置列表的第一项。检查通过后，在控制台[审核分析文档](../02_usage/02_assit.md#4-强制人工审核)，再进入下一阶段。若要长期增加一个阶段，例如让 Agent 最后再写一份摘要，按[追加阶段示例](08_mini_example.md#增加阶段)修改 YAML，把上一步的产物列为新阶段的输入，并定义检查条件。

## 8. 运行时快照

配置解析后，UCAgent 在工作区写入 `.ucagent/runtime_config.json`。它只包含已解析的非敏感字段，例如 `DUT`、`OUT`、`runtime_options` 和 `ucagent_python_path`。Skill 脚本应通过 `load_runtime_config(workspace)` 读取快照。`ucagent_python_path` 是包含当前 `ucagent/__init__.py` 的绝对导入根；存在来源为本地源码的插件时，快照还可包含 `plugin_python_paths`。

工作区 `.ucagent/` 由 UCAgent 和工作流工具维护，模型只能读取。默认系统提示包含这一约束。通过 `--sys-tips` 或角色配置替换系统提示时，请在新提示中明确保留它。内置文件工具会拒绝直接写入，生成的 OpenCode 配置也禁止原生编辑该目录。

遇到环境阻塞时，让模型报告诊断和所需操作。由操作者修正配置或环境，再重启 UCAgent。运行中的进程不会自动重新加载配置、系统提示或后端权限。

## 9. 循环停滞保护 {#9-循环停滞保护}

`single.direct.max_stalled_rounds` 为非负整数，默认 `0`（表示关闭基于 Checker 诊断的暂停保护）。在 single 模式的 `--loop` 下，每轮模型调用结束后都会检查最新一次校验结果：如果在同一阶段内连续出现相同的显式失败诊断，计数器就会累加；没有产生新校验的轮次不计入，单纯修改文件也不会清零计数。

记录了新校验的轮次中，阶段切换、检查通过或批次推进会清零；没有显式诊断也会清零。失败按阶段、门禁索引、`error_code` 和 `error` 识别；有 `failure_key` 时使用它代替 `error`。失败身份改变时从 `1` 重新计数。

普通循环达到阈值后暂停并保留任务和产物。处理对应失败后，可在控制台输入 `loop` 继续。启用 `single.direct.autonomous_stage_work` 时，阶段工作列表可先处理其他独立事项或安排一次恢复尝试。单次后端调用的阻塞仍由后端超时和中断机制处理。

## 10. 单轮工具调用台账

`tool_ledger` 为只观测、不拦截的回合内工具遥测开关，默认全部开启：

```yaml
tool_ledger:
  enable: true
  record_args_sha: true
```

- 每次 `AgentSession.run_turn()` 及其中发生的顶层工具调用追加写入 `.ucagent/telemetry/tool_ledger/<session_id>.jsonl`（该目录对 LLM 只读，首次写入时才创建文件）；嵌套调用不重复计数，不记录参数原文和返回原文。对于 Codex、OpenCode 等托管 CLI 后端，一次 `run_turn()` 对应整次子进程执行，内部可能包含多次模型请求与工具调用，均归入同一回合记录。
- `record_args_sha` 开启时仅写入参数规范化后的截断 SHA-256，用于统计同轮重复调用；设为 `false` 可关闭哈希记录。
- 启用时，`status` 显示 `Tool Ledger` 摘要行（回合数、上一轮调用数、单轮最大调用数与失败数）；`tool_ledger.enable: false` 时不创建文件，也不改变任何行为。

## 11. 分类工具软预算治理

`tool_budget` 为可选开启（默认关闭）的回合/阶段分类工具预算治理：

```yaml
tool_budget:
  enable: false
  default_hard_overrun: 3
  tool_categories: {}
  turn: {}
  stage: {}
```

- 工具类别由各工具自身通过 `budget_category` 声明（内核仅保留通用内置工具的默认回退，不硬编码 Application 专属工具名），并可通过 `tool_categories` 按工具名覆盖；`control` 类别始终豁免，不可设置配额。
- `turn` 预算的作用范围是单次 `AgentSession.run_turn()`：对 LangChain 等直连后端通常对应单次外层回合；对 Codex、OpenCode 等托管 CLI 后端，一次 `run_turn()` 可能包含多次内部 LLM 请求和工具调用，`turn` 预算会累计该次 `run_turn()` 内的全部工具调用，直到下一次 `run_turn()` 或阶段/批次向前推进时重置。
- `turn` 与 `stage` 按类别配置规则，支持 `max_effective`（有效调用上限）、`max_trial_error`（试错/错误调用上限）与 `hard_overrun`（软拦截超限容忍次数，设为 `0` 时始终软拦截）；单个阶段可通过 `stage[].tool_budget` 覆盖全局 `stage` 规则。阶段向前推进或批次推进时会重置当前预算窗口（含 `complete(stage_args={"full_output": true})` 触发的批次推进；回退到更早阶段再前进不会重置回合计数，各阶段独立保留已用额度）。
- 当前阶段尚未读过的 `reference_files` 通过 `ReadTextFile` 读取时享有一次按“阶段号、规范路径”串行化的豁免，避免与验收门禁死锁；读取失败会释放占位并计入 `trial_error`，标记已读后的重复读取仍按正常预算计数。
- 超出配额时先返回 `TOOL_BUDGET_CONVERGE_REQUIRED` 软收敛诊断（跳过执行与调用计数），持续超出 `hard_overrun` 后抛出 `ToolBudgetExceeded`（经 MCP 调用时作为携带结构化诊断 JSON 的 `ToolError` 返回，避免变成不透明异常）；若 `tool_ledger` 同时启用，分别记录为 `budget_soft_blocked` 与 `budget_hard_blocked`。
- 启用时，`status` 显示 `Tool Budget` 摘要行，`get_statistics()` 额外包含非变异的 `tool_budget` 快照；默认 `tool_budget.enable: false` 时运行时行为完全不变。

下一步：先运行 [Mini 示例](08_mini_example.md)，再根据需要学习[定制工具](05_customize.md)、[模板文件](04_template.md)和[插件](09_plugins.md)。
