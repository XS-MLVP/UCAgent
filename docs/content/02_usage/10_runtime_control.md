
# Console、TUI 与 HTTP 运行控制

Single 和 Super 的同一次执行可以同时从 Console、TUI 和 Web 操作。终端通过本机连接读取 Runtime Views，浏览器通过 HTTP 查询同一份状态。命令送到目标进程的控制器，界面关闭不会取消已经受理的后台工作。跨任务控制见 [Global Agent](13_global_agent.md)。

外部 Agent 通过 MCP 协议调用工具。MCP 共享当前实例的工具和阶段状态，但不支持 Console 命令。如果同时使用了自动循环和外部 MCP 客户端，接管前请先暂停自动循环并等当前操作结束，避免两边同时推进同一阶段。Master 用于管理多个实例和任务，详见 [Web Master](07_web_master.md)。

## 1. 为同一个实例打开不同入口

已有 Single 实例时，直接在它的 Console 中操作。要新建实例，从项目目录使用 [ToffeeUT 示例](../01_start/02_normal_mode.md)中的 `Adder/` 启动。

```bash
ucagent run Adder --app toffee-ut --ui console --loop --cmd-api --cmd-listen 127.0.0.1:8765
```

在该 Console 中依次输入以下命令，每条服务启动后可以用对应的状态命令确认：

```text
start_mcp_server 127.0.0.1 5000
mcp_server_status
cmd_api_status
tui
```

随后 MCP 客户端可连接 `http://127.0.0.1:5000/mcp`，浏览器可访问 `http://127.0.0.1:8765/`。在 TUI 中按 `q` 会回到同一个 Console，再次输入 `tui` 会复用本地交互会话。也可以在启动命令中一次性开启这些入口：

```bash
ucagent run Adder --app toffee-ut --ui tui --loop \
  --mcp full --mcp-host 127.0.0.1 --mcp-port 5000 \
  --cmd-api --cmd-listen 127.0.0.1:8765
```

以上启动方式选其一。受管任务已在运行时，用 `ucagent attach --path workspace/task-1@Adder@toffee-ut@ut` 重新接入，或从 [Master](07_web_master.md) 打开该执行。独立任务使用新的[工作区](15_workspaces.md)。

`mcp_server_status` 和 `cmd_api_status` 返回 `state: ready` 后，可在 `endpoint` 查看实际地址。`stop_mcp_server` 单独停止 MCP。受管工作流依靠命令服务和所属 Master 连接来接入终端并交付结果，因此运行期间拒绝 `cmd_api_stop` 和断开所属 Master 的 `connect_master_close`。要移除额外的观察端，请只指定该观察端的地址。

不同启动模式下的默认执行行为如下：

- **直接交互或服务模式**（Console/TUI/HTTP/MCP）下，Single 默认等待指令，Super 默认进入循环并在收尾后退出。用 `--no-loop` 关闭自动循环，检查 `--icmd` 和 `init_cmds` 中是否另有模型命令。就绪后可输入 `loop` 或 `continue`。Web 和 Global 按各自启动配置执行。
- **无界面、无服务的普通任务**：即使未配置启动循环，也会直接自动执行。
- **模型初始化**　首次执行模型动作时才初始化后端。手动 TUI、状态查询、MCP 工具发现和确定性工具可在模型空闲时使用。`--no-loop` 仍允许稍后手动调用模型。需要禁止当前 Single、Super 或 Global 推理时，配合 TUI、Console 或 MCP 服务使用 `--no-loop --override runtime_options.agent_model_enabled=False`。该布尔字段默认 `true`，关闭时与自动模型动作冲突。Global 命令行上的这项设置仅控制 Global 自身。提交的任务按各自的工作流配置和启动配置决定是否启用模型。Sub、嵌入、辅助模型及强制审核仍按各自配置运行。

## 2. 命令、参数和长操作

Console、TUI 和 HTTP 的普通任务命令共用同一份注册表。输入 `help` 查看当前可用命令，输入 `help <command>` 查看参数说明；插件命令仅在对应插件激活后出现。`tui`、`clear` 等显示类命令只能在本地终端使用。以下是独立的语法示例（提交工具调用后请等它完成再发下一条）：

```text
help loop
status
task_status
tool_list Check
tool_invoke Check
tool_invoke StdCheck {"lines":-1}
tool_invoke GoToStage {"index":2}
shell ls -l
```

