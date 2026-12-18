
# Web Master 使用指南

Web Master 提供一个集中管理项目、任务和 Agent 的浏览器界面。第一次启动可跟着[图文教程](../01_start/04_master_mode.md)操作。已打开面板时，按下面的任务选择页面。

## 1. 功能概览

- **Projects**：创建、打开或恢复 single 和 multi 项目，沿用[项目工作区](15_workspaces.md)。
- **Launch**：上传电路与规格、解析模块、编译，预览启动参数。
- **Dashboard**：查看在线和离线的 Agent，按状态筛选和排序。
- **Task**：查询托管任务状态和日志，停止或删除任务。
- **Agent**：检查某个阶段的文件、比较改动、设置审核或跳过阶段。
- **Web Terminal**：打开在线终端，与本地终端并行使用。

---

## 2. 快速开始

### 2.1 启动 Master

Master 保留了本地 Console，用于执行 Master API、任务管理、终端、状态查询和文件操作等命令，但本身不会初始化、探测或调用模型后端；如果输入 `loop`、`chat`、`next_round` 等模型执行命令，`BlankBackend` 会直接返回不支持。

```bash

# 源码仓库：默认持久工作区 ./workspace
make as_master

# 选择其他管理根

make as_master WORKSPACE=workspace_B

# 安装后的命令
ucagent --as-master-persist --as-master
```

默认访问地址：

```text
http://localhost:8800
```

如需密码保护：

```bash
ucagent --as-master-persist --as-master --as-master-password "your_password"
```

该密码同时保护 HTTP 页面以及四个 task/agent 的终端和 Web Console WebSocket 代理（代理会先验证 Master 凭据，再使用子 Agent 凭据连接上游）。未设置密码时，页面和代理均不校验登录，切勿把无密码的 Master 暴露到不可信网络。如需为心跳注册设置密钥，在 Master 端加 `--as-master-key <key>`，各 Agent 启动时传入 `--master <host:port> <key>`。

Master 本身启动不需要模型地址、API Key 或模型名称；如果想通过 Launch 页面启动子 Agent，可在 Master 进程环境中预先配置好模型变量，供启动子 Agent 时继承。

Master 模式下的 `--backend` 仅用于设置 Launch 页启动子 Agent 时的默认 backend；Master 当前进程始终运行在无模型 backend 上。

如果 Master 和子 Agent 需要运行在 Docker Swarm 中，请先按 [Docker Swarm 部署](11_docker_swarm.md)准备好 2–3 节点集群，再在 manager 节点上执行 `make swarm_master`——该目标会启动 Master Web，并将 Launch 页默认模式设为 `docker_swarm`。

### Projects 与 Launch

**Projects** 按照与 CLI 相同的目录规则创建、打开和恢复 single/multi 项目；表单和 API 的完整说明见[项目工作区](15_workspaces.md)。项目入口使用本地进程，**Launch** 上传/编译入口继续使用所配置的进程或容器执行器。打开已有 CLI 项目时选择 Projects，无需复制工作区。

共用一个工作区时，在 **Projects** 中为 Multi 填 `.`，为 Single 填 `Adder` 等子目录。指定 DUT 和工作流启动 Multi 时可填 **Super task name**。已有运行实例可用 **Attach** 连接。独立的 **Launch** 页面在 `.ucagent/staging/` 暂存上传及编译包，保留压缩包和容器执行选项。

一个管理根可以登记多个项目根。每个 multi 项目使用自己的 Master 数据库，任务编号属于该数据库，因此不同项目都可能出现 `task-000001`。Web 项目进程的 stdout/stderr 保存在项目 `log/web/<client_id>/`。

### 与 Multi 共用管理空间

同一个管理根目录下只有一个 Master 写入数据库。Multi 连接该 Master 后，会复用 `/api/tasks`、`/api/relaunch`、停止、CMD 控制和事件接口，Web 页面上也能直接看到相同任务：

