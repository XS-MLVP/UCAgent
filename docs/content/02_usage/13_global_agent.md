
# Global Agent：常驻对话与工作流会话

项目目录和 single/multi/Web 的统一规则见[项目工作区](15_workspaces.md)。

Global 是自然语言入口：根据你的指令选择工作流，按需启动 Super，接收经过校验的结果并汇总。每个 Super 执行一个工作流，负责阶段推进、Checker 和 Sub 任务分配。任务结束后 Global 继续等待下一条输入。

## 启动与输入

按[安装指南](../01_start/00_installation.md)安装 PyPI 发布版及仿真工具，并在 OpenCode 中配置可用模型。将 RTL、依赖和规格放在项目目录中。试跑时可以按[普通模式的 DUT 示例](../01_start/02_normal_mode.md#21-准备-dut)创建 `Adder/Adder.v` 和 `Adder/README.md`。

在包含 `Adder/` 的项目目录里启动 Global：

```bash
ucagent --agent-mode multi --backend opencode --tui --log
```

该命令会在 `./workspace` 创建项目。`Adder/` 留在启动目录即可，Global 自动将所选来源准备到任务工作区。另起项目只需更换 workspace。在仓库根目录执行 `make multi MULTI_BACKEND=opencode` 后，输入“对 examples/Adder 进行 ToffeeUT 验证”即可使用仓库示例。

在 Global 对话框输入一句话：

> 对 Adder 进行 ToffeeUT 验证。

Global 会准备任务工作区并启动 Super。可以在侧栏选择任务查看进度；本例的报告和运行证据位于任务工作区的 `ut_project/`，参见[结果分析](../01_start/06_summary.md)。工作流选择和已有工程的操作见[单元测试工作流指南](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md)。命令行直接提交任务或使用源码仓库的 Make 入口，见[多 Agent 启动](11_multi_agent.md)。

新建单元测试任务时，若未指定工作流，Global 默认优先选择可用的 `toffee-ut:ut`；不可用时先询问再选其他工作流。继续已有任务时沿用原工作流；未要求另开独立任务时，优先复用唯一兼容任务，有多个候选时会询问。源码目录须位于项目目录或已配置的来源根目录内。

`--agent-mode multi` 与 `--as-master` 是不同的宿主入口，不能放在同一条启动命令中。Multi 自动连接同一项目正在运行的本地 Master，没有时才启动管理服务。Web 与 Multi 共享任务、工作区、队列和控制接口。独立启动管理服务见 [Web Master 使用指南](07_web_master.md)；跨工作流编排见[工作流接力](12_workflow_handoff.md)。

## 配置工作流目录

将下面的 YAML 合并到项目配置，可将目录限制到默认单元测试工作流，并为示例设置较小的并发与启动额度。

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
          delegation: {max_subagents: 2}
          launch: {no_embed_tools: null}
        max_attempts: 2
        preparation_timeout: 900
        resources: [simulator]
```

- 启动时发现安装的插件、仓库内插件及 `plugin.search_paths` 中的插件；`multi.global.policy.application_selectors` 可显式指定来源并消除同名冲突。目录发现会导入插件声明，不激活业务工具或阶段；只配置可信插件路径。单个插件加载失败不会阻止其他插件使用。
- `allowed_workflows` 留空表示全部发现的工作流；非空则显式限制为指定的 `application-ID:workflow-name`。目录列出用途、输入、输出、准备参数及不可用原因。UCAgent wheel 内置单元测试工作流，Formal 等插件须已安装或位于配置的搜索路径。新增插件后重启 Global 重新发现。
- Profile 用 `super.agent` 覆盖执行设置、`super.delegation` 覆盖调度设置、`super.launch` 覆盖启动行为；省略的字段继承。详见[参数归属、继承和覆盖](11_multi_agent.md#参数归属继承和覆盖)。
- `launch_profiles` 是操作者定义的启动参数。Global 选择名称，不提供任意 shell、argv 或配置覆盖。目录查询不会返回 profile 的秘密配置值。
- 子级配置文件优先级为 `target_configs[workflow]`、profile 的 `config`、Global 启动配置。CLI 的任务配置覆盖、输出目录和显式 Skill 开关传给子级；启动模式与进程身份由框架固定。
- `super.launch.no_embed_tools: null` 根据 backend 能力选择工具路径；`true` 强制使用外部工具。需要 MCP 时监听本机动态分配端口。
- `max_parallel_supers` 限制同时准备或执行的 Super；profile 的 `super.delegation.max_subagents` 限制该 Super 的 Sub 数量。
- profile 的 `resources` 消耗同名容量。例如 simulator 容量为 1 时，相关 Super 串行执行。
- `max_runs_per_request` 限制一个用户请求及其结果触发的后续启动，重试也消耗预算。`max_attempts` 限制失败序列中初次执行与重试的总次数；主动取消不作为失败计数，重连不消耗启动预算，原地续跑不会清零失败消耗。
- 项目目录默认为启动目录下的 `workspace/`，可用位置参数或 `MULTI_WORKSPACE` 指定；它保存项目状态，与 DUT 源码位置分开。默认搜索项目根和首次启动目录；非空 `workspace_roots` 可替换额外来源根列表，配置中的相对根按项目目录解析。
- Global 默认恢复同一项目的 `default` 持久会话：`<project>/output/default/global/`。任务与结果属于 Master，不受某次 Global 对话隔离。新任务默认使用 `task-000001` 等持久递增编号，新工作区位于当前 Global 输出根的 `<multi.global.policy.root>/task-000001/workspace/`；未配置 root 时沿用 `output`。

### 默认会话、续跑与自动退出

关闭后重开会恢复任务关联、请求处理状态、最近用户消息和助手消息。中断的模型调用标为 `interrupted`，不会自动重放其工具调用；底层模型客户端的完整私有内存不保证恢复。同一管理根只允许一个 Master 写入数据库，同一项目只允许一个 Global 控制器。

以下是默认布局，无需覆盖输出根。`multi.global.policy.root` 可将会话与新任务改存到项目内其他子目录：

```text
<project>/output/
  default/                  # 持久 Global 会话
    session.json / session.sqlite3 / inbox.json
    global/                 # Global 控制器工作区
  task-000001/workspace/     # 新 Super 的业务工作区
  task-000002/workspace/
```

输出根必须位于项目管理根内。任务仍由项目的同一个 Master 管理。Web Projects 在所选项目根执行；另一个 Launch 上传/编译入口分配受管任务工作区。编号由同一个 Master 递增分配，不因换输出目录而重置。已有任务按数据库记录的原路径续跑，不自动搬迁。输出树不参与 DUT 自动发现、原始源码指纹或新工作区复制；显式选择已有业务工作区续跑仍走原校验。`--output` 继续表示子工作流的产物目录，与 `multi.global.policy.root` 不同。

本地 Super 的自动服务端口由操作系统在监听时分配，Super 向 Master 报告实际端口。重启进程时会重新分配自动端口。显式指定的端口仍按指定值绑定，端口冲突会报告错误。

针对已有任务，“继续”“重启”“恢复”“再试一次”统一使用 `ContinueSuper(task_id, message="")`。UCAgent 保留原任务和已保存进度，恢复暂停的执行，需要时自动拉起进程；已经运行的任务保持运行。用户回复或新增要求放在 `message`，无需选择进程或问题编号。

`StartSuper` 找到兼容的未完成任务时，也走同一续跑路径；已验收成功则复用结果。多个兼容候选需要明确 `task_id` 或 `workspace_id`；没有兼容任务或用户明确要求 `independent=true` 时才新建任务。

续跑操作返回 `pending`、`succeeded`、`blocked` 或 `cancelled`，与任务是否完成分开表达。“正在启动”不代表“已经恢复执行”；Global 会跟进启动和恢复，自动通知后续状态。用户说“停止”“暂停”“先停一下”时使用 `PauseSuper`，中断当前执行并保留 Super 进程；正在运行的 Sub 会中断而非冻结，之后通过 `ContinueSuper` 从已有进度继续。暂停要求 Super 已启动且尚未关闭；排队和准备中的任务需等待启动，或结束本次执行。只有明确要求“结束”“取消任务”“终止进程”时才使用 `CancelSuper`，关闭 Super 及其 Subs，保留文件和历史。混合指令按任务分别执行，例如“停止 A，结束 B”对应 `PauseSuper(A)`、`CancelSuper(B)`。暂停不可用时报告当前状态，不自动改为结束或先重启再暂停。`MessageSuper` 只补充指导，不触发续跑。

一条用户请求可以关联多个 Super。请求归属和启动预算由 `request_id` 管理，继续/暂停/取消按消息、任务和操作分别去重。同一操作重放只返回已有结果；取消后，新的明确用户指令可以继续原任务，即使仍属于同一请求。新操作不会清零请求预算或任务失败计数。结束执行尚未完成时，新的继续操作等待旧进程退出；再次取消会撤销这次等待。已完成的继续操作保留原结果，不因后来结束执行而改写。

自动状态通知可以推进用户已要求的后续新任务，但不能继续、暂停或取消现有任务，也不能通过 `StartSuper` 绕过这一限制。出现新的中断时需要新的用户指令。Global 重启后，未完成的控制操作标为 `blocked`，不会自动重新执行。直接 `/continue TASK_ID`、`/pause TASK_ID`、`/cancel TASK_ID` 每次输入均表示一次新操作。

控制记录保存在会话的 `session.sqlite3` 中。若启动提示需要导入控制记录，先停止 Global，再执行 `python -m ucagent.runtime.task_store import-controls <session_directory>`，其中目录为 `<project>/output/default/` 或所配置输出根下的 `default/`。命令先保存 `session.before-controls.sqlite3`，再原子转换记录；任务、工作区和预算不变，不会启动任务。转换后重新启动 Global，检查任务状态，再明确继续。若报控制记录缺失，应从已验证的备份恢复会话，不要删除记录来绕过去重。

旧 Web 或独立运行工作区可用准确的 `source_workspace` 或 `workspace_id` 继续。Master 复用现有 relaunch 的登记和校验，核对 DUT、工作流与保存配置。无法确认兼容性的工作区明确拒绝，不能靠模块同名跳过校验。源内容、准备参数或业务配置变化时不能复用旧成功证据。普通隐藏输入（如 `.include/defs.vh`）也参与指纹；若入队之后输入发生变化，准备会明确失败，应针对更新后的源文件重新提交。旧指纹算法的任务不自动视为新算法下的兼容结果。

仅打开 Global 不会恢复暂停任务。明确续跑时使用本次用户指令；通用启动文本不会充当待回复问题的答案，审核和预算决定仍走人工控制。

`--exit-on-completion` 等待已接收请求和结果通知处理结束、Global 跟踪的任务均进入终态且没有活动模型操作后退出；请求处理或任务失败时返回非零退出码。挂起且仍存活的任务需要先处理。省略此选项时，任务完成后继续等待用户消息。

已入队的启动声明保存在 Master 的私有启动材料中；配置通过匿名文件描述符传给子进程，不进入 argv 或普通任务 JSON。`private_launch` 目录权限为 0700，材料文件为 0600，任务与历史记录仅保存引用；备份及恢复需包含这些材料，缺失时明确失败。历史任务仍引用的材料会保留，其余材料随持久化清理。`ContinueSuper` 创建新进程时使用当前 Global 的执行声明和显式覆盖，任务身份与业务恢复校验保持一致；这不会修改已运行的 Super。

## DUT 选择与工作区准备

`ListDUTs` 有界扫描项目和额外来源根目录（最多三层子目录、2000 个目录、返回 200 个候选），识别原始 RTL 与 `<DUT>_RTL` 工作区；不会扫描隐藏运行目录。更深层或非 RTL 任务可显式提供 `dut_name` 和 `source_workspace`。路径必须在允许范围内；禁止使用 Global 运行状态目录作为输入。

原始 `.v` / `.sv` 候选使用文件所在目录作为来源。若项目有 `Alu/rtl/Alu.sv`、`Alu/include/` 和 `Alu/README.md`，只选 `Alu/rtl` 会漏掉头文件和需求。可指定“用 ToffeeUT 验证 `Alu`，来源目录用 `Alu/`，包含 `rtl/`、`include/` 和 `README.md`”（`dut_name=Alu`、`source_workspace=Alu`）。

若 RTL 直接引用 `defs.svh`，构建输入包括 `source_file="Alu/rtl/Alu.sv"` 和 `include_dirs=["Alu/include"]`。按需补 `top` 和 `filelist`。未登记配方时把这些参数传给 `BuildToffeeDUT`；已登记时将全部参数写入[构建配方](15_simulators.md#选择和构建-dut)，只调用 `BuildToffeeDUT()`。

`StartSuper` 按任务解析 DUT、工作流和准备参数。新任务的正常进程路径是 `waiting → preparing → waiting → starting → running → stopped`，准备好后回到队列等待执行。停止期间可能显示 `stopping`，执行器状态无法确认时为 `unknown`；失败可能进入 `failed`。`task_outcome` 和 `evidence_status` 单独记录业务结果与证据验收。准备阶段占用并发和 profile 资源，界面显示其进度。取消会终止准备命令；准备失败不会启动 Super。`ContinueSuper` 重试准备时会先将部分文件移到旧 `client_id` 的 `preparation/` 历史，再准备同一个任务工作区。profile 的 `preparation_timeout` 默认 900 秒（允许 1–86400 秒）。

- `toffee-ut:ut` 将原始 DUT 来源整理到 `<DUT>/`，保留 README、RTL 和 include 相对路径；已采用该工作流的工程保持原布局。先盘点并初始化工程，再由 `BuildToffeeDUT` 使用 Picker 和所选仿真器编译，原生包位于 `{OUT}/dut/<DUT>/`。见[单元测试仿真器指南](15_simulators.md)。
- `formal:formal` 从原始 RTL 或工作区的 `<DUT>_RTL` 整理 `<DUT>/`，不继承单元测试用例和模拟器接口。执行所需 EDA 工具仍须由操作者配置。
- 未声明准备钩子的工作流安全复制指定源目录；例如增量单元测试应选择已有测试工作区。复制排除 `.ucagent`、`.git`、虚拟环境等，拒绝越界文件链接和目录链接。

Master 为每次执行独立保存 `.ucagent/master_db/task_history/<task_id>/<client_id>/preparation.log`，不受 `--log`、`--log-file`、`--msg-file` 控制。准备阶段输出及失败详情可在 Web 任务日志或 Super TUI Console 查看；API 使用 `/api/task/<task_id>/logs?channel=preparation&client_id=<client_id>`，加 `download=true` 下载完整文件。重试使用新的 client 目录，保留原日志。Global 的失败通知包含准备阶段、命令退出码和日志位置。

对于从旧 UnitTest 工程迁入的任务，按[迁移说明](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UnitTest/README.md)准备输入，并确认 `allowed_workflows` 允许 `toffee-ut:ut`。

## 两种界面与导航

Global TUI 主体是对话，侧栏显示 Super/Sub、工作流和执行状态。主对话只显示用户输入、模型消息及后端已公开输出的 thinking/reasoning；工具和框架日志、准备输出、`global_message: succeeded` 等操作结果与投递通知不进入 Messages。Global 请求失败显示在独立提示栏，实时事件仍可在 Console/API 查看；显式输入 `/help` 等界面命令时仍显示其响应。选择 Agent 打开详细消息，避免所有子级工具输出混在主对话里。

Global 对话区与右侧 Agent 树之间的分隔条可用鼠标拖动，也可用 Ctrl-Left/Right 或 Ctrl-H/L 左右移动。终端缩小时会限制两栏宽度，避免挤掉其中一栏；切换到 Super/Sub 再返回时保留 Global 的分区大小。尺寸仅保留在当前 TUI 实例内，退出重开使用默认宽度。

Super 和 Sub 都使用原有执行 TUI：左侧 Mission、右侧 Messages、下方 Console 和底部状态栏，保留分隔条拖动、命令历史与名称补全。Super 展示阶段、文件变更、工具调用和 Sub 列表；Sub 展示所属工作流、任务指令、状态、结果及自身消息。页面切换不会取消任务，各页面独立保留消息、输入草稿、历史和分区大小。

Agent 树和 Sub 页面标题使用 `阶段序号-阶段名-Sub 序号`，例如 `2-check_interfaces-1` 和 `2-check_interfaces-2`；阶段名取派发时的工作流阶段 `name`。标题与工具使用的 `worker_id` 形式不同。Sub 结束后的 `Result` 在消息回放完成后追加到 Messages 末尾一次，左侧继续保留错误和产物信息。

Super 原地续跑后，Agent 树保留之前执行的 Sub；历史页面只读，启用日志时可读取原执行的消息文本日志。Master 重启后也可恢复这些记录；尚未完成的旧 Sub 标为 `interrupted`。

首次进入 Super/Sub 时，先展示 Agent 树已有的任务状态；直接附着时先读取 Master 保存的状态。实时状态在后台约每秒更新，消息与日志按 0.25 秒间隔独立拉取，阶段时钟仍每秒刷新。慢速状态查询不会阻塞首屏、消息接收和输入。离开页面后暂停该页轮询，返回时保留已有内容并继续更新。

首次加载只取当前 Agent、当前执行次数最近的 200 条 `activity` 和 200 条 `system` 事件。事件是输出片段，不等于完整消息；界面字符/行数上限继续生效，缓冲淘汰会明确提示。后续增量有积压时连续读取。离线页面读取已启用的消息文本日志，并显示系统日志位置；不会从头重放完整执行。

Super/Sub 的 **Messages** 只展示本级模型交互：任务和指导、模型回复、工具调用与返回。沿用原有消息渲染、工具结果格式和流式追加方式，保留标题、颜色、缩进、换行及已有的可读摘要，不新增消息卡片、折叠或工具调用合并。MCP 工具返回也沿用工具自身的显示规则：保留可读摘要，按该工具的规则隐藏内部协调字段，不把完整字典直接作为显示文本。工具实际返回给模型的数据不变；读取文件得到的 JSON 字符串仍按原文展示。外部 CLI 只展示框架传入及客户端公开的交互，不代表其完整私有模型历史。Super 不再混入 Sub 的对话；Sub 按 worker 和执行次数隔离。

下方 **Console** 直接显示系统运行输出，没有 HTTP 页签、System 小标题或分类切换栏。保留工具 INFO、已输出的 DEBUG、普通打印、多行诊断、命令输出及警告/错误，沿用原有格式；模型终端回显不重复加入。HTTP 事件不进入 Super/Sub 的 Console 或 Messages，但启用日志时仍写入所属 Agent 的系统日志文件。

Console 保留滚动位置和自动跟随状态。`clear` 或输出区获焦时的 Shift-Right 只清当前展示，不删除日志文件；输入行获焦时 Shift-Right 用于选择文本。显式命令及其响应直接显示在 Console；指导文本实际交付模型后进入 Messages。Global 首页仍展示自身对话与 Agent 树，Web 保留自己的实时视图。

| 操作 | 用途 |
| --- | --- |
| 自然语言 | 发起任务、提问、描述后续工作 |
| `/agents` | 查询 Agent 状态 |
| `/open TASK_ID` | 打开指定 Super |
| `/pause TASK_ID` | 暂停当前执行，保留 Super 进程 |
| `/cancel TASK_ID` | 结束本次执行，关闭 Super 及其 Subs |
| `/continue TASK_ID` | 保留已保存进度，继续原任务 |
| `/help` | 查看 Global 界面命令 |
| `/quit` | 退出 Global 宿主；按下文的 Master 所有权规则处理运行中的任务 |
| Ctrl-Q | 从 Global TUI 返回 Console，任务继续 |
| Escape、`/back` 或点击 `ESC Back` | 从 Agent 页面返回上一级；优先关闭帮助、补全或 Console 翻页模式 |
| Ctrl-Left/Right 或 Ctrl-H/L | 调整 Global 左右分区；在 Super/Sub 页面调整左右分区 |
| Ctrl-Up/Down 或 Ctrl-K/J | 在 Super/Sub 页面调整上下分区 |
| F1 / Ctrl-T | 在 Super/Sub 页面查看快捷键 / 选择主题 |

Super 页面可直接输入 `status`、`task_status` 等已注册 Console 命令，也支持 `/status` 形式；其他普通文本作为补充指令，在安全的规划边界交付。Sub 页的补充指令交给父 Super，不直接改写正在运行的 Sub 任务。Sub 不能单独暂停或取消：父 Super 页按 Ctrl-C 会暂停整个 Super（包括其 Sub），由 Global 用 `ContinueSuper` 或在父页输入 `loop` 恢复。要结束整个执行，回到 Global 输入 `/cancel TASK_ID` 或请 Global 调用 `CancelSuper`。

## 从另一终端查看

会话目录由 ListAgents 提供，默认是项目 `output/default/`，自定义时为 `<multi.global.policy.root>/default/`。

```bash
ucagent attach /absolute/path/to/session_dir --agent task-000001
```

attach 连接已有运行实例，不创建 Agent 或重跑工作流。关闭查看窗口不停止任务。任务结束后，只要 Master 可用，仍可查看保存的只读状态和消息；Master 离线时需先重开项目管理服务。

当前支持同根本地 Master 发现与经过验证的本地进程执行。连接已有外部 Master 时，关闭 Global 只脱离视图；Global 自己创建的 Master 则在退出前结束所引用任务的执行并保存进度。重开后继续复用同一管理空间。远程自动发现和受管工作流的容器执行尚未开放。Global 的工作区和进程隔离本身不等同于操作系统沙箱；UCAgent 验证子进程的可选 Docker 沙箱见[工作流配置](../03_develop/03_workflow.md#ucagent-验证子进程沙箱)。

## Global 可用工具

| 工具 | 用途 |
| --- | --- |
| ListDUTs | 查询 DUT 名称、原始或已准备来源路径 |
| ListWorkflows / ListLaunchProfiles | 查询工作流目录与启动配置 |
| StartSuper | 优先复用兼容任务；新任务异步准备，返回 `task_id` |
| ListAgents / AgentStatus | 分页查询任务摘要，或查询一个任务的当前详情与产物 |
| AgentHistory | 分页查询执行/Sub 历史，按 client_id、worker_id 读取详情 |
| MessageSuper | 向活动 Super 投递补充指令 |
| ContinueSuper | 继续原任务，需要时自动恢复进程 |
| PauseSuper | 停止/暂停当前工作，保留 Super 进程 |
| CancelSuper | 结束本次执行，关闭 Super 及其 Subs，保留文件和历史 |
| ReadAgentArtifact | 有界读取已验收产物，复核文件摘要 |

用 `AgentStatus` 的 `dut_name` 和 `source_workspace` 继续处理“同一个 DUT”。不同工作流可从相同源文件独立准备，不会自动将上个任务的整个目录当作输入。完成结果自动进入 Global 后续对话，无需模型轮询状态。显式传递已验收产物见[工作流接力](12_workflow_handoff.md#产物交接)。

## 验收与历史

Master 在 Super 退出后核验零退出码、最终退出心跳、运行回执和任务/工作区/执行身份，并复核完成阶段及产物摘要。阶段结果遵循工作流的完成及允许跳过语义，业务正确性由对应 Checker 判断。工作流声明了输出时，必须验收这些文件；未声明时从工作流产物目录收集符合路径约束的普通文件。

`ReadAgentArtifact` 默认读取前 64 KiB 并按 UTF-8 返回文本，`max_bytes` 上限为 1 MiB。验收时将产物复制到历史快照；业务目录继续修改不影响已验收版本。读取和下游输入复制均重新校验快照摘要。

任务在 Web 中删除后，Global 会通知一次并关闭该引用，继续处理其他任务。原执行历史保留，可以通过 Master 的任务历史接口查询。

会话保留全部待处理消息和最近 20 条终态消息；每轮最近 assistant 回复最多保存 2000 字符并标记截断，供重启恢复上下文使用，不依赖日志开关。更早终态只在 `inbox_history/` 保留 ID、请求关联和投递去重信息，不保存输入或回复正文。最多排队 1000 条，达到上限时需等待处理后再发送。Master 以 SQLite 事务提交发生变化的管理记录，重开不会全量载入历史。详细存储边界见 [开发架构](../03_develop/12_multi_agent_architecture.md)。

### 状态与证据索引

| 位置（相对项目目录） | 用途与边界 |
| --- | --- |
| `.ucagent/master_db/management.sqlite3` | 共享任务、工作区、执行/Sub 历史、请求预算与变更游标；进程事实另行探测 |
| `output/default/session.json` / `session.sqlite3` | 身份清单，以及按需读取的任务引用、请求关联与通知位置；不拥有任务调度 |
| 同会话的 `inbox.json` | 有界对话恢复窗口与待处理输入；不是成功凭据 |
| `.ucagent/master_db/task_history/<task_id>/<client_id>/preparation.log` | 新任务准备日志 |
| `.ucagent/master_db/task_history/<task_id>/<client_id>/` | 每次执行的验收产物与日志文件；历史状态在 management.sqlite3 中索引保存 |
| 该次历史的 `accepted/` | 已验收回执与产物快照 |
| 业务工作区下的 `.ucagent/ucagent_info.json` | 任务统一进度：阶段与批次状态、Super 预算、待处理事项和指导（默认文件名） |
| 新任务默认位于 `<multi.global.policy.root>/<task_id>/workspace/` | 原地续跑使用 Master 记录的工作区路径 |

`task_id` 标识业务任务，`workspace_id` 标识工作区，`client_id` 标识某次 Super 执行。`attempt` 是同一 Sub 的尝试计数，不用于识别 Super 执行；实际 `worker_id` 使用 `stage-NNN-<阶段名>-sub-NNN`，见 [Sub 委派契约](11_multi_agent.md#规划连续执行与验收)。

Master 异常退出时，无法恢复的准备作业明确标记为失败并保留部分资产；无法确认退出码的执行不能验收成功。未知容器状态继续占用工作区。预算、待审核和待回复事项不会因换进程而自动批准。排障时关联同一个 `task_id/client_id`，见 [运行排障](14_troubleshooting.md)。受限的 `connection.json` 包含连接凭据，不应复制到问题报告。

### 消息与日志的本地保存

输出落盘由 `--log`、`--log-file PATH`、`--msg-file PATH` 控制。任一个参数启用时同时保存系统和消息两类文本日志；没有这些参数时仅保留实时内存输出。任务状态、证据、检查点和有界对话恢复状态照常保存。

Global 默认使用项目目录下的 `log/global/ucagent-log.log`、`log/global/ucagent-msg.log`；显式相对日志路径也按项目根解析。自定义参数精确指定顶层对应文件；另一类未指定时使用默认文件。子级文件从各自顶层文件目录及文件名派生，启动时解析绝对路径。日志目录中的 `agents/` 是专用输出目录；准备 DUT 输入时排除该目录、两个顶层日志文件及其轮转备份：

```text
log/global/
  ucagent-log.log
  ucagent-msg.log
  agents/<run_id>/super/<task_id>/<client_id>/
    ucagent-log.log
    ucagent-msg.log
    sub/worker-<encoded_worker_id>/attempt-<N>/
      ucagent-log.log
      ucagent-msg.log
```

每个 Super 执行、每个 Sub 尝试分别保存；父级不复制子级正文。私有 MCP 通信归对应 Sub，共享服务归宿主。HTTP 写入系统文件，raw 不另存全量副本。multi 两类文件各按 10 MiB 轮转，保留当前文件及 5 个备份；不同已完成执行的目录仍保留，不提供整个项目的总容量上限或自动到期删除。

实时缓冲每类最多 10000 条、约 1 MiB 文本，超大显示事件会截断。CMD `GET /api/events` 仍提供当前进程的 actor 筛选与增量分页。进程结束后没有结构化事件回放；未启用日志的执行会明确提示没有输出历史。日志只覆盖框架捕获或后端公开的内容，不保证包含外部 CLI 自己保存的私有模型历史。

使用 Master `GET /api/task/{task_id}/logs?client_id=...&channel=messages` 查看消息文本尾部，`channel=system` 查看系统日志；可指定 `worker_id`、`worker_attempt` 选择 Sub，`backup=0..5` 选择当前或备份文件，`download=true` 下载该文件。Task 日志默认展示对应 Super 的两类文本日志及独立的准备日志。离线 TUI 展示近期消息文本并给出系统日志位置，不把文本伪装成原结构化事件。

受管子进程仅保留有限启动诊断；CLI 通过管道读取输出，不生成额外 stdout/stderr 全量文件。临时 Web Console 捕获有大小限制并在退出时清理。准备/编译日志及外部 CLI 自己管理的历史不受这三个参数统一控制。已有日志和旧事件文件不会自动删除。

## 待处理任务与界面恢复

Global 保持对话区、Agent 树和输入框布局；顶部统计运行与待处理任务，Agent 树显示具体暂停类别，底部提示进入哪个 Super 处理。状态变化只通知一次。

Super 保留 Mission / Messages / Console 布局，在 Messages 上方显示执行状态卡。暂停时展开原因、当前规划消耗和适用操作；详情区区分 Agent 报告、运行时条件检查及实际调用证据。额度弹窗展示明确的增量，只有提交后才追加。人工审核继续使用原有审核和版本校验。

Sub 只显示分配给它的阶段、自己的工具统计、工具结果正文和自身 Console。任务尝试结束后显示“交由 Super 处理”，可直接打开父 Super；Sub 输入框中的文字是给 Super 的指导。

Sub 列表及历史分页按阶段、执行启动时间、Sub 序号排序；旧执行标注 `previous run`。正常结束任务会等待 Sub 收尾并保存最终展示快照，Global、Super、Sub 保留原有内容并更新状态，结束后的详情只读且不再计时。运行期间也会定期保存完整展示快照；异常退出时显示最后一次保存的内容，并明确标注最终快照不可用。已完成的 Sub 保持原结果，未完成的 Sub 根据任务终态显示 `cancelled` 或 `interrupted`。展示快照不替代验收证据；消息历史仍遵循日志设置。

普通续跑使用 `ContinueSuper` 或 `/continue TASK_ID`。用户回复放在 `message`；预算追加和正式审核仍由 Super 的操作入口执行，无法继续时返回具体原因及下一步。若 Global 在续跑尚未完成时退出，再次明确要求继续即可接着处理。操作命令详见 [多 Agent 的暂停与恢复](11_multi_agent.md#分类处理暂停与恢复)。

已验收阶段的指定重新验证仍由操作者通过 Master `/api/relaunch` 执行，提供当前 `expected_client_id`、`force_stage_index` 和新的 `instruction`；普通续跑不选择阶段。


## 长时间运行与历史查询

Global 任务树每页最多 50 个摘要，使用树底部的分页控件或 `/next`、`/previous`、`/first` 切换页面；普通刷新读取变更游标。Super 页使用 Sub 树内的历史分页，也支持 `/workers-next`、`/workers-previous`、`/workers-first`。隐藏详情页暂停轮询；释放的页面仍可在当前 TUI 会话内恢复草稿和显示位置。输入历史最多保留 100 条。

`ListAgents(after="", limit=50)` 返回 `cursor`、`has_more`，单次最多 100 条。`AgentHistory(task_id=..., kind="executions")` 查询执行历史；`kind="workers"` 查询 Sub 历史，默认每页 20 条，最多 100 条。传入 `client_id` 查询某次执行；同时指定 `kind="workers"` 和 `worker_id` 可查询一个已归档的 Sub 详情。任务摘要只提供当前导航所需信息。

旧管理数据需要停机后显式导入；操作步骤和资源边界见 [Multi-Agent 开发架构](../03_develop/12_multi_agent_architecture.md#历史存储与资源边界)。这些改动不减少验收要求，也不因归档重置请求预算或通知去重记录。


### Agent 主状态与进程生命周期

Global 任务树、Super 页面和 Sub 页面共用主状态 `status` 的展示规则。排队统一展示为 `queued`，
Master 的进程字段仍保留 `waiting`。Super 进程存活时，
主状态反映实际执行情况：`idle`、`running`、`pausing`、`paused`、`waiting_human`、`handoff`、
`completed` 或 `failed`，不会仅因进程存活就显示 `running`。启动、关闭及进程终态优先于
历史执行快照。`process_status` 单独表达进程生命周期，`evidence_status` 单独表达证据验收。

用户主动暂停使用 `paused`；需要补充输入、审核、解决环境问题或增加预算时使用 `waiting_human`。
Global 待人工处理计数也使用 `waiting_human`。Super 调度器拥有工作流执行事实，Runtime 将
`waiting_plan` 投影为 `idle`、`needs_attention` 投影为 `waiting_human`，各界面不再自行推断。
Super 提交计划后结束本次规划调用属于正常调度，不表示工作流暂停；只读对话也不改变工作流状态。
Global 对新增的暂停通知先向存活实例确认，避免恢复后的旧心跳再次要求用户决定是否继续。
自动通知明确标记为运行时事件；模型历史只包含当前回合之前的消息，不提前混入排队中的后续用户指令。

Sub 提交结果后主状态为 `validating`，本次执行通过校验后为 `verified`，界面展示 **Verified**；详情中的 `state`
保留 `submitted`、`verified` 等调度事实。Sub 的 `needs_attention` 单独保留：它请求 Super 处理，
Super 可能自动修复，并不一定需要人工。Sub 的 `verified` 不代表父阶段或整个任务已经通过。Super 的 `completed` 展示为 **Execution complete**（执行完成）；
只有 Master 的 `task_outcome=succeeded` 且 `evidence_status=accepted` 才表示任务验收成功。
控制操作的 `succeeded` 仅表示动作已受理，暂停或关闭可能仍在收尾。重放旧暂停操作不会再次
暂停已恢复的执行；新的暂停操作会撤销待执行的续跑请求。Super 页面 Ctrl-C 与 Global `/pause`
使用同一暂停机制。

成功结果与展示／追踪警告分开记录。最终展示快照采集或 Sub 追踪导出失败，不会把已验收的
`succeeded`／`verified` 改成 `failed`；树和详情显示警告数量及原因。展示采集失败时保留最近
有效快照，并如实标记最终展示不完整，最终心跳与结果验收仍继续。
保存进度、产物校验、执行收尾、结果上报或最终心跳失败仍会阻止成功验收；阶段进度全部完成
也不能替代 Sub 的正式结果提交。失败诊断保留具体出错环节，不以 `mission_completed` 充当失败原因。