- **`tool_invoke` 参数**：只接受 JSON 对象，无参数时直接省略；不支持 Python 位置参数、`key=value` 或表达式。
- **系统命令**：必须显式写成 `shell <command>`，未知命令会直接报错（部分高风险 shell 命令需要确认）。
- **会话目录**：`cd`、`pwd`、`chcwd` 只作用于当前交互会话，不会影响进程工作目录或其他 HTTP 会话。
- **模型并发限制**：提交 `loop`、`chat`、`tool_invoke` 后，界面仍可响应查询命令，但模型执行通道同时只能运行一个任务；前一个操作未结束时再次提交会返回 `busy`。
- **后台标记 `&`**：在 TUI 中，命令末尾加 `&` 可将该操作放到当前会话后台（并不增加模型并发度）；Console 中的长操作默认异步执行，不需要加 `&`。
- **Console 布局**：交互终端按「输出、运行中命令、`(UnityChip)` 输入行」排列，每条活动命令占一行并带转圈提示，空闲时自动隐藏命令区。终端高度不足时，最后一行会显示其余活动命令的数量。从 TUI 返回 Console 后仍可继续看到当前操作。
- **空回车行为**：Console 默认按空回车重复上一条命令，可用 `repeat_mode off` 关闭；TUI 中空回车不触发操作。

长操作会记录 ID、状态以及结果或错误，状态包括 `queued`、`running`、`cancelling` 和终态 `succeeded` / `failed` / `cancelled`（HTTP 对同步命令也会生成已完成记录供查询）。需要注意的是，`succeeded` 只表示命令正常返回，不代表验收通过——例如 `Check` 返回 `check_pass: false` 时，仍需根据 Checker 诊断修复问题。

手动修复后，可按[人工介入与阶段审核](02_assit.md)完成检查并继续推进。

## 3. 暂停、取消、离开界面与关闭实例

| 操作 | 实际效果 |
| --- | --- |
| `Ctrl+C` | 取消当前会话最近的活动前台操作及其子操作。空闲时保留界面。不会取消后台操作或其他会话的工作。 |
| `pause` | 请求暂停本次执行。正在执行的工具会先在安全边界收尾。 |
| `pause_status`、`clear_pause` | 查看或清除暂停标记。清除标记不会启动执行。 |
| `loop [说明]` | 启动或继续当前任务的模型循环。`continue`、`c`、`cont` 调用同一命令，也可附加说明。只执行一轮用 `next_round`。 |
| `q`、`quit`、`exit` | 子页返回一级，根页回到 Console。在任务 Console 中断开当前连接，执行继续。 |
| `stop` | 从可写的 Single 或 Super Console、任务页或 HTTP 命令接口请求结束所选执行。Sub 页不接受此命令。 |
| `tui` | 从交互 Console 重开当前根页，保留原执行和前台操作归属。 |

发出取消请求后，操作可能短暂处于 `cancelling` 状态。请等到它进入 `cancelled`、`failed` 或 `succeeded` 后再提交新的冲突操作，因为取消信号发出后工具和子进程可能还需要一点收尾时间。其他 HTTP 会话发起的操作需按操作 ID 取消；手动启动的外部 MCP 客户端则在客户端侧自行停止。

正常执行 `stop` 时，系统停止接收新操作，取消模型请求，等待活动工具安全返回，随后保存阶段状态、同步工作区、通知客户端并关闭服务。整个关闭流程共享默认 5 秒的超时等待，重复输入 `stop` 不会重置倒计时。

超时后实例保持 `closing`，列出仍在运行的任务、工具或清理步骤。停止请求被接受后先显示 `stopping`，确认进程退出后才显示 `stopped`。从 Shell 运行 `ucagent stop TASK` 时，如果命令服务不可用或拒绝请求，Master 可能终止执行器，未保存的进度可能丢失。

对于基于 LangChain 后端的主模型、摘要和协议探测请求，系统通过异步取消机制中断；同步工具和 Checker 则会在安全边界收尾。如果自定义模型仅实现了同步调用，退出状态会提示该请求无法立即中断。进程信号方面，`SIGTERM` 会触发实例关闭；`SIGINT` 在有本地界面时取消当前前台操作，在无本地界面时请求暂停。

