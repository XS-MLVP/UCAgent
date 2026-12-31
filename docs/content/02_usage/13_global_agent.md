
# Global Agent：常驻对话与工作流会话

Global 是管理根内的工作流编排会话。可以在同一会话中查询目录、提交多个任务、跟进进度和安排后续交付。

每个任务独立选择 Single 或 Multi。`StartWorkflowTask` 默认使用 `agent_mode="multi"`，也接受 `agent_mode="single"`。暂停、恢复和验收见[任务生命周期](00_lifecycle.md)。

`ucagent global` 只在终端启动会话。`--single` / `--multi` 和 Make 的 `GLOBAL_AGENT_MODE` 只选择首个工作流，省略时默认为 Multi。没有首任务时会话可空闲，后续请求逐个选模式。`--backend` 和 `GLOBAL_BACKEND` 只影响 Global，执行器的共用设置放在 `common.agent`，单独设置见[角色配置](11_multi_agent.md#参数归属继承和覆盖)。

## 启动与输入

先[安装 UCAgent 并连接模型](../01_start/00_installation.md)，再从项目目录启动 Global：

用 `ucagent global --message "列出任务" --once` 在一轮对话后退出。`ucagent global --start Adder --once` 等 Master 确认提交后退出，任务继续由 Master 执行。若需等到任务结束并回传结果，使用 `--exit-on-completion`。

```bash
ucagent global --backend opencode --ui tui --log
```

默认创建或打开 `./workspace` 下的[任务工作区](15_workspaces.md)。在对话框里可以先问：

> 当前项目有哪些可用的工作流？请列出各自需要的输入和能交付的文件，先不要启动任务。

提交任务时写清目标、输入所在目录和要使用的应用。例如，要用 ToffeeUT 做单元验证，需另外准备[仿真工具](../01_start/00_installation.md#4-rtl-构建与仿真)以及[教程中的输入文件](../01_start/first_verification.md#adder-input)。将 `Adder/` 放在启动目录下，输入：

> 用 ToffeeUT 验证启动目录下的 Adder/。按 README.md 里的要求运行测试，完成后告诉我报告在哪里、哪些要求还没有验证。

同时指定 DUT 和工作流时，Global 可直接提交首个任务。以下示例使用 Single，省略 `--single` 则以 Multi 执行。

```bash
ucagent global --root workspace --dut Adder --app toffee-ut:ut --start Adder --single --ui tui
```

`--message` 可补充首任务的要求，未指定工作流时可用它发起对话。Global 默认继续等待指令。加上 `--exit-on-completion` 后，会在结果验收和最终回复完成后退出，任务失败时返回非零退出码。

在源码仓库中可用 `make global GLOBAL_BACKEND=opencode`。`GLOBAL_DUT` 指定模块名，`GLOBAL_TASK_WORKFLOW` 指定首任务工作流。`GLOBAL_SOURCE` 将输入目录原样传给 `--start`，省略时使用启动目录下与 DUT 同名的直接子目录。从仓库根目录可运行 `make global GLOBAL_DUT=Adder GLOBAL_SOURCE=examples/Adder GLOBAL_TASK_WORKFLOW=toffee-ut:ut`。`GLOBAL_WORKFLOW` 限制会话可选的工作流。`GLOBAL_UI='--ui console'` 切换到 Console，`WORKSPACE=workspace_B` 选择另一套项目。其余参数见 `make global_help`。

Global 请求 Master 准备并执行任务，你可以在右侧边栏选中任务查看进度。ToffeeUT 的报告和运行证据位于任务工作区的 `ut_project/`（参见[结果分析](../01_start/06_summary.md)），其他 ToffeeUT 工作流和已有工程操作见[用户指南](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md)。

发起新的单元验证且未指定工作流时，Global 优先选用可用的 `toffee-ut:ut`；继续已有任务则沿用原工作流。只要未要求另开独立任务，Global 会优先复用唯一的兼容任务（有多个候选时会提示选择）。指定的源码目录须位于项目目录或已配置的来源根目录内。

## 提交后怎么跟进？

1. **找任务。** 在右侧 Agents 树中选中任务，或输入 `/agents` 找到编号，再输入 `/open task-1`（替换为实际编号）查看任务阶段。按 `Esc` 返回。
2. **补充要求。** 告诉 Global 任务编号和新增要求。任务已暂停时，明确要求继续，或输入 `/continue task-1`。等待审核或追加额度时，在 [Super 页面处理](11_multi_agent.md#分类处理暂停与恢复)。
3. **核对结果。** 询问任务是否通过验收、交付文件在哪里、还有哪些未解决的问题；按[验收与历史](#验收与历史)确认文件属于哪次执行。

要另起一项，请明确说“新建独立任务”；有多个兼容候选时指定任务编号。要把交付文件传给另一个工作流，见[工作流接力](12_workflow_handoff.md)。

## 配置工作流目录

默认情况下，Global 会列出发现的工作流。只有需要限制可选范围或并发数时才需配置策略；以下示例将目录限制为 `toffee-ut:ut`。

```yaml
management:
  workspace_roots: []
  resources: {simulator: 1}
  max_parallel_supers: 10
  max_runs_per_request: 30
  catalog:
    application_selectors: []
    allowed_workflows: [toffee-ut:ut]
  target_configs: {}
  profiles:
    standard:
      super:
        agent: {}
        delegation: {max_parallel_subs: 2}
        execution: {embed_tools: auto}
      max_attempts: 2
      preparation_timeout: 900
      resources: [simulator]
global:
  policy:
    max_parallel_supers: 2
    max_runs_per_request: 12
```

- `management.catalog.allowed_workflows` 同时限制 Web 与 Global。`global.policy.allowed_workflows` 可进一步收窄会话范围。空列表表示该层不追加限制，两个非空列表没有交集时目录为空。
- `management` 规定同一工作区的上限。`global.policy` 只能进一步降低本会话的 Super 并发数和每请求启动次数。示例中本会话最多并行执行 2 个 Super，每个请求最多启动 12 次。Single 也消耗该请求的启动预算。
- 两种模式共用启动 Profile 的 `task`、资源和重试设置，Single 应用 `single`，Multi 应用 `super`。直接 CLI Multi 使用空 Profile，失败次数上限默认为 2。包内 `standard` 将上限设为 10，示例显式改为 2。
- 启动时发现安装的插件、仓库内插件及 `plugin.search_paths` 中的插件；`management.catalog.application_selectors` 可显式指定来源并消除同名冲突。目录发现会导入插件声明，不激活业务工具或阶段；只配置可信插件路径。单个插件加载失败不会阻止其他插件使用。
- 目录使用 `application-ID:workflow-name` 标识工作流，列出用途、输入、输出、准备参数及不可用原因。UCAgent wheel 内置 ToffeeUT，Formal 等插件须已安装或位于配置的搜索路径。新增插件后重启 Global 重新发现。
- Profile 用 `super.agent` 覆盖执行设置、`super.delegation` 覆盖调度设置、`super.execution` 覆盖启动行为；省略的字段继承。详见[参数归属、继承和覆盖](11_multi_agent.md#参数归属继承和覆盖)。
- `management.profiles` 是操作者定义的启动参数。Global 选择名称，不提供任意 shell、argv 或配置覆盖。目录查询不会返回 profile 的秘密配置值。
- Global 依次检查 `management.target_configs[workflow]`、所选 profile 的 `config`、`management.task_config`、已绑定的项目文件，只使用首个声明的文件。`--start SOURCE` 搭配的 `--output`、`--skills`、`--no-skills` 和 `--skill-path` 只作用于首个任务。
- `super.execution.embed_tools: auto` 按后端能力启用嵌入工具，`"off"` 显式关闭。需要 MCP 时监听本机动态分配的端口。
- 默认情况下，每个 Global 会话最多可同时准备或执行 10 个 Super。可通过 `management.max_parallel_supers` 调整上限。Profile 的 `super.delegation.max_parallel_subs` 限制该 Super 的 Sub 数量。
- profile 的 `resources` 消耗同名容量。例如 simulator 容量为 1 时，申请它的 Single 和 Multi 任务串行执行。
- `max_runs_per_request` 限制一个用户请求及其结果触发的后续启动，重试也消耗预算。`max_attempts` 限制失败序列中初次执行与重试的总次数；主动取消不作为失败计数，重连不消耗启动预算，原地续跑不会清零失败消耗。
- 管理根默认为启动目录下的 `workspace/`，命令行用 `--root DIR` 指定，Make 用 `WORKSPACE` 指定。管理根保存运行状态，与 DUT 源码位置分开。默认搜索管理根和首次启动目录。非空 `management.workspace_roots` 可替换额外来源根列表，配置中的相对路径按管理根解析。
- Global 在 `global/.ucagent/` 恢复会话。Master 持久保存任务身份及已验收的证据。

### 默认会话、续跑与自动退出

关闭后重开 Global 会恢复任务关联、请求状态以及最近的用户/助手消息。之前被中断的模型调用会标为 `interrupted`（不会自动重放工具调用，且底层模型客户端的私有上下文不保证恢复）。同一管理根只允许一个 Master 写入数据库，同一管理根只允许一个 Global 控制器。

在 Global 首页输入 `q` 回到 Console。在启动它的 Console 输入 `q` 关闭本次控制器，停止自动跟进，并列出有权查看的运行中 Single 和 Super。已受理的任务继续运行。通过 attach 接入时，退出只断开当前连接。

**离线重要消息**。受管任务先在本次执行中保存阶段问题、人工请求和处理结果，Master 按执行和事件去重，持久化确认后任务端清除待发记录。Master 还记录退出和验收结果。Global 离线时，Super 继续调度允许执行的工作，需要授权的事项仍须等待。可以通过 Web 或接入任务处理。

使用同一管理根重开 Global 即可，无需重复指定首个任务的 `--start` 和 `--dut`。Global 先核对当前状态，再按任务关联和当前权限补收重要变化。消息写入收件箱后才推进接收位置。过期请求和旧执行的消息只供核对，不能据此自动续跑、审核或追加预算。中断的回合需重新核对。普通输出留在任务记录中，删除任务会清除其 Master 通知记录。

**指令优先级**。Global 按提交顺序处理用户消息。当前模型回合结束后，用户消息优先于排队的自动通知。重启后同样适用。Master 后台同步状态时也能处理输入，查询或控制任务仍需 Master 可用。

批量暂停或取消后，可在 Agents 树查看任务状态，Console 按状态汇总普通暂停和取消。此类变化不逐个调用模型。人工请求、阶段问题、续跑后再次中断以及需跟进的验收结果仍单独处理。进程退出和结果验收是两个独立事件，退出本身不能证明任务通过。

用 `--name Adder`、`GLOBAL_TASK_NAME=Adder` 或 `StartWorkflowTask(task_name="Adder", …)` 指定自定义任务名。新名称创建独立任务，重复名称只复用业务身份一致的任务。名称已被不兼容的任务占用时会报错。未指定名称时按默认规则匹配。控制任务时使用 `ListAgents` 返回的 ID。目录命名见[任务工作区](15_workspaces.md)。

同根任务按目录权限展示。用 `AgentStatus(task_id, view="message")` 或 `view="console"` 查看最近最多 8192 个字符。只有关联本会话和请求的 Single、Multi 计入请求预算、触发结果通知并参与自动退出判断。查看人工提交的任务不会授予模型控制权。

- **服务端口**：本地 Super 的自动服务端口在监听时由操作系统分配并上报给 Master（重启会重新分配）；显式指定的端口按指定值绑定，冲突时直接报错。

控制已有任务时，各个工具的语义分工明确：

- **续跑与复用**。对进程存活的 Super 使用 `ContinueWorkflowTask`，进程退出后使用 `ResumeWorkflowTask`。已完成的 Super 重跑时须明确指定 `force_stage_index`。Single 沿用 `ContinueWorkflowTask`。新回复或补充要求放入 `message`。`StartWorkflowTask` 找到唯一兼容的未完成任务时也走同一续跑路径，找到已验收任务则直接复用结果；存在多个兼容候选时需要指定 `task_id` 或 `workspace_id`，仅在无兼容任务或明确传入 `independent=true` 时才新建。
- **异步状态与暂停/取消（`PauseWorkflowTask` / `CancelWorkflowTask` / `MessageWorkflowTask`）**：续跑操作返回 `pending`、`succeeded`、`blocked` 或 `cancelled`（表示控制动作本身的状态，与任务是否完成分开；Global 会自动跟进后续状态）。需要暂停时调用 `PauseWorkflowTask`（仅作用于已启动且未关闭的 Single 或 Super，会中断当前执行中的 Sub 并保留 Super 进程；排队或准备中的任务需等待启动完成或直接取消，暂停不可用时如实报告当前状态，不会偷偷改成结束或重拉起）；只有明确要求“结束”“取消任务”“终止进程”时才调用 `CancelWorkflowTask` 关闭 Single 或 Super 及其 Subs 并保留文件与历史。混合指令按任务拆开执行（如“停止 A，结束 B”分别调用 `PauseWorkflowTask(A)` 和 `CancelWorkflowTask(B)`）；`MessageWorkflowTask` 只补充指导，不触发续跑。
- **请求预算与去重**：一条用户请求可关联多条工作流任务（由 `request_id` 归属并扣减启动预算），续跑、暂停与取消按消息、任务和操作去重（重放仅返回已有结果；取消后仍可用新的明确用户指令继续原任务，且不重置请求预算或失败计数）。若 Super 仍在关闭，请等进程退出后再发起重启；已完成的续跑记录不会因后续结束任务而被改写。
- **自动通知边界**：状态通知可以推进用户预先交代的后续新任务，但不会自行继续、暂停或取消现有任务（包括不能借 `StartWorkflowTask` 绕过），遇到新中断时需由用户下达新指令。Global 重启后，未完成的控制操作标为 `blocked` 不再自动重放；在界面直接输入 `/continue TASK_ID`、`/resume TASK_ID`、`/pause TASK_ID` 或 `/stop TASK_ID` 每次均算作一次新操作。

Global 将控制记录保存在会话的 `session.sqlite3` 中。若控制记录引用无效，或已有收件箱缺少 `inbox_sequence.json`，请停止 Global，从已验证的备份恢复完整会话。一起恢复数据库和收件箱文件，避免消息编号重复或重复投递。

复用要求会话、模式、DUT、工作流、应用与插件、源码指纹、准备参数、业务配置和已验收输入一致。隐藏文件也参与指纹。入队后改变输入需重新提交。

仅打开 Global 不会恢复暂停任务。明确续跑时使用本次用户指令；需要重启 Super 时，进程先恢复状态并登记服务，再由此次续跑操作传入指导、检查恢复条件并启动规划，避免先按原启动文本执行一轮。原始任务目标保留，新增要求作为补充指导。通用启动文本不会充当待回复问题的答案，审核和预算决定仍走人工控制。

`--exit-on-completion` 等待已接收请求和结果通知处理结束、所有关联任务进入终态、Global 没有活动模型操作后才退出，并根据请求处理与任务结果设置退出码。Sub 提交或某个 Super 结束不会直接结束 Global。未启用时，完成后继续等待用户消息；挂起且仍存活的任务需要先按恢复规则处理。

已入队的启动声明保存在 Master 的私有启动材料中；配置通过匿名文件描述符传给子进程，不进入 argv 或普通任务 JSON。`private_launch` 目录权限为 0700，材料文件为 0600，任务与历史记录仅保存引用；备份及恢复需包含这些材料，缺失时明确失败。历史任务仍引用的材料会保留，其余材料随持久化清理。重启 Super 时，Master 从任务的上一次有效执行继承设置，只应用本次明确指定的可调参数。

## DUT 选择与工作区准备

`ListDUTs` 会对管理根和额外来源根目录执行有界扫描（最多 3 层子目录、2000 个目录，返回最多 200 个候选），识别原始 RTL 和 `<DUT>_RTL` 工作区并跳过隐藏运行目录。如果源码位于更深层目录或属于非 RTL 任务，请显式指定 `dut_name` 和 `source_workspace`（路径须在允许的根范围内，不可把 Global 运行状态目录当成输入）。

`StartWorkflowTask` 会按任务解析 DUT、工作流和准备参数：

- **准备状态与超时**：进程状态依次为 `waiting → preparing → starting → running → stopped/failed`（`task_outcome` 和 `evidence_status` 单独记录业务结果与证据验收），准备阶段计入并发与 profile 资源配额，界面会实时展示进度。取消任务会终止准备命令，准备失败则不启动 Super；`ResumeWorkflowTask` 为 Super 重试失败的准备时，会先把部分文件保留在原 client 的 `preparation/` 历史中再复用同一 task/workspace（不影响已运行任务的产物）。profile 的 `preparation_timeout` 默认为 900 秒。
- **常见工作流的准备方式**：`toffee-ut:ut` 会将原始 DUT 整理到 `<DUT>/` 并保留 README、RTL 与 include 相对路径（已有 ToffeeUT 工程保持原布局；也能识别平铺工作区根目录的 `<DUT>.v/.sv` 和 README），清点初始化后由 `BuildToffeeDUT` 调用 Picker/Verilator 生成 `{OUT}/dut/<DUT>/`；`formal:formal` 从原始 RTL 或 `<DUT>_RTL` 整理 `<DUT>/`，不带入 UT 测试和模拟器接口（所需 EDA 工具由操作者配置）；未声明准备钩子的工作流会安全复制源目录（跳过 `.ucagent`、`.git`、虚拟环境及越界软链接——例如增量 UT 应指向已有测试工作区）。
- **准备日志**：Master 为每次执行单独保存 `.ucagent/master_db/task_history/<task_id>/<client_id>/preparation.log`（不受 `--log`、`--log-file`、`--msg-file` 控制）。可在 Web 任务日志、Super TUI Console 或 API `/api/task/<task_id>/logs?channel=preparation&client_id=<client_id>` 查看（加 `download=true` 下载完整文件）。重试会新建 client 目录并保留旧日志，失败通知中会附上准备阶段、退出码和日志路径。

## 终端界面与导航

Global 会话仅在终端交互，不支持 `--ui web`、`--web-terminal` 或 `terminal_api_start`。`ucagent attach` 可以连接本机控制器，正常退出后可浏览保存的任务树。强制退出时可能只保留初始快照和部分输出。Web Master 展示同根 Single 和 Super，可从 Super 进入 Sub。

Global TUI 主体是对话，侧栏显示 Single、Super、Sub、工作流和执行状态。主对话只显示用户输入、模型消息及后端已公开输出的 thinking/reasoning；工具和框架日志、准备输出、`global_message: succeeded` 等操作结果与投递通知不进入 Messages。Global 请求失败显示在独立提示栏，实时事件仍可在 Console/API 查看；显式输入 `/help` 等界面命令时仍显示其响应。选择 Agent 打开详细消息，避免所有子级工具输出混在主对话里。

对话区与 Agent 树之间的分隔条支持鼠标拖动，或用 Ctrl-Left/Right、Ctrl-H/L 调整（终端缩小时会限制最小宽度防止挤没某一栏）。在当前 TUI 实例内切换页面会保留分隔比例，退出重开恢复默认宽度。

**Super 和 Sub 详情页**用于跟进进度和排查问题：Super 左侧 Mission 栏显示阶段、文件变更、工具调用和 Sub 列表，点开 Sub 可查看其指令、状态和结果；切换页面时任务继续运行，各页保留输入草稿、消息和分区大小。Agent 树与 Sub 标题使用 `序号-阶段英文名`（如 `1-parse_specification`、`2-check_interfaces`，嵌套阶段显示实际委派子阶段名）。Sub 结束后，待消息回放追上会在 Message 末尾追加一次 `Result`，左侧保留错误和产物详情。原地续跑 Super 后，Agent 树会保留之前执行的只读 Sub 历史（启用日志时可查看原消息文本日志，Master 重启后也能恢复；未完成的旧 Sub 标为 `interrupted`）。

页面数据拉取与显示规则如下：

首次进入 Super/Sub 时，先展示 Agent 树已有的任务状态；直接附着时先读取 Master 保存的状态。实时状态在后台约每秒更新，消息与日志按 0.25 秒间隔独立拉取，阶段时钟仍每秒刷新。慢速状态查询不会阻塞首屏、消息接收和输入。离开页面后暂停该页轮询，返回时保留已有内容并继续更新。

首次加载按当前 Agent 和尝试分别读取 Message 和 Console 最近的 200 个片段。后续增量连续读取，淘汰和截断会明确提示。离线页面读取已保存的事件，记录缺失时明确提示。

Super/Sub 的 **Messages** 只展示本级模型交互：任务和指导、模型回复、工具调用与返回。沿用原有消息渲染、工具结果格式和流式追加方式，保留标题、颜色、缩进、换行及已有的可读摘要，不新增消息卡片、折叠或工具调用合并。MCP 工具返回也沿用工具自身的显示规则：保留可读摘要，按该工具的规则隐藏内部协调字段，不把完整字典直接作为显示文本。工具实际返回给模型的数据不变；读取文件得到的 JSON 字符串仍按原文展示。外部 CLI 只展示框架传入及客户端公开的交互，不代表其完整私有模型历史。Super 不再混入 Sub 的对话；Sub 按 `sub_id` 和 `sub_attempt` 隔离。

下方 **Console** 直接显示系统运行输出，没有 HTTP 页签、System 小标题或分类切换栏。保留工具 INFO、已输出的 DEBUG、普通打印、多行诊断、命令输出及警告/错误，沿用原有格式；模型终端回显不重复加入。HTTP 事件不进入 Super/Sub 的 Console 或 Messages，但启用日志时仍写入所属 Agent 的系统日志文件。

Console 保留滚动位置和自动跟随状态。`clear` / Shift-Right 只清当前展示，不删除日志文件。显式命令及其响应直接显示在 Console；指导文本实际交付模型后进入 Messages。Global 的 TUI 主页展示编排对话与 Agent 树。

| 操作 | 用途 |
| --- | --- |
| 自然语言 | 发起任务、提问、描述后续工作 |
| `/agents` | 查询 Agent 状态 |
| `/open TASK_ID` | 打开指定 Single 或 Super |
| `/pause TASK_ID` | 暂停当前执行，保留 Single 或 Super 进程 |
| `/stop TASK_ID` | 结束本次执行，关闭 Single 或 Super 及其 Subs，保留任务和历史 |
| `/continue TASK_ID` | 继续存活的 Super 或继续 Single |
| `/resume TASK_ID [选项]` | 重启已退出的 Super，参见[重启规则](00_lifecycle.md#super-resume) |
| `/help` | 查看 Global 界面命令 |
| `q`、`quit`、`exit` 或 `Ctrl+Q` | 离开当前界面。输入命令可带 `/`。详情页返回上一级。 |
| Escape 或 `/back` | 从 Agent 页面返回上一级；优先关闭帮助、补全或 Console 翻页模式 |
| Ctrl-Left/Right 或 Ctrl-H/L | 调整 Global 左右分区；在 Super/Sub 页面调整左右分区 |
| Ctrl-Up/Down 或 Ctrl-K/J | 在 Super/Sub 页面调整上下分区 |
| F1 / Ctrl-T | 在 Super/Sub 页面查看快捷键 / 选择主题 |

`Ctrl+C` 只取消本会话的当前前台操作。在 Global 首页，这指本会话提交的对话。要运行工作流循环，请先用 `/open TASK_ID` 进入任务再输入 `loop`。处理恢复提示时按状态卡使用 `/resume`、`/reply` 或 `/budget`。

在 Super 页可以直接输入 `status`、`task_status` 等已注册的 Console 命令（也支持 `/status` 形式）；其他普通文本会作为补充指导在安全规划边界送达。在 Sub 页输入补充指导同样交给父 Super，不会直接改写正在运行的 Sub。要暂停当前 Super，在该页输入 `pause`，也可在 Global 首页输入 `/pause TASK_ID`。对单个 Sub 的暂停或取消请在父 Super 页面操作。

## 从另一终端查看

使用 `attach TASK --root DIR` 或 `attach --path TASK_DIR` 接入 Single 或 Super。使用 `attach --path ROOT` 查看 Global。以下示例中的任务与 Sub 标识请按实际 Agent 树填写。

```bash
ucagent attach --path workspace/task-1@Adder@toffee-ut@ut
ucagent attach --path workspace
ucagent attach task-1 --root workspace
ucagent attach task-1 --root workspace --sub stage-001-prepare-sub-001
```

`attach` 复用已有控制进程，关闭查看窗口不停止执行。进程结束后可只读查看已保存的执行。用 `--execution CLIENT_ID` 选择受管任务的历史执行。查看特定 Sub 尝试时再加 `--sub SUB_ID --attempt 2`，尝试编号从 1 开始。Global 按工作流目录和源目录范围限制可见任务。

同一管理根只运行一个 Master。关闭 Global 后，队列、运行中的任务和验收继续由 Master 管理。再次打开 Global 会恢复关联。自动发现仅限本机，Global 编排的执行使用本地进程。

## Global 可用工具

| 工具 | 用途 |
| --- | --- |
| ListDUTs | 查询 DUT 名称、原始或已准备来源路径 |
| ListWorkflows / ListLaunchProfiles | 查询工作流目录与启动配置 |
| StartWorkflowTask | 优先复用兼容任务；新任务异步准备，返回 `task_id` |
| ListAgents / AgentStatus | 分页查询任务摘要，或查询一个任务的当前详情与产物 |
| AgentHistory | 分页查询执行/Sub 历史，按 client_id、sub_id 读取详情 |
| MessageWorkflowTask | 向活动 Single 或 Super 投递补充指令 |
| ContinueWorkflowTask | 继续存活的 Super 或继续 Single |
| ResumeWorkflowTask | 重启已退出的 Super，可指定本次参数和起始阶段 |
| PauseWorkflowTask | 停止或暂停当前工作，保留 Single 或 Super 进程 |
| CancelWorkflowTask | 结束本次执行，关闭 Single 或 Super 及其 Subs，保留文件和历史 |
| ReadAgentArtifact | 有界读取已验收产物，复核文件摘要 |

完成结果中包含 `dut_name` 和 `source_workspace`，方便后续基于同一个 DUT 发起新任务。不同工作流默认都从同一份原始文件独立准备，而不会把上一任务的整个工作区直接当成输入；任务完成结果会自动回到 Global 对话中（无需反复轮询状态）。串联工作流时，Global 会等上游产物验收后再启动下游，通过 `inputs` 里的 `task_id`、`client_id`、`path` 指定已验收产物并复制到目标 `inputs/` 目录。

## 验收与历史

一个 Single 或 Multi 任务要算成功验收，需要同时满足：正常退出、有效运行回执、正确的 task/workspace/client 身份、阶段全部完成以及输出文件和摘要校验通过（阶段完成与跳过规则沿用工作流定义，业务正确性由 Checker 判定，Global 仅通过文本回复不能宣布成功）。

`ReadAgentArtifact` 默认最多返回 64 KiB，单次上限 1 MiB。验收时产物会被复制到只读历史快照中，之后业务目录的改动不会影响已验收版本；读取和下游输入复制都会重新核对快照摘要。

永久删除任务后，Master 清除该任务的工作区和执行历史。Global 收到一次通知，关闭对应引用并继续处理其他任务。只想结束本次执行并保留历史时用 `/stop TASK_ID`。

会话默认保留全部待处理消息和最近 20 条终态消息（每轮最近 assistant 回复最多存 2000 字符并标记截断，供重启恢复上下文使用，不受日志开关影响）；更早的终态记录只在 `inbox_history/` 保存 ID、请求关联和投递去重信息，不存消息正文。队列上限为 1000 条，满额后需等处理完成再发送。Master 通过 SQLite 事务提交变更记录，重启时按需读取，详细存储边界见[开发架构](../03_develop/12_multi_agent_architecture.md)。

### 状态与证据索引

| 位置（相对管理根） | 用途与边界 |
| --- | --- |
| `.ucagent/master_db/management.sqlite3` | 共享任务、工作区、执行/Sub 历史、请求预算与变更游标；进程事实另行探测 |
| `global/.ucagent/session.json` / `session.sqlite3` | 身份清单，以及按需读取的任务引用、请求关联与通知位置；不拥有任务调度 |
| 同会话的 `inbox.json` | 有界对话恢复窗口与待处理输入；不是成功凭据 |
| `.ucagent/master_db/task_history/<task_id>/<client_id>/preparation.log` | 新任务准备日志 |
| `.ucagent/master_db/task_history/<task_id>/<client_id>/` | 每次执行的验收产物与日志文件；历史状态在 management.sqlite3 中索引保存 |
| 该次历史的 `accepted/` | 已验收回执与产物快照 |
| `task-<N>@<DUT>@<app>@<workflow>[@<name>]/.ucagent/ucagent_info.json` | 任务统一进度：阶段与批次状态、Super 预算、待处理事项和指导（默认文件名） |
| `task-<N>@<DUT>@<app>@<workflow>[@<name>]/` | 原地续跑的业务工作区 |

全局业务身份本身不含 `attempt`：Super 内部用 `sub_attempt` 标识一次 Sub 执行，累计预算另行统计；实际 Sub ID 由框架按 `stage-NNN-<阶段名>-sub-NNN` 分配（规则与计划内引用见 [Multi-Agent 委派规范](11_multi_agent.md)）。事件使用 `id/time/generation/cursor/gap`，断开重连视图不会改变业务身份。

Master 异常退出后，未完成的准备工作会明确标记失败并保留部分资产，无法确认退出码的执行也会保持失败状态；未知容器状态将继续占用工作区，预算、待审核和待回复事项也不会因重启自动通过。排查问题时请按同一 `task_id/client_id` 关联线索（见[运行排障](14_troubleshooting.md)），同时注意不要把包含连接凭据的 `connection.json` 复制到公开报告中。

### 消息与日志的本地保存

`--log`、`--log-file PATH`、`--msg-file PATH` 中任一参数都会启用系统和消息两类文本日志。关闭文本日志后，仍保存有界的界面回放记录、任务状态、证据、检查点和对话恢复状态。

Global 默认将文本日志写入 `log/global/`。显式路径选择 Global 的日志文件，Super 继承文件名，在自身任务目录按执行保存。Sub 日志按尝试次数隔离。

```text
task-1@Adder@toffee-ut@ut@Adder/log/<run_id>/<client_id>/
  ucagent-log.log
  ucagent-msg.log
  sub/sub-<encoded_sub_id>/attempt-<N>/
    ucagent-log.log
    ucagent-msg.log
```

日志收集、轮转和查询规则如下：

每个实时视图最多保留 10000 个片段、约 1 MiB 文本。`GET /api/events?view=message` 和 `view=console` 独立分页。两路默认落盘，与 `--log` 无关。每次执行的各路记录按序列化大小在 1 MiB 轮转，保留一个上一段，单条大记录可能越过轮转阈值。single 和 Global 保存在当前用户的 `~/.ucagent/executions/` 下。受管任务保存在 Master 的 `task_history/<task_id>/<client_id>/` 下，Sub 按标识与尝试次数筛选。仅覆盖框架捕获或后端公开的内容。

使用 Master `GET /api/task/{task_id}/logs?client_id=...&channel=messages` 查看消息文本尾部，`channel=system` 查看系统日志；可指定 `sub_id`、`sub_attempt` 选择 Sub，`backup=0..5` 选择当前或备份文件，`download=true` 下载该文件。Task 日志默认展示对应 Super 的两类文本日志及独立的准备日志。准备阶段尚无执行记录时，Console 展示可用的准备日志。

受管子进程仅保留有限启动诊断；CLI 通过管道读取输出，不生成额外 stdout/stderr 全量文件。Web Console 默认在内存保留诊断尾部，显式指定捕获路径时实时追加完整输出。准备/编译日志及外部 CLI 自己管理的历史不受这三个参数统一控制。已有日志和旧事件文件不会自动删除。

## 待处理任务与界面恢复

Master 请求超时时，Global 保留上次任务树，逐步增加重试间隔，最长等待 30 秒再重试。连续三次失败后连接状态显示为 `disconnected`，会话和已受理任务继续运行。连接恢复后，Global 从保存的游标接收更新，并分批核对活跃任务。断线期间请留意快照时间，界面数据可能已过期。

续跑命令发出后若未收到确认，请先通过 `AgentStatus` 检查实际执行状态。已取得操作 ID 时，Global 继续查询原操作。结果未知的命令会标为阻塞，避免重复执行。管理根、协议或访问范围校验失败时，需要操作员检查。

- **Global 首页**：保持对话区、Agent 树和输入框布局，顶部统计运行与待处理任务，Agent 树标出具体暂停类别，底部提示应打开哪个 Super 处理（每次状态变化只发一条通知）。
- **Super 与 Sub 页**：Super 保留 Mission / Messages / Console 布局，并在 Messages 上方显示执行状态卡（暂停时展开原因、当前规划消耗和可用操作，区分 Agent 报告、条件检查和调用证据；额度弹窗按明确增量提交追加，审核延续原有入口与版本校验）。Sub 只展示自身分配阶段、工具统计、工具结果与自身 Console，并在尝试结束后提示“交由 Super 处理”及父 Super 入口（在 Sub 输入框键入的文字会作为指导传给 Super）。
- **快照与历史排序**：Sub 列表与历史按阶段、启动时间和序号排序（旧执行标为 `previous run`）。正常结束任务会等待 Sub 收尾并保存最终展示快照，结束后详情变为只读并停止计时；运行期间也会定期保存快照，若异常退出则显示最后一次保存的内容并标注最终快照不可用（已完成 Sub 保留原结果，未完成 Sub 按任务终态标为 `cancelled` 或 `interrupted`；展示快照不替代验收证据）。

Super 进程仍在时用 `/continue TASK_ID`。退出后用 `/resume TASK_ID`，例如 `/resume task-1 --from-stage 0 --max-subs 3`。工具调用通过 `message` 提供本次指导。预算追加与正式审核仍走 [Super 操作入口](11_multi_agent.md#分类处理暂停与恢复)。


## 长时间运行与历史查询

Global 任务树每页最多展示 50 个摘要，可用 `/next` 和 `/first` 翻页（常规刷新读取变更游标）。打开 Super 后再按需加载 Sub 详情与历史，用 `/subs-next`、`/subs-first` 翻页；切走的隐藏详情页会暂停轮询，只保留最近两个隐藏页的草稿和滚动位置（更早的页面会释放并在重开时重载），输入历史最多保留 100 条。

接口查询方面，`ListAgents(after="", limit=50)` 返回 `cursor` 和 `has_more`；`AgentHistory(task_id=..., kind="executions"|"subs")` 分别分页查询执行历史和 Sub 历史，传入 `client_id` 和 `sub_id` 可定位到单个 Sub 的完整归档结果（主摘要不再携带全量历史正文和日志）。

管理数据的版本要求和资源边界见 [Multi-Agent 开发架构](../03_develop/12_multi_agent_architecture.md#历史存储与资源边界)。归档本身不会降低验收标准，也不会重置请求预算或通知去重记录。


### Agent 主状态与进程生命周期

Global 任务树、Super 页和 Sub 页共用同一套主状态 `status` 规则：排队中统一显示 `queued`（Master 进程字段仍保留 `waiting`）；Super 进程存活时，主状态反映真实执行情况（`idle`、`running`、`pausing`、`paused`、`waiting_human`、`completed` 或 `failed`），而启动、关闭和进程终态优先于历史执行快照。进程生命周期和证据验收则分别由 `process_status` 和 `evidence_status` 独立表达。

状态流转与各端口径如下：

- **人工暂停与等待**：操作员主动暂停为 `paused`，需要补充输入、审核、处理环境问题或追加预算时为 `waiting_human`（Global 待人工处理计数同口径）。由 Super 调度器统一维护执行事实，Runtime 把 `waiting_plan` 映射为 `idle`、把 `needs_attention` 映射为 `waiting_human`，各界面直接展示同一结果。Super 提交计划后结束规划调用属于正常调度，只读对话也不改变工作流状态；Global 对新暂停通知先向存活实例核实，避免旧心跳误触发提示。自动通知会标记为运行时事件，模型历史仅包含当前回合前的消息，不提前混入排队中的后续指令。
- **Sub 与 Super 终态**：Sub 提交后主状态变为 `validating`，通过后变为 `verified`（界面显示 **Verified**，详情 `state` 保留 `submitted`、`verified` 等调度事实；`needs_attention` 单独保留用于请求 Super 协调，不一定需要人工）。注意 Sub 的 **Verified** 仅表示该子任务通过；Super 的 `completed` 展示为 **Execution complete**（执行完成），只有 Master 同时给出 `task_outcome=succeeded` 和 `evidence_status=accepted` 才代表整个任务验收通过。控制操作的 `succeeded` 仅代表动作已受理（重放旧暂停不会再次暂停已恢复任务，新暂停会取消待执行的续跑）。
- **警告与失败隔离**：展示快照采集或 Sub 追踪导出失败不会把已验收的 `succeeded` / `verified` 改成 `failed`，只会在树和详情中显示警告计数与原因（采集失败时保留最近有效快照并标注不完整，心跳和验收继续）。只有保存进度、产物校验、执行收尾、结果上报或最终心跳本身失败时，才会阻止成功验收并记录具体出错环节（阶段全部完成也不能代替 Sub 的正式结果提交）。

## 本地会话接口

启用 CMD API 的 Global 在 `GET /api/session` 发布协议和能力列表。客户端核对管理根与控制器身份后，后续请求用 `expected_client_id` 固定 Global。任务的 `client_id` 单独选择目标执行。

在 `/api/session` 下，`tasks`、`counts`、`changes` 和 `children` 共享当前可见范围。`actor` 返回任务快照和当前会话的工作流操作。`events` 和 `logs` 按执行及 Sub 尝试隔离。`files`、`file` 只读访问在线执行或活动 Sub 的工作区，文本预览限制为 2 MiB。`operation` 查询父执行的操作结果。

通过 `POST /api/session/action` 提交输入或控制。用户消息可以提供稳定的 `submission_id`，相同内容重试返回原投递凭据，内容冲突返回 HTTP 409。`messages` 按 `before` 游标读取仍保留的回合。指导、命令确认与审核交给任务控制器，审核携带阶段索引和观察到的控制版本。退出 Global 后，已托管的工作流仍可继续执行。

当能力列表包含 `workbench` 时，`GET /api/session/catalog` 返回当前可选的 DUT、工作流和启动配置。`issues` 分页返回可见的待人工处理任务及恢复动作。提交前重新读取 `actor` 核对问题和阶段版本。直接启动时向 `action` 提交 `action=start_workflow`、`session_id`、`submission_id` 和遵循 Global 编排规则的 `request`。已确认的同一请求可重放回执，内容冲突或上次未确认时返回 409，请先核对任务。

`history` 按 `task_id` 列出执行，增加 `client_id` 可查看指定执行的 Sub 尝试，支持 `after` 或 `before` 游标。`stage` 以任务、执行和阶段 `index` 读取在线阶段输出及文件变更，不写入历史。`artifact` 以任务、执行和 `path` 读取已验收且摘要校验通过的产物，最多预览 1 MiB。

### 可选工作台能力

客户端应先读取协议与能力。独立客户端 `uc-desktop` 使用协议 1 和 `messages`，按能力开启下列查询。升级后请让 Global 和 Master 都运行配套版本。所有查询都沿用 Global 的可见范围，客户端应带上 `expected_client_id`。

- `task_search` 允许 `GET /api/session/tasks` 使用 `query` 在任务编号、名称、DUT 和工作流中查找子串，最多 128 个字符。`filter_by` 可选 `active`、`ended`、`waiting_human`、`single`、`super`。更改条件时清空分页游标。后续页保持条件，`after` 和 `before` 只能选一个。
- `related_tasks` 提供 `GET /api/session/related`。同一页可重复传入 `request_id`，一次 1 至 20 项，最多检查 100 条关联记录。结果不受左侧任务分页影响。
- `submission_query` 提供 `GET /api/session/submission?submission_id=...`。`unknown` 表示没有查到记录，`submitted` 表示还没有确定回执，`succeeded` 和 `blocked` 附带原始受理结果 `receipt`。查询不会启动任务。受理成功与任务完成是两个状态。回执未确认时请先核对原任务，避免更换编号重复提交。
- `result_view` 提供 `GET /api/session/result?task_id=...&client_id=...`。仅限执行成功且证据已验收的任务。应用可返回通用结果摘要，未提供摘要时返回 `null`。无效摘要不会改变验收结论。可继续从 `artifact` 查看验收产物。
