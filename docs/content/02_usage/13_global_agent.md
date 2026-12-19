
# Global Agent：常驻对话与工作流会话

Global 是多 Agent 模式的对话入口。你可以在同一会话中查看有哪些工作流、提交任务、追问已有任务的进度和结果。任务完成后，对话可以继续。

Global 根据你的要求选择工作流。每个工作流任务由一个 Super 负责，按阶段分配工作给 Sub，检查结果，再交给 Global 汇总。已有任务的暂停、恢复和验收见[任务生命周期](00_lifecycle.md)。

## 启动与输入

先[安装 UCAgent 并连接模型](../01_start/00_installation.md)，再从项目目录启动 Global：

```bash
ucagent --agent-mode multi --backend opencode --tui --log
```

默认创建或打开 `./workspace` 下的[项目工作区](15_workspaces.md)。在对话框里可以先问：

> 当前项目有哪些可用的工作流？请列出各自需要的输入和能交付的文件，先不要启动任务。

提交任务时写清目标、输入所在目录和要使用的应用。例如，要用 ToffeeUT 做单元验证，需另外准备[仿真工具](../01_start/00_installation.md#4-rtl-构建与仿真)以及[教程中的输入文件](../01_start/first_verification.md#adder-input)。将 `Adder/` 放在启动目录下，输入：

> 用 ToffeeUT 验证启动目录下的 Adder/。按 README.md 里的要求运行测试，完成后告诉我报告在哪里、哪些要求还没有验证。

可以直接从命令行提交任务或使用源码仓库的 Make 入口，见[多 Agent 启动](11_multi_agent.md)。

Global 会自动准备任务工作区并启动 Super，你可以在右侧边栏选中任务查看进度。ToffeeUT 的报告和运行证据位于任务工作区的 `ut_project/`（参见[结果分析](../01_start/06_summary.md)），其他 ToffeeUT 工作流和已有工程操作见[用户指南](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md)。

工作流匹配和启动入口遵循以下规则：

- 发起新的单元验证且未指定工作流时，Global 优先选用可用的 `toffee-ut:ut`；继续已有任务则沿用原工作流。只要未要求另开独立任务，Global 会优先复用唯一的兼容任务（有多个候选时会提示选择）。指定的源码目录须位于项目目录或已配置的来源根目录内。
- `--agent-mode multi` 与 `--as-master` 是两种不同的启动入口，不能混在同一条启动命令中。Multi 模式会自动连接同一项目正在运行的 Master，或按需拉起同一个 Master 服务，因此 Web 与 Multi 共享任务、工作区、队列和控制接口。职责上，Global 负责跨工作流选型，Super 只负责当前选定工作流。

## 提交后怎么跟进？

1. **找任务。** 在右侧 Agents 树中选中任务，或输入 `/agents` 找到编号，再输入 `/open task-000001`（替换为实际编号）查看 Super 阶段。按 `Esc` 返回。
2. **补充要求。** 告诉 Global 任务编号和新增要求。任务已暂停时，明确要求继续，或输入 `/continue task-000001`。等待审核或追加额度时，在 [Super 页面处理](11_multi_agent.md#分类处理暂停与恢复)。
3. **核对结果。** 询问任务是否通过验收、交付文件在哪里、还有哪些未解决的问题；按[验收与历史](#验收与历史)确认文件属于哪次执行。

要另起一项，请明确说“新建独立任务”；有多个兼容候选时指定任务编号。要把交付文件传给另一个工作流，见[工作流接力](12_workflow_handoff.md)。

## 配置工作流目录

默认情况下，Global 会列出发现的工作流。只有需要限制可选范围或并发数时才需配置策略；以下示例将目录限制为 `toffee-ut:ut`。

```yaml
multi:
  global:
    policy:
      application_selectors: []
      allowed_workflows: [toffee-ut:ut]
      target_configs: {}
      max_parallel_supers: 2
      max_runs_per_request: 12
      workspace_roots: []
      resources: {simulator: 1}
    launch_profiles:
      standard:
        super:
          agent: {}
          delegation: {max_parallel_subs: 2}
          launch: {no_embed_tools: null}
        max_attempts: 2
        preparation_timeout: 900
        resources: [simulator]
```

- **插件发现**：启动时会自动扫描已安装插件、仓库内插件及 `plugin.search_paths` 中的插件（可用 `multi.global.policy.application_selectors` 显式指定来源并消除同名冲突）。目录发现只导入声明信息，不会激活业务工具或阶段；请仅配置可信路径（单个插件加载失败不影响其余插件）。
- **目录限制**：`allowed_workflows` 留空表示开放全部已发现的工作流；非空时则严格限制为列出的 `application-ID:workflow-name`。目录会列出各工作流的用途、输入、输出、准备参数及不可用原因。UCAgent wheel 已内置 ToffeeUT，Formal 等其他插件须提前安装或放在搜索路径下，新增插件后需重启 Global 生效。
- **Launch Profile**：Profile 通过 `super.agent`、`super.delegation` 和 `super.launch` 分别覆盖执行、调度与启动行为（未写字段沿用继承，详见[参数归属、继承和覆盖](11_multi_agent.md#参数归属继承和覆盖)）。`launch_profiles` 由操作者预先定义，Global 只按名称选用（目录查询会隐去敏感配置值），不会拼装任意 shell、argv 或配置覆盖。
- **配置优先级**：子级配置文件按 `target_configs[workflow]` → profile 的 `config` → Global 启动配置的顺序生效。CLI 上的任务配置覆盖、输出目录和显式 Skill 开关会向下传递；启动模式和进程身份由框架固定。
- **工具与并发限制**：`super.launch.no_embed_tools: null` 按 backend 能力决定工具路径，`true` 强制使用外部工具（需要 MCP 时自动监听动态分配的本机端口）。`max_parallel_supers` 限制同时准备或执行的 Super 数，profile 的 `super.delegation.max_parallel_subs` 限制该 Super 下的 Sub 并发数；`resources` 会扣减同名资源容量（例如 `simulator: 1` 会让需要它的 Super 串行运行）。
- **请求与重试预算**：`max_runs_per_request` 限制单次用户请求及后续自动触发的启动总次数（重试也计入预算）；`max_attempts` 限制失败序列中的初次执行与重试总次数（主动取消不计为失败，重连不消耗启动预算，原地续跑也不清零失败计数）。
- **目录与默认会话**：项目目录默认为启动目录下的 `workspace/`（可用位置参数或 `MULTI_WORKSPACE` 指定），用来保存项目状态，与 DUT 源码分开。源码搜索默认扫描项目根和首次启动目录（非空 `workspace_roots` 可替换额外来源根，其中的相对路径按项目目录解析）。Global 默认恢复同一项目的 `default` 持久会话（`<project>/output/default/global/`），任务和结果归属 Master 管理；新任务按 `task-000001` 递增编号，工作区位于 `<multi.global.policy.root>/task-000001/workspace/`（未配置 root 时沿用 `output`）。

### 默认会话、续跑与自动退出

关闭后重开 Global 会恢复任务关联、请求状态以及最近的用户/助手消息。之前被中断的模型调用会标为 `interrupted`（不会自动重放工具调用，且底层模型客户端的私有上下文不保证恢复）。同一管理根只允许一个 Master 写入数据库，同一项目只允许一个 Global 控制器。

默认目录布局如下，通常无需覆盖输出根；如需把会话和新任务改存到项目内其他子目录，可配置 `multi.global.policy.root`：

```text
<project>/output/
  default/                  # 持久 Global 会话
    session.json / inbox.json
    global/                 # Global 控制器工作区
  task-000001/workspace/     # 新 Super 的业务工作区
  task-000002/workspace/
```

输出根与路径规则如下：

- **项目根归属**：输出根必须位于项目管理根内，任务统一由项目所属 Master 管理（Web Projects 在所选项目根执行，Launch 上传/编译入口则会分配受管任务工作区）。任务编号由同一个 Master 连续递增，不会因更换输出目录而清零；已有任务按数据库记录的原路径续跑，不会自动搬迁。
- **发现与 `--output`**：输出目录树本身不参与 DUT 自动发现、源码指纹计算或新工作区复制（显式指定已有业务工作区续跑仍会执行原有校验）。注意 `--output` 指定的是子工作流自身的产物目录，与 `multi.global.policy.root` 含义不同。
- **服务端口**：本地 Super 的自动服务端口在监听时由操作系统分配并上报给 Master（重启会重新分配）；显式指定的端口按指定值绑定，冲突时直接报错。

控制已有任务时，各个工具的语义分工明确：

- **续跑与复用（`ContinueSuper` / `StartSuper`）**：对已有任务说“继续”“重启”“恢复”“再试一次”统一触发 `ContinueSuper(task_id, message="")`——保留原任务与已保存进度，必要时自动拉起进程，将新回复或补充要求放入 `message` 即可（无需手选进程或问题 ID）。`StartSuper` 找到唯一兼容的未完成任务时也走同一续跑路径，找到已验收任务则直接复用结果；存在多个兼容候选时需要指定 `task_id` 或 `workspace_id`，仅在无兼容任务或明确传入 `independent=true` 时才新建。
- **异步状态与暂停/取消（`PauseSuper` / `CancelSuper` / `MessageSuper`）**：续跑操作返回 `pending`、`succeeded`、`blocked` 或 `cancelled`（表示控制动作本身的状态，与任务是否完成分开；Global 会自动跟进后续状态）。需要暂停时调用 `PauseSuper`（仅作用于已启动且未关闭的 Super，会中断当前执行中的 Sub 并保留 Super 进程；排队或准备中的任务需等待启动完成或直接取消，暂停不可用时如实报告当前状态，不会偷偷改成结束或重拉起）；只有明确要求“结束”“取消任务”“终止进程”时才调用 `CancelSuper` 关闭 Super 及其 Subs 并保留文件与历史。混合指令按任务拆开执行（如“停止 A，结束 B”分别调用 `PauseSuper(A)` 和 `CancelSuper(B)`）；`MessageSuper` 只补充指导，不触发续跑。
- **请求预算与去重**：一条用户请求可关联多个 Super（由 `request_id` 归属并扣减启动预算），续跑、暂停与取消按消息、任务和操作去重（重放仅返回已有结果；取消后仍可用新的明确用户指令继续原任务，且不重置请求预算或失败计数）。若旧执行仍在关闭，新的续跑会等待旧进程退出（再次取消可撤回等待）；已完成的续跑记录不会因后续结束任务而被改写。
- **自动通知边界**：状态通知可以推进用户预先交代的后续新任务，但不会自行继续、暂停或取消现有任务（包括不能借 `StartSuper` 绕过），遇到新中断时需由用户下达新指令。Global 重启后，未完成的控制操作标为 `blocked` 不再自动重放；在界面直接输入 `/continue TASK_ID`、`/pause TASK_ID` 或 `/cancel TASK_ID` 每次均算作一次新操作。

控制记录保存在会话的 `session.sqlite3` 中。如果启动时提示需要导入控制记录，请先停止 Global，再对 `<project>/output/default/`（或自定义输出根下的 `default/`）执行 `python -m ucagent.runtime.task_store import-controls <session_directory>`：命令会先备份 `session.before-controls.sqlite3`，再原子转换记录（任务、工作区和预算保持不变，也不会自动启动任务），完成后重启 Global 核对状态再手动续跑。如果报控制记录缺失，请从已验证的备份恢复会话，不要删库绕过去重。

旧 Web 或独立工作区可以通过准确的 `source_workspace` 或 `workspace_id` 续跑：Master 会复用现有 relaunch 校验，核对 DUT、工作流与保存配置（无法确认兼容性时直接拒绝，不会仅凭模块同名放行）。当源文件内容（含 `.include/defs.vh` 等普通隐藏输入）、准备参数或业务配置发生变化时，旧的成功证据不再复用；若入队后输入文件又被修改，准备阶段会直接报错，请基于更新后的源文件重新提交（旧指纹算法生成的任务也需重新验证）。

需要注意，仅仅打开 Global 不会自动恢复已暂停的任务。手动续跑时会先恢复 Super 状态并登记服务，再传入本次续跑指导、检查恢复条件并启动规划（避免先用旧的启动提示词盲跑一轮）；原始任务目标保留，新增要求作为补充指导，审核与预算决定仍通过人工入口处理。

启用 `--exit-on-completion` 后，Global 会等待已接收请求与结果通知全部处理完、所有 Super 进入终态、且 Global 没有活动模型操作后再退出，并依据请求处理和任务结果设置退出码（单个 Sub 提交或某个 Super 结束不会直接让 Global 退出）。未启用时，完成后继续等待用户指令；挂起的存活任务需先按恢复规则处理。

已入队的启动声明保存在 Master 的私有启动材料中，并通过匿名文件描述符传给子进程（不出现在 argv 或普通任务 JSON 中）：`private_launch` 目录权限为 `0700`，材料文件为 `0600`，任务与历史记录仅保存引用。备份或恢复 Master 时需一并保留这些材料（仍被历史任务引用的会保留，其余随持久化清理）。`ContinueSuper` 拉起新进程时会读取当前 Global 的执行声明和显式覆盖，同时保持任务身份与业务恢复校验不变（不影响已经在运行的 Super）。

## DUT 选择与工作区准备

`ListDUTs` 会对项目根和额外来源根目录执行有界扫描（最多 3 层子目录、2000 个目录，返回最多 200 个候选），识别原始 RTL 和 `<DUT>_RTL` 工作区并跳过隐藏运行目录。如果源码位于更深层目录或属于非 RTL 任务，请显式指定 `dut_name` 和 `source_workspace`（路径须在允许的根范围内，不可把 Global 运行状态目录当成输入）。

`StartSuper` 会按任务解析 DUT、工作流和准备参数：

- **准备状态与超时**：进程状态依次为 `waiting → preparing → starting → running → stopped/failed`（`task_outcome` 和 `evidence_status` 单独记录业务结果与证据验收），准备阶段计入并发与 profile 资源配额，界面会实时展示进度。取消任务会终止准备命令，准备失败则不启动 Super；`ContinueSuper` 重试失败的准备时，会先把部分文件保留在原 client 的 `preparation/` 历史中再复用同一 task/workspace（不影响已运行任务的产物）。profile 的 `preparation_timeout` 默认为 900 秒。
- **常见工作流的准备方式**：`toffee-ut:ut` 会将原始 DUT 整理到 `<DUT>/` 并保留 README、RTL 与 include 相对路径（已有 ToffeeUT 工程保持原布局；也能识别平铺工作区根目录的 `<DUT>.v/.sv` 和 README），清点初始化后由 `BuildToffeeDUT` 调用 Picker/Verilator 生成 `{OUT}/dut/<DUT>/`；`formal:formal` 从原始 RTL 或 `<DUT>_RTL` 整理 `<DUT>/`，不带入 UT 测试和模拟器接口（所需 EDA 工具由操作者配置）；未声明准备钩子的工作流会安全复制源目录（跳过 `.ucagent`、`.git`、虚拟环境及越界软链接——例如增量 UT 应指向已有测试工作区）。
- **准备日志**：Master 为每次执行单独保存 `.ucagent/master_db/task_history/<task_id>/<client_id>/preparation.log`（不受 `--log`、`--log-file`、`--msg-file` 控制）。可在 Web 任务日志、Super TUI Console 或 API `/api/task/<task_id>/logs?channel=preparation&client_id=<client_id>` 查看（加 `download=true` 下载完整文件）。重试会新建 client 目录并保留旧日志，失败通知中会附上准备阶段、退出码和日志路径。

## 两种界面与导航

**Global 首页**用于对话和切换任务：左侧显示对话消息，右侧列出任务及执行状态。请求失败时先看顶部提示栏；要查看具体工具输出，请在右侧选中执行该操作的 Agent。

对话区与 Agent 树之间的分隔条支持鼠标拖动，或用 Ctrl-Left/Right、Ctrl-H/L 调整（终端缩小时会限制最小宽度防止挤没某一栏）。在当前 TUI 实例内切换页面会保留分隔比例，退出重开恢复默认宽度。

**Super 和 Sub 详情页**用于跟进进度和排查问题：Super 左侧 Mission 栏显示阶段、文件变更、工具调用和 Sub 列表，点开 Sub 可查看其指令、状态和结果；切换页面时任务继续运行，各页保留输入草稿、消息和分区大小。Agent 树与 Sub 标题使用 `序号-阶段英文名`（如 `1-parse_specification`、`2-check_interfaces`，嵌套阶段显示实际委派子阶段名）。Sub 结束后，待消息回放追上会在 Message 末尾追加一次 `Result`，左侧保留错误和产物详情。原地续跑 Super 后，Agent 树会保留之前执行的只读 Sub 历史（启用日志时可查看原消息文本日志，Master 重启后也能恢复；未完成的旧 Sub 标为 `interrupted`）。

页面数据拉取与显示规则如下：

- **后台轮询与首屏加载**：首次进入 Super/Sub 时先显示 Agent 树已有状态（直接附着时先读 Master 已保存状态）；之后在后台大约每秒更新一次状态和阶段时钟，每 0.25 秒独立拉取消息与日志，慢查询不会阻塞首屏和输入，离开页面后暂停轮询并保留已有内容。
- **初始条数与离线展示**：首次加载只取当前 Agent、当前执行最近 200 条 `activity` 和 200 条 `system` 事件（事件属于输出片段而非完整消息，界面字符/行数上限生效，缓冲被覆盖时会提示；有积压时自动续读）。离线页面直接读取已启用的消息文本日志并展示系统日志路径，不会从头重放完整执行。
- **Messages 区**：只展示本级模型的任务/指导、模型回复与工具调用结果，沿用原有流式排版、颜色、缩进与摘要（MCP 工具按自身规则展示摘要并隐藏内部协调字段，而文件读取返回的 JSON 字符串保持原文）。外部 CLI 只展示框架传入和客户端公开的交互，不包含其私有模型历史；Super 与 Sub 对话完全分开，Sub 页面按 `sub_id` 和 `sub_attempt` 精确隔离。
- **Console 区**：直接展示工具 INFO、已输出的 DEBUG、普通打印、多行诊断、命令输出和警告/错误，沿用原有格式（不重复回显模型终端，HTTP 事件只写入系统日志文件）。Console 保留滚动位置与自动跟随状态，`clear` / Shift-Right 只清当前屏幕；显式命令直接显示在 Console，指导文本交付模型后进入 Messages。Global 首页和 Web 各自保留独立的实时视图。

| 操作 | 用途 |
| --- | --- |
| 自然语言 | 发起任务、提问、描述后续工作 |
| `/agents` | 查询 Agent 状态 |
| `/open TASK_ID` | 打开指定 Super |
| `/pause TASK_ID` | 暂停当前执行，保留 Super 进程 |
| `/cancel TASK_ID` | 结束本次执行，关闭 Super 及其 Subs |
| `/continue TASK_ID` | 保留已保存进度，继续原任务 |
| `/help` | 查看 Global 界面命令 |
| `/quit` | Global 首页关闭宿主并回收子进程；Super/Sub 页面返回上一级 |
| Ctrl-Q | Global 首页返回 Console，任务继续；Super/Sub 页面返回上一级 |
| Escape 或 `/back` | 从 Agent 页面返回上一级；优先关闭帮助、补全或 Console 翻页模式 |
| Ctrl-Left/Right 或 Ctrl-H/L | 调整 Global 左右分区；在 Super/Sub 页面调整左右分区 |
| Ctrl-Up/Down 或 Ctrl-K/J | 在 Super/Sub 页面调整上下分区 |
| F1 / Ctrl-T | 在 Super/Sub 页面查看快捷键 / 选择主题 |

在 Global 首页，不带斜杠的 `q`、`quit`、`exit` 会被当作普通对话消息发送。需要处理恢复提示时，先 `/open TASK_ID` 进入 Super 页，再按状态卡提示使用 `/resume`、`/reply` 或 `/budget`。

在 Super 页可以直接输入 `status`、`task_status` 等已注册的 Console 命令（也支持 `/status` 形式）；其他普通文本会作为补充指导在安全规划边界送达。在 Sub 页输入补充指导同样交给父 Super，不会直接改写正在运行的 Sub。Super 页按 Ctrl-C 只暂停当前 Super（其他 Super 继续），对单个 Sub 的暂停或取消请在父 Super 页面操作。

## 从另一终端查看

会话目录可从 ListAgents 获取，默认为项目下的 `output/default/`（自定义输出根时为 `<multi.global.policy.root>/default/`）：

```bash
ucagent attach /absolute/path/to/session_dir --agent task-000001
```

`attach` 只连接到已有的运行实例（或查看 Master 保存的只读状态与消息），不会新建 Agent 或重跑工作流；关闭查看窗口也不会停止任务（任务结束后只要 Master 在线即可查看历史，Master 离线时需先重开项目管理服务）。

目前支持同根本地 Master 自动发现以及本地受管进程执行：连接外部已运行的 Master 时，关闭 Global 只是脱离视图；如果 Master 由当前 Global 拉起，关闭 Global 前会结束所引用任务的执行并保存进度（重开继续复用同一管理空间）。远程自动发现和受管工作流的容器执行暂未开放；另请注意，工作区和进程隔离不等同于操作系统级安全沙箱。

## Global 可用工具

| 工具 | 用途 |
| --- | --- |
| ListDUTs | 查询 DUT 名称、原始或已准备来源路径 |
| ListWorkflows / ListLaunchProfiles | 查询工作流目录与启动配置 |
| StartSuper | 优先复用兼容任务；新任务异步准备，返回 `task_id` |
| ListAgents / AgentStatus | 分页查询任务摘要，或查询一个任务的当前详情与产物 |
| AgentHistory | 分页查询执行/Sub 历史，按 client_id、sub_id 读取详情 |
| MessageSuper | 向活动 Super 投递补充指令 |
| ContinueSuper | 继续原任务，需要时自动恢复进程 |
| PauseSuper | 停止/暂停当前工作，保留 Super 进程 |
| CancelSuper | 结束本次执行，关闭 Super 及其 Subs，保留文件和历史 |
| ReadAgentArtifact | 有界读取已验收产物，复核文件摘要 |

完成结果中包含 `dut_name` 和 `source_workspace`，方便后续基于同一个 DUT 发起新任务。不同工作流默认都从同一份原始文件独立准备，而不会把上一任务的整个工作区直接当成输入；任务完成结果会自动回到 Global 对话中（无需反复轮询状态）。串联工作流时，Global 会等上游产物验收后再启动下游，通过 `inputs` 里的 `task_id`、`client_id`、`path` 指定已验收产物并复制到目标 `inputs/` 目录。

## 验收与历史

一个 Super 任务要算成功验收，需要同时满足：正常退出、有效运行回执、正确的 task/workspace/client 身份、阶段全部完成以及输出文件和摘要校验通过（阶段完成与跳过规则沿用工作流定义，业务正确性由 Checker 判定，Global 仅通过文本回复不能宣布成功）。

`ReadAgentArtifact` 默认最多返回 64 KiB，单次上限 1 MiB。验收时产物会被复制到只读历史快照中，之后业务目录的改动不会影响已验收版本；读取和下游输入复制都会重新核对快照摘要。

在 Web 中删除任务后，Global 会收到一次通知并关闭对应引用，继续处理其他任务；原执行历史仍保留在 Master 的任务历史接口中。

会话默认保留全部待处理消息和最近 20 条终态消息（每轮最近 assistant 回复最多存 2000 字符并标记截断，供重启恢复上下文使用，不受日志开关影响）；更早的终态记录只在 `inbox_history/` 保存 ID、请求关联和投递去重信息，不存消息正文。队列上限为 1000 条，满额后需等处理完成再发送。Master 通过 SQLite 事务提交变更记录，重启时按需读取，详细存储边界见[开发架构](../03_develop/12_multi_agent_architecture.md)。

### 状态与证据索引

| 位置（相对项目目录） | 用途与边界 |
| --- | --- |
| `.ucagent/master_db/management.sqlite3` | 共享任务、工作区、执行/Sub 历史、请求预算与变更游标；进程存活性另行探测 |
| `output/default/session.json` / `session.sqlite3` | 身份清单，以及按需读取的任务引用、请求关联与通知位置；不负责任务调度 |
| 同会话的 `inbox.json` | 有界对话恢复窗口与待处理输入；不作为任务成功凭据 |
| `.ucagent/master_db/task_history/<task_id>/<client_id>/preparation.log` | 新任务准备日志 |
| `.ucagent/master_db/task_history/<task_id>/<client_id>/` | 每次执行的验收产物与日志文件；历史状态在 management.sqlite3 中索引保存 |
| 该次历史的 `accepted/` | 已验收回执与产物快照 |
| `<multi.global.policy.root>/<task_id>/workspace/.ucagent/ucagent_info.json` | 任务统一进度：阶段与批次状态、Super 预算、待处理事项和指导（默认文件名） |
| `<multi.global.policy.root>/<task_id>/workspace/` | 原地续跑的业务工作区 |

全局业务身份本身不含 `attempt`：Super 内部用 `sub_attempt` 标识一次 Sub 执行，累计预算另行统计；实际 Sub ID 由框架按 `stage-NNN-<阶段名>-sub-NNN` 分配（规则与计划内引用见 [Multi-Agent 委派规范](11_multi_agent.md)）。事件使用 `id/time/generation/cursor/gap`，断开重连视图不会改变业务身份。

Master 异常退出后，未完成的准备工作会明确标记失败并保留部分资产，无法确认退出码的执行也会保持失败状态；未知容器状态将继续占用工作区，预算、待审核和待回复事项也不会因重启自动通过。排查问题时请按同一 `task_id/client_id` 关联线索（见[运行排障](14_troubleshooting.md)），同时注意不要把包含连接凭据的 `connection.json` 复制到公开报告中。

### 消息与日志的本地保存

文本日志由 `--log`、`--log-file PATH`、`--msg-file PATH` 控制：启用任一参数即同时落盘系统和消息两类日志；未启用时仅保留实时内存输出（任务状态、证据、检查点和有界对话恢复状态照常保存）。

Global 默认使用项目目录下的 `log/global/ucagent-log.log` 和 `log/global/ucagent-msg.log`（显式传入的相对路径也按项目根解析）。自定义参数只作用于对应的顶层文件，未指定的那一类仍用默认文件名；子级日志在启动时解析绝对路径，从顶层文件目录与文件名派生。其中的 `agents/` 为专用输出目录，准备 DUT 输入时会自动跳过该目录、两个顶层日志及其轮转备份：

```text
log/global/
  ucagent-log.log
  ucagent-msg.log
  agents/<run_id>/super/<task_id>/<client_id>/
    ucagent-log.log
    ucagent-msg.log
    sub/sub-<encoded_sub_id>/attempt-<N>/
      ucagent-log.log
      ucagent-msg.log
```

日志收集、轮转和查询规则如下：

- **分角色落盘与轮转**：每次 Super 执行和每次 Sub 尝试各自保存独立文件（父级不复制子级正文；私有 MCP 通信归对应 Sub，共享服务归启动入口，HTTP 事件只写系统日志）。multi 两类日志均按 10 MiB 轮转并保留 5 个备份；已完成的目录会一直保留，没有全项目总配额或自动过期清理。
- **实时缓冲与查看接口**：实时内存缓冲每类最多保留 10000 条、约 1 MiB 文本（超大事件会截断），当前进程支持通过 CMD `GET /api/events` 分页查询；进程结束后仅可读取已启用的文本日志（Master 接口 `GET /api/task/{task_id}/logs?client_id=...&channel=messages` 查看消息尾部、`channel=system` 查看系统日志，支持 `sub_id`、`sub_attempt`、`backup=0..5` 和 `download=true`；Task 日志默认展示 Super 两类文本日志和独立准备日志，离线 TUI 展示近期消息文本并提示系统日志路径）。注意框架日志只包含框架捕获和客户端公开的输出，不含外部 CLI 的私有内部历史。
- **受管子进程诊断**：受管 CLI 通过管道读取输出，只保留有限的启动诊断；临时 Web Console 捕获受大小限制并在退出时清理；准备/编译日志及外部 CLI 自身管理的历史保留各自独立策略，已有日志和旧事件文件不会自动删除。

## 待处理任务与界面恢复

- **Global 首页**：保持对话区、Agent 树和输入框布局，顶部统计运行与待处理任务，Agent 树标出具体暂停类别，底部提示应打开哪个 Super 处理（每次状态变化只发一条通知）。
- **Super 与 Sub 页**：Super 保留 Mission / Messages / Console 布局，并在 Messages 上方显示执行状态卡（暂停时展开原因、当前规划消耗和可用操作，区分 Agent 报告、条件检查和调用证据；额度弹窗按明确增量提交追加，审核延续原有入口与版本校验）。Sub 只展示自身分配阶段、工具统计、工具结果与自身 Console，并在尝试结束后提示“交由 Super 处理”及父 Super 入口（在 Sub 输入框键入的文字会作为指导传给 Super）。
- **快照与历史排序**：Sub 列表与历史按阶段、启动时间和序号排序（旧执行标为 `previous run`）。正常结束任务会等待 Sub 收尾并保存最终展示快照，结束后详情变为只读并停止计时；运行期间也会定期保存快照，若异常退出则显示最后一次保存的内容并标注最终快照不可用（已完成 Sub 保留原结果，未完成 Sub 按任务终态标为 `cancelled` 或 `interrupted`；展示快照不替代验收证据）。

普通续跑使用 `ContinueSuper` 或 `/continue TASK_ID`（将用户回复放入 `message`；预算追加与正式审核仍走 Super 的操作入口，无法继续时会返回具体原因及下一步；若 Global 在续跑途中退出，重开后再次明确续跑即可，命令详见[多 Agent 的暂停与恢复](11_multi_agent.md#分类处理暂停与恢复)）。如需对已验收的某阶段强制重验，仍由操作者调用 Master `/api/relaunch` 并传入 `expected_client_id`、`force_stage_index` 和新 `instruction`。


## 长时间运行与历史查询

Global 任务树每页最多展示 50 个摘要，可用 `/next` 和 `/first` 翻页（常规刷新读取变更游标）。打开 Super 后再按需加载 Sub 详情与历史，用 `/subs-next`、`/subs-first` 翻页；切走的隐藏详情页会暂停轮询，只保留最近两个隐藏页的草稿和滚动位置（更早的页面会释放并在重开时重载），输入历史最多保留 100 条。

接口查询方面，`ListAgents(after="", limit=50)` 返回 `cursor` 和 `has_more`；`AgentHistory(task_id=..., kind="executions"|"subs")` 分别分页查询执行历史和 Sub 历史，传入 `client_id` 和 `sub_id` 可定位到单个 Sub 的完整归档结果（主摘要不再携带全量历史正文和日志）。

管理数据的版本要求、离线导入和资源边界见 [Multi-Agent 开发架构](../03_develop/12_multi_agent_architecture.md#历史存储与资源边界)。归档本身不会降低验收标准，也不会重置请求预算或通知去重记录。


### Agent 主状态与进程生命周期

Global 任务树、Super 页和 Sub 页共用同一套主状态 `status` 规则：排队中统一显示 `queued`（Master 进程字段仍保留 `waiting`）；Super 进程存活时，主状态反映真实执行情况（`idle`、`running`、`pausing`、`paused`、`waiting_human`、`completed` 或 `failed`），而启动、关闭和进程终态优先于历史执行快照。进程生命周期和证据验收则分别由 `process_status` 和 `evidence_status` 独立表达。

状态流转与各端口径如下：

- **人工暂停与等待**：操作员主动暂停为 `paused`，需要补充输入、审核、处理环境问题或追加预算时为 `waiting_human`（Global 待人工处理计数同口径）。由 Super 调度器统一维护执行事实，Runtime 把 `waiting_plan` 映射为 `idle`、把 `needs_attention` 映射为 `waiting_human`，各界面直接展示同一结果。Super 提交计划后结束规划调用属于正常调度，只读对话也不改变工作流状态；Global 对新暂停通知先向存活实例核实，避免旧心跳误触发提示。自动通知会标记为运行时事件，模型历史仅包含当前回合前的消息，不提前混入排队中的后续指令。
- **Sub 与 Super 终态**：Sub 提交后主状态变为 `validating`，通过后变为 `verified`（界面显示 **Verified**，详情 `state` 保留 `submitted`、`verified` 等调度事实；`needs_attention` 单独保留用于请求 Super 协调，不一定需要人工）。注意 Sub 的 **Verified** 仅表示该子任务通过；Super 的 `completed` 展示为 **Execution complete**（执行完成），只有 Master 同时给出 `task_outcome=succeeded` 和 `evidence_status=accepted` 才代表整个任务验收通过。控制操作的 `succeeded` 仅代表动作已受理（重放旧暂停不会再次暂停已恢复任务，新暂停会取消待执行的续跑；Super 页 Ctrl-C 与 Global `/pause` 共用同一暂停机制）。
- **警告与失败隔离**：展示快照采集或 Sub 追踪导出失败不会把已验收的 `succeeded` / `verified` 改成 `failed`，只会在树和详情中显示警告计数与原因（采集失败时保留最近有效快照并标注不完整，心跳和验收继续）。只有保存进度、产物校验、执行收尾、结果上报或最终心跳本身失败时，才会阻止成功验收并记录具体出错环节（阶段全部完成也不能代替 Sub 的正式结果提交）。