直接启动、Make、attach 和浏览器中的任务 Console 收到 EOF 或输入 `q` 时只断开连接。退出提示区分运行、空闲、暂停、等待输入和待收尾，状态无法核实时会提示查询。按提示重连，也可以用 `ucagent attach --path <任务目录>`。进程退出与验收结果分开报告。

Single 的最后一个有效阶段通过 `Complete` 后，任务自动完成并停止计时。重复调用 `Exit` 不会改变结束时间。Multi 还需由 Super 收齐任务结果并完成最终确认。单次执行或启用 `--exit-on-completion` 的实例会自动收尾。在交互或服务模式下用 `--no-exit-on-completion` 保留实例时，受管工作流会提示阶段已完成、等待收尾。检查结果后输入 `stop`，或在 Web 的 Agent 页点击 **Finish & verify** 并确认。Master 收到最终回执、确认执行退出并核对证据后，才会标记 `evidence_status=accepted`。重新打开阶段会撤销待收尾状态，需重新通过检查。

## 4. HTTP 查询和控制 {#4-http-查询和控制}

`--cmd-api` 和 `cmd_api_start` 会开启同一个 Agent 的网页控制台和命令 API。API 不依赖 TUI 是否打开，关闭浏览器也不会停止实例。如果配置了服务密码，下面的 `curl` 请求需要加上 `-u ':<password>'`。

执行 `cmd_api_start` 后，UCAgent 会在 TCP 监听就绪时尝试用运行主机的默认浏览器打开仪表盘。打开失败时，英文日志会给出手动访问地址。使用 `cmd_api_start --no-browser` 或启动参数 `--cmd-api` 可只启动服务。

| 接口 | 用途 |
| --- | --- |
| `GET /api/cmds` | 查询命令列表，可通过 `prefix` 请求补全 |
| `GET /api/help` | 查看命令签名与帮助，可通过 `cmd` 指定命令 |
| `POST /api/cmd` | 提交命令，返回 `operation_id` |
| `POST /api/cmds/batch` | 按顺序执行多条命令（等待每条及子操作完成），并记录各自结果 |
| `GET /api/runtime/status` | 查询实例、执行和阶段状态、任务结果与活动操作摘要；`?details=false` 省略阶段产物详情 |
| `GET /api/operations` | 分页查询已完成操作的元数据；将返回的 `cursor` 作为下次请求的 `after` |
| `GET /api/operations/{operation_id}` | 查询指定操作的状态、结果、错误与取消标志 |
| `POST /api/operations/{operation_id}/cancel` | 请求取消该操作及其子操作 |
| `POST /api/operations/foreground/cancel-session?session_id=会话编号&expected_client_id=执行编号` | 取消指定会话正在进行的前台操作 |
| `POST /api/runtime/pause` | 请求协作暂停，当前正在执行的调用会先完成 |
| `GET /api/mission` | 查询阶段列表。运行中的主工作区同时返回页面所用的 `control_revision` 和执行标识 `client_id` |
| `GET /api/stages/state` | 查询阶段状态和 `control_revision` |
| `POST /api/stages/review` | 按指定阶段及版本提交人工审核，可在批准后继续执行 |
| `POST /api/stages/update` | 按版本更新阶段开关 |

`/api/cmds/batch` 接收 `cmds` 字符串数组，可复用 `session_id`。如果其中某条命令失败，系统会记录错误并继续执行后续命令，最后汇总全部结果，已完成的步骤不会回滚。

例如，在另一个终端中查询状态或提交命令：

```bash
curl -s http://127.0.0.1:8765/api/runtime/status
curl -s http://127.0.0.1:8765/api/cmd \
  -H 'Content-Type: application/json' \
  -d '{"cmd":"status","session_id":"operator-a"}'
```

响应中的 `status: accepted` 表示请求已接收，可查看 `data.state` 或按返回的 `<operation_id>` 查询最终结果（或发起取消）：

```bash
curl -s "http://127.0.0.1:8765/api/operations/<operation_id>"
curl -s -X POST "http://127.0.0.1:8765/api/operations/<operation_id>/cancel"
```

使用 HTTP 命令接口时需要注意以下几点：