- 新任务默认分配 `task-000001` 等持久递增编号，已结束记录会保留。
- 原工作区 relaunch 会沿用原 `task_id/workspace_id` 并生成新的 `client_id`，准备日志与已验收产物保存在 `.ucagent/master_db/task_history/`（Global/Super/Sub 文本日志位置见[日志说明](13_global_agent.md#消息与日志的本地保存)）。

共享队列仍受 `master_api.max_task_count` 的物理任务上限约束；Multi 还会额外管理会话执行容量与命名资源，任务暂停后需要等正在执行的任务进程完全退出才会释放名额。Global 的默认会话、复用判定与功能差异见 [Global Agent](13_global_agent.md)。

### 2.2 连接 Agent 到 Master

在任务的启动命令中用 `--master` 指定 Master 的地址。以下用[准备好的 ToffeeUT 工作区](../01_start/02_normal_mode.md)演示。Master 要求注册密钥时：

```bash
ucagent toffee-ut workspace/Adder Adder --master 127.0.0.1:8800 your_key
```

未配置注册密钥时：

```bash
ucagent toffee-ut workspace/Adder Adder --master 127.0.0.1:8800
```

### 2.3 单机容器启动

在已安装 Docker 的主机上运行。以下命令仅向本机发布管理端口，并将工作区保存在本地 `web_management/` 目录，退出容器后数据仍会保留：

```bash
mkdir -p web_management  # 创建用于持久化项目和运行记录的宿主机目录
docker run --init -it --rm -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master 0.0.0.0:8800  # 在容器内启动 Master
```

浏览器访问 `http://localhost:8800`。容器内路径以 `/workspaces` 为准，可将已有 DUT 放入主机的挂载目录或通过 Launch 上传；容器内的模型客户端需要单独配置，不会自动复用主机上未挂载的登录状态。

如果子 Agent 使用 LangChain，先按[模型 API 配置](01_direct.md#1-配置模型)在当前主机导出模型变量，再用下面的命令替换上面的 `docker run`（`-e` 只写变量名，由 Docker 读取当前环境）：

```bash
docker run --init -it --rm -e OPENAI_API_BASE -e OPENAI_API_KEY -e OPENAI_MODEL -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master 0.0.0.0:8800 --backend langchain  # 为子 Agent 传入 API 配置
```

也可自行创建 `~/.ucagent_docker_env`，填写以下占位值；与 shell 配置不同，此文件不写 `export`，注释必须独占一行：

```dotenv
OPENAI_MODEL=<model_name>
OPENAI_API_KEY=<your_key>
OPENAI_API_BASE=https://<provider>/v1
# 可按模型能力添加 OPENAI_CONTEXT_SIZE 和 OPENAI_OUTPUT_SIZE
```

```bash
docker run --init -it --rm --env-file "$HOME/.ucagent_docker_env" -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master 0.0.0.0:8800 --backend langchain  # 从文件加载子 Agent 的 API 配置
```

`-e` 和 `--env-file` 二选一。妥善保管凭据文件，不提交到仓库。无法访问 `ghcr.io` 时，可尝试项目 Make 配置中使用的 `ghcr.nju.edu.cn/xs-mlvp/ucagent:latest`，以镜像站实际可用版本为准。多机部署见 [Docker Swarm 部署](11_docker_swarm.md)。

---

## 3. Dashboard（总览页）

### 3.1 常用操作

1. 搜索 Agent（ID/Host/Mission）
2. 按状态过滤（online/offline）
3. 按字段排序（last_seen/阶段位置等）
4. 分页浏览大规模 Agent 列表
5. 批量删除离线 Agent

状态筛选只检查当前页，搜索结果也可能受当前加载页限制。找不到某个 Agent 时，清除筛选后翻页，或去 Task 页按任务 ID 查找。不要从筛选后的空页面推断所有任务都已停止。

在同一浏览器中打开另一个 Dashboard 标签页时，旧标签页会显示 **Dashboard opened in another tab**，停止访问 Master，并取消仍在等待的请求。点击 **Reactivate this tab** 会重新加载当前页并恢复刷新。

列表和 Detail 中的进度条按已完成及跳过的阶段数计算，分别显示 completed 和 skipped 数量；开始最后一个阶段不会自动显示满条。缺少阶段状态的旧记录显示完成情况不可用，不根据当前阶段序号猜测完成数量。

### 3.2 离线清理策略

可启用 Auto-delete offline 并设置检查间隔与阈值时间，减少僵尸实例对面板的干扰。

建议：

1. 开发环境：阈值较短（例如 5-10 分钟）
2. 共享环境：阈值较长（例如 30-60 分钟）

---

## 4. Launch（任务创建页）

### 4.1 标准流程

Launch 文件浏览默认从 Master 管理工作区开始。建议在 `launch.file_browser_roots` 中列出所需目录的绝对路径；相对路径按 Master 的启动目录解析。有效目录替换默认浏览根，若没有有效目录则仍使用管理工作区。

1. 打开 **Launch**，等待自动预留工作区并核对 **Workspace ID** 和 **Reserved Path**
2. 上传或导入 RTL/Spec/Requirement/Config 文件。普通文件按类别和文件名保存，不保留父目录。含相对引用或同名文件的工程可用 **Select On Server** 选择服务器上的 `.f` 文件列表，保留其原位置，并检查列表中的路径和 include 目录
3. 标记 **Main RTL**（或添加 `.f` 文件列表）和 **Verification Needs**，解析或手动填写顶层模块
4. 选择 DUT 名称、模块与 Picker 仿真器后执行编译
5. 在 **Launch Settings → Config Path** 选择预设，检查命令预览并启动托管任务

内置预设使用 `applications`：**UT**（单元测试）选择 `toffee-ut:ut`，**Formal** 选择 `formal:formal`。
命令预览用 `--application` 表示选定的工作流基线，另选 YAML 作为用户配置。产物目录留空时采用工作流默认值。使用 **Formal** 时，先安装对应应用和 FormalMC，在 **Output Directory** 填写 `formal_test`，并确认命令预览包含 `--output formal_test`。

编译区的 **Picker Simulator** 使用横向单选勾选项，按 `launch.default_args.simulator` 列表顺序显示，默认勾选第一个可用仿真器。默认优先级为 `[verilator, vcs, gsim, uvs]`；例如优先使用 VCS，可配置：

```yaml
launch:
  default_args:
    simulator: [vcs, verilator, gsim, uvs]
```

`simulator` 列表必须非空且名称不能重复，页面只会显示并自动选中列表中配置的仿真器。界面会根据 Master 进程的 `PATH` 检测 `picker` 和各仿真器可执行程序：

- 不可用项会置灰禁用（鼠标悬停可查看原因），点击 **Refresh** 可重新检测。
- 刷新时会尽量保留仍可用的手动选择；若当前选择不可用，则改选优先级最高的可用项。若全部不可用，则不勾选任何项并禁用编译按钮。
- 编译在 Master 环境执行，许可证和工具链是否就绪以编译日志为准。

| 仿真器 | 编译时自动配置的波形后缀 | 访问模式 |
| --- | --- | --- |
| Verilator | `.fst` | `--rw mem_direct` |
| GSim | 无；当前 Picker wrapper 未接通录制 | `--rw mem_direct` |
| VCS | `.fsdb` | `--rw dpi` |
| UVS | `.usdb` | `--rw dpi` |

仿真器选择规则同时适用于单任务和批量编译，具体如下：

- **批量与切换**：批量运行期间，每个编译与启动请求都沿用开始时勾选的仿真器；切换仿真器后必须重新编译才能启动任务。任务启动与 Relaunch 会直接复用编译产物中记录的仿真器，不再重复检测编译工具是否可用。
- **YAML 与 API 参数**：单任务 YAML 导入使用顶层 `simulator: vcs`，编译 API 使用字符串请求字段 `simulator`（省略时按配置顺序选用第一个可用项）；批量任务统一使用表单选择。
- **附加参数限制**：附加的 `picker_args` 不会覆盖仿真器、访问模式、波形文件名或目标名称。各后端输入与配置见[单元测试仿真器指南](15_simulators.md)。

Launch 默认设置 `mcp_server: true`、`mcp_server_no_file_tools: false`，会为新任务启动包含文件工具的 MCP（实际工具仍受工作流注册、`tools.ignore_tools` / `tools.selected_tools` 和文件权限约束）。切换 backend、生成命令预览以及提交单个或批量任务都会保留文件工具开关的当前选择。

任务工作流可以通过 `runtime_options.required_mcp_tools` 声明必需的 MCP 工具名列表（默认空列表，即无额外要求）。MCP 启动前会检查最终工具集合，若缺少必需工具则返回缺失项和恢复建议。多 Agent 监督器的 MCP 端点按委派权限提供工具，不套用业务工作流的这份清单。

以上默认配置只影响新启动的任务。如果已有任务需要补开文件工具：先暂停任务，在任务 Console 用 `mcp_server_status` 记下当前监听主机和实际端口，用 `stop_mcp_server` 停止服务，再运行 `start_mcp_server <host> <port>`（不加 `--no-file-ops`）重启；等状态变为 `ready` 后，按实际地址重连 `/mcp` 并刷新客户端工具列表。

Docker、Docker Swarm 和 Kubernetes 启动时，会保留 Master 已解析的应用来源。本地应用项目和清单中声明的额外 Python 导入目录都会挂载到容器内的相同绝对路径（已有覆盖这些路径的挂载会直接复用）；配置了 `UCAGENT_MASTER_SOURCE` 时，仓库内应用的挂载路径会按该主机目录换算。执行节点必须能访问这些主机目录，镜像中仍需包含应用依赖；已安装的应用则继续按 ID 从镜像内加载。

### 4.2 建议实践

1. 每次调整主模块后重新编译
2. 保留 Requirement 与 Config 的版本标签，便于回溯
3. 启动前先看 Command Preview，确认 backend/master/export-cmd-api 参数

### 4.3 并行任务上限与等待队列

`master_api.max_task_count` 控制 Master 同时执行的最大任务数，默认 100：

1. 达到上限后再启动的任务进入 waiting 状态，不占用执行额度
2. 有任务结束释放额度后，等待任务按启动顺序自动启动
3. 等待任务只在 Task 页的 Launch Queue 面板中列出（含任务 ID、DUT、创建与入队时间等信息），主任务列表不显示等待任务
4. Launch Queue 面板支持拖拽或 ▲▼ 按钮调整等待任务的启动顺序，重新提交的任务排在队尾
5. Master 页的 Waiting 统计与 TOTAL/ONLINE/OFFLINE 同级展示当前等待任务数
6. Task 页摘要栏常驻显示当前最大并发数（`master_api.max_task_count`）
7. 要撤销等待任务，先在 Task 页勾选 **Show delete**，再在 Launch Queue 选择 **Cancel**。确认后会删除等待任务记录和对应的工作区目录。

---

## 5. Task（托管任务页）

### 5.1 页面能力

1. 按状态、关键字、DUT 过滤（waiting 任务仅在 Launch Queue 面板显示，见 4.3）
2. 分页查看任务
3. 查看任务详情（命令、注册状态、PID）
4. 查看 stdout/stderr 日志
5. 勾选 **Show delete** 后才能操作 **Stop** 和 **Delete**。这里的 **Stop** 请求成功后，页面会在 3 秒后自动尝试删除任务记录。任务仍在停止中时，服务端会拒绝删除。若只想停止并保留记录，在 Dashboard 勾选 **Show stop**，再点正在启动或运行的托管实例旁的 **Stop**。
6. 在 Launch Queue 面板调整等待任务的启动顺序并撤销等待任务（见 4.3）

### 5.2 典型排障路径

1. 任务卡在 starting：先看 command 与环境变量展开结果
2. 任务 failed：优先看 stderr，再看 workspace 与 DUT 参数
3. Agent 未注册：检查 --master 地址、key、网络连通性
4. 任务一直 waiting：并行任务已达到 `master_api.max_task_count` 上限，详情页可见队列位置，等待自动启动或撤销任务

若启动报 `HTTP listeners failed to start`，错误信息会标明服务名称及冲突的 TCP 地址或 Unix socket 路径。默认自动生成的 socket 路径遇到占用时会改用唯一名称，并通过服务状态和心跳公布实际路径；显式指定的 `--sock` 路径冲突仍会报错，已有路径不会被自动删除。

### 5.3 历史分页与长期运行

任务页及等待队列采用服务端游标分页，每页最多 100 条（调整队列顺序只作用于当前连续窗口）。任务详情中的 Executions / Subs 支持分页回看历史执行与 Sub，并可按完整执行 ID 打开对应详情。

管理记录保存在 `.ucagent/master_db/management.sqlite3`；如果存在旧的 JSON 管理目录，需先停机再显式导入，详情见[开发架构](../03_develop/12_multi_agent_architecture.md#历史存储与资源边界)。

---

## 6. Agent 页面高级操作

左侧依次显示阶段信息、工具调用次数和 Agent Status。三块区域独立滚动，拖动它们之间的横向分隔栏可以调整高度；高度比例会自动保存，Reset UI 可恢复默认布局。Agent Status 按可用宽度在同一行排列多项信息。

### 6.1 阶段快捷控制

阶段列表和 Master Detail 用绿色表示完成、红色表示当前阶段、黄色表示跳过，并附状态文字、阶段序号、失败次数和耗时。完成工作区使用相同的展示规则。

页面支持单阶段快捷开关：

1. HM：人工检查开关
2. Skip：跳过开关
3. LF：LLM Fail Suggestion 开关
4. LP：LLM Pass Suggestion 开关

### 6.2 阶段批量控制

可多选阶段后批量设置：

1. HM On/Off
2. Skip/Unskip
3. LFail On/Off
4. LPass On/Off

### 6.3 阶段产物复盘

对阶段输出文件可进行：

1. 内容查看
2. Diff 查看（当前结果与变更对比）
3. 快速定位失败阶段对应产物

文件查看窗口默认占屏幕宽度约 92%、高度约 88%，打开后即可用滚轮阅读；标题和底部按钮保持固定。边缘拖动仍可调整大小并记忆布局；标题栏的 Reset size 可单独恢复文件窗口的默认大小及居中位置。

在 Master 的地址后加上 `/view/ut_project/results`，可浏览其管理工作区中对应的目录。`/view/` 打开工作区根目录。点击目录名可进入下一级，点击文件名可预览文件。也可以在任务或 Agent 的 CMD 代理地址后加上同样的路径，浏览该实例的工作区。Master 的私有数据库目录仅供服务端使用。

独立目录页和文件预览沿用 Master 在当前浏览器中保存的主题。可在页头选择 **Dark**、**Light** 或 **Graphite**，同一 Master 地址下已打开的页面也会同步更新。

### 6.4 Message 与 Console

从 **Projects → Attach** 连接已有执行。Global 首页显示对话、等待人工处理的任务数和任务摘要，可明确选择暂停、继续或取消。Global、Super、Sub 共用 **Agents** 悬浮树，打开时不挤占页面。搜索过滤当前页，展开 Super 后可翻看下级。用面包屑返回上级，或按住 Ctrl 点击链接在新标签页打开。

Single、Super、Sub 共用阶段、工具、统计、文件与输出区布局。右下角共用一个输出面板，默认选中 **Message**，展示用户输入、模型回复、已公开的推理和工具调用与结果。Global 的 Message 仅显示对话。**Console** 显示阶段和服务诊断、标准输出与错误、命令及执行结果。HTTP 访问记录和重复的终端回显不进入这两个视图。各视图独立保留游标、未读数、滚动位置和草稿，**Clear** 只清空当前标签页选中的视图。多个仪表盘可以和 TUI 同时打开。

需要人工介入时，两个切换按钮上方显示 **Details** 和当前问题允许的操作。查看详情不会修改任务。回复、追加额度、审核和恢复需要在弹窗中确认。问题或阶段版本已变化时，刷新后再操作。Sub 的补充指令交给父 Super。共享目录的 Sub 直接修改 Super 工作区，独立目录的 Sub 使用本次尝试的专属目录。文件操作和 Xpra 都使用选中对象的工作区。

**History** 读取冻结的快照与保留的输出。缺失内容会显示不可用，变更文件名本身不代表已保存副本。查看已存产物的方法见 [Xpra](09_web_xpra.md)，保留范围见 [Global Agent](13_global_agent.md#消息与日志的本地保存)。

---

### 6.5 报告与波形同步

使用压缩工作区启动任务时，子 Agent 的 `master_api.sync_workspace.on_stage_complete` 和 `on_exit` 默认在阶段完成及退出时将工作区同步回 Master。默认规则保留单元测试结果目录（默认为 `ut_project/results/`）与 Picker 原生数据库，排除缓存等临时文件。依赖原运行路径的情形见 [VCS 查看指南](10_vcs.md)和 [UVS 配置](15_simulators.md#uvs)。

`master_api.sync_workspace.ignore_patterns` 同时控制 Master 端的打包下载与子 Agent 端的打包回传，两端各自读取自己生效的配置：

- 自定义列表会完整替换默认列表，配置时注意不要漏掉关键产物。
- 排除 DUT 数据库会影响子任务的覆盖率收集；排除结果目录会导致 Master 端缺少报告及关联波形。
- 修改配置后需重新加载相关服务或任务，已被过滤掉的文件不会自动补回。

---

## 7. Web Terminal 与访问模式

### 7.1 两种常见模式

1. web-console：浏览器控制台模式（独立 Web 入口）
2. web-terminal：Web 终端模式（可与本地终端并行）

需要同时保留本地交互时，选择 `--web-terminal`。[Xpra](09_web_xpra.md) 使用独立连接，可与任一种终端模式共用。

### 7.2 多会话建议

启用多个终端会话时，建议通过不同 URL/页签区分任务，避免误操作。

Agent 页面内的 Runtime 命令栏按页面和工作区保存独立目录；切换工作区时回到目标工作区根目录。路径补全跟随当前会话目录，含空格的候选会保留完整命令并自动加引号。

---

## 8. 代理与网络说明

Master 支持统一代理转发到 task/agent 的 cmd、terminal、web-console 访问路径。

当出现连接问题时，按以下顺序排查：

1. Master 页可见但子页面失败：检查代理路径与鉴权
2. 页面可开但 WS 不稳定：检查反向代理/网关是否放通 websocket
3. 本地可连远端不可连：检查绑定地址（127.0.0.1 vs 0.0.0.0）

---

## 9. 安全与权限建议

1. 公网或共享网络务必开启密码保护
2. 对外暴露时配合网关鉴权和 TLS
3. 定期清理离线 Agent 与无效任务记录

---

## 10. FAQ

### Q1：为什么 Launch 编译成功但任务启动失败？

优先检查：

1. backend 是否可用
2. 启动环境变量是否完整
3. master 地址与 key 是否正确

### Q2：为什么 Task 显示 running，但 Agent 页面打不开？

通常是注册延迟或代理链路问题，先看 Task 详情中的注册状态与日志。

### Q3：什么时候用 TUI，什么时候用 Web？

1. TUI：本地快速调试、命令细粒度操作
2. Web：集中管理、多任务运维、远程协作