- **会话标识与目录**：在同一交互会话中请复用 `session_id` 以保留 `cd` 等状态（未传时会为每次请求新建会话）。可选参数 `cwd` 必须指向工作区内已存在的目录。需要确认执行的 shell 操作，需在请求中传入 `confirmed: true`。
- **阶段写操作版本校验**：`review` 和 `update` 都必须携带最近读取到的 `control_revision` 作为 `expected_revision`。审核请求包含 `index`、`expected_revision`、`approved`（以及可选的 `message`，批准后如需继续执行则设 `resume: true`）。批量更新包含 `indices`、`expected_revision` 及目标开关（`hmcheck_needed`、`skip`、`llm_fail_suggestion` 或 `llm_pass_suggestion`，其中两个 LLM 开关传 `null` 可恢复继承）。遇到 `stale_revision` 请重新读取阶段状态；遇到 `busy` 请先等待或取消冲突操作。
- **入口权限边界**：HTTP 接口会拒绝本地显示类命令；子工作区视图也无法通过命令或取消接口控制父工作区。另外，MCP 工具调用不会生成这些 HTTP 操作 ID，入口边界见[架构与工作原理](../03_develop/02_architecture.md)。

Web 工作台按工作区分别刷新状态、阶段、工具、文件和最近修改。切换工作区会清空原有阶段选择并关闭文件操作窗口。已发出的写入可能仍会在原工作区完成，尚未发送的批量上传会停止。阶段批量操作沿用列表显示时的版本。其他操作者改变版本后，页面会清空旧选择，请核对新状态并重新勾选。调用 `POST /api/stages/update` 时，若列表返回了执行标识，请同时带上查询参数 `expected_client_id`，避免将修改应用到重启后的执行。

### 工作区文件和阶段历史

在浏览器打开 `/view/ut_project/docs/Report.md` 可查看独立预览，使用与文件管理器 **View** 相同的渲染。带 `/workspace/` 的地址直接提供原文件，Markdown 以纯文本显示。没有预览的文件会跳转到原文件地址，由浏览器处理。Markdown 中的 `../notes.md` 从当前文件所在目录解析，`/notes.md` 从选定工作区根目录解析。文件链接在新标签页打开，文内锚点留在当前预览中。

Web 端的文件管理遵循操作员权限：只受 HTTP 认证、选定工作区的路径边界和操作系统权限约束，不受 LLM 工具 `write_dirs/un_write_dirs` 规则限制，也不会自动修改文件权限。操作员读取、编辑和上传文件不会记作 LLM 的工具使用或参考文件读取记录。

打开 `/view/ut_project/results` 可浏览选定工作区中对应的目录。点击目录名可进入下一级，点击文件名可打开独立预览，`/view/` 打开工作区根目录。

目录页和文件预览沿用当前浏览器为该服务地址保存的主题。可在页头选择 **Dark**、**Light** 或 **Graphite**。

如果通过 `sub_workspace` 选中了子工作区，文件操作将被限制在该子工作区内；上传、重命名、读取和下载都会校验解析后的最终路径及符号链接目标。删除操作支持递归删除选定目录，但会保护工作区根目录。如需删除整个子工作区，请使用专用的子工作区删除入口；其中的 `cleanup_parents=true` 仅会清理删除后变成空目录的非工作区父目录，保留其他文件与工作区。

查看阶段产物、历史文件及差异均为只读操作，不会同步历史、创建提交或运行 Checker：

- 查看当前文件用 `GET /api/stage/{index}/file_current?file_path=…`。只有正在运行的当前阶段可通过 `POST /api/stage/{index}/file_current/sync?file_path=…` 显式同步历史。子工作区的保存快照只支持查看。
- 文件从当前工作目录删除后，仍可读取它此前已提交的阶段历史版本；如果历史不可用，接口会直接提示缺失。

## 5. 恢复范围

在同一进程内切换 Console 和 TUI 会保留本地交互上下文，HTTP 服务也会继续作用于同一个实例。阶段状态、历史记录和部分工具证据会持久化到工作区，进程重启后可据此恢复阶段工作。

本机使用 `ucagent attach --path <workspace>`（或 `ucagent attach <task-id> --root <root>`）连接已有控制进程。连接入口仅监听本机回环地址，每次执行的凭据保存在当前用户的私有登记目录中。它不改变 once、输入结束或任务完成时的退出策略。网络访问仍需显式配置服务。操作 ID 只在原进程中有效，回看输出不会恢复执行中的调用。执行与尝试的选择见 [Global Agent](13_global_agent.md)。
