
# Web Master 使用指南

项目目录和 single/multi/Web 的统一规则见[项目工作区](15_workspaces.md)。

本文给出 UCAgent Web Master 的完整操作流：

1. 进入 Master 仪表盘查看 Agent 状态
2. 在 Projects 创建/打开 single 或 multi 项目，或在 Launch 上传并编译 DUT 任务
3. 在 Task 页面管理任务生命周期
4. 在 Agent 页面执行阶段批量操作与结果复盘

---

## 1. 功能概览

Web Master 不只是状态展示，而是完整的任务管理入口，核心能力包括：

1. Dashboard：Agent 列表、筛选、排序、分页、离线策略
2. Launch：工作区创建、文件导入/上传、模块解析、编译、启动参数预览
3. Task：托管任务列表、状态筛选、日志查看、停止/删除
4. Agent：阶段快捷操作（HM/Skip/LFail/LPass）、阶段文件查看、Diff 对比
5. Web Terminal：在线终端访问（可与本地终端并行）

---

## 2. 快速开始

### 2.1 启动 Master

Master 保留本地 Console 控制台，用于执行 Master API、任务、终端、状态和文件管理命令，但不会初始化、探测或调用 API/命令行模型后端。执行 `loop`、`chat`、`next_round` 等模型工作命令时，`BlankBackend` 会直接返回不支持，不会调用模型。

```bash

# 源码仓库：默认持久工作区 ./workspace
make as_master

# 推荐：持久化工作区
make as_master_persist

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

该密码同时保护 HTTP 页面和四个 task/agent 的终端、Web Console WebSocket 代理；
代理先验证 Master 凭据，再使用子 Agent 凭据连接上游。未设置密码时页面和代理不要求登录，
不要把无密码 Master 暴露到不可信网络。
如需为心跳注册设置密钥，在 Master 端使用 `--as-master-key <key>`，各 Agent 用 `--master <host:port> <key>` 注册。

Master 启动本身不要求模型地址、API Key 或模型名称。若需要从 Launch 页面启动子 Agent，可在 Master 进程环境中配置模型变量；它们只用于构造子 Agent 的启动环境。

Master 模式下的 `--backend` 用于设置 Launch 页启动子 Agent 时的默认 backend；Master 当前进程始终使用无模型 backend。

如果 Master 和子 Agent 需要运行在 Docker Swarm 中，请按 [Docker Swarm 部署](11_docker_swarm.md)
完成 2-3 节点集群准备，并在 manager 上执行 `make swarm_master`。该目标会启动
Master Web 并将 Launch 页默认模式设置为 `docker_swarm`。

### Projects 与 Launch

**Projects** 按照与 CLI 相同的目录规则创建、打开和恢复 single/multi 项目；表单和 API 的完整说明见[项目工作区](15_workspaces.md)。项目入口使用本地进程，**Launch** 上传/编译入口继续使用所配置的进程或容器执行器。打开已有 CLI 项目时选择 Projects，无需复制工作区。

一个管理根可以登记多个项目根。每个 multi 项目使用自己的 Master 数据库，任务编号属于该数据库，因此不同项目都可能出现 `task-000001`。Web 项目进程的 stdout/stderr 保存在项目 `log/web/<client_id>/`。

### 与 Multi 共用管理空间

同一管理根只有一个 Master 写入数据库。Multi 连接该 Master，复用 `/api/tasks`、`/api/relaunch`、停止、CMD 控制和事件接口；Web 页面能看到相同任务。新任务默认使用 `task-000001` 等持久递增编号，已结束记录保留。原工作区 relaunch 保持 `task_id/workspace_id`，新进程使用新的 `client_id`，准备日志和已验收产物保存在 `.ucagent/master_db/task_history/`；Global/Super/Sub 文本日志位置见[日志说明](13_global_agent.md#消息与日志的本地保存)。

共享队列仍执行 `master_api.max_task_count` 的物理任务限制；Multi 另声明会话执行容量与命名资源，暂停后的名额须等写入者退出才释放。Global 的默认会话、复用判定与功能差异见 [Global Agent](13_global_agent.md)。

### 2.2 连接 Agent 到 Master

按[普通模式](../01_start/02_normal_mode.md)准备单元测试工作区。Master 要求注册密钥时：

```bash
ucagent toffee-ut workspace/Adder Adder --master 127.0.0.1:8800 your_key
```

未配置注册密钥时：

```bash
ucagent toffee-ut workspace/Adder Adder --master 127.0.0.1:8800
```

### 2.3 单机容器启动

在已安装 Docker 的主机运行。以下命令只向本机发布管理端口，并把工作区保存在宿主机 `web_management/`；退出容器后目录仍保留：

```bash
mkdir -p web_management  # 创建用于持久化项目和运行记录的宿主机目录
docker run --init -it --rm -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master 0.0.0.0:8800  # 在容器内启动 Master
```

浏览器访问 `http://localhost:8800`。容器内路径以 `/workspaces` 为准；已有 DUT 可放入宿主机的挂载目录，也可通过 Launch 上传。容器中的模型客户端需自行完成配置，不能直接复用宿主机上未挂载的登录状态。

若子 Agent 使用 API 模型，先按[直接使用](01_direct.md#1-配置模型)在宿主机导出模型变量，再用以下命令替代上面的 `docker run`。`-e` 只写变量名，由 Docker 读取当前环境：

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

列表必须非空、名称不能重复，只显示并自动选择列表中配置的仿真器。页面根据 Master 进程的 `PATH` 检测 `picker` 与各仿真器可执行程序；不可用项置灰禁选，悬停显示原因，点击 **Refresh** 可重新检测。刷新会保留仍可用的手动选择；当前选择不可用时，改选优先级最高的可用项。全部不可用时不勾选任何项，并禁用编译。编译在 Master 环境执行；许可证和工具链是否就绪以编译日志为准。

| 仿真器 | 编译时自动配置的波形后缀 | 访问模式 |
| --- | --- | --- |
| Verilator | `.fst` | `--rw mem_direct` |
| GSim | 无；当前 Picker wrapper 未接通录制 | `--rw mem_direct` |
| VCS | `.fsdb` | `--rw dpi` |
| UVS | `.usdb` | `--rw dpi` |

仿真器选择适用于单任务和批量编译。批量运行期间，每个编译与启动请求均使用开始时勾选的仿真器。切换仿真器后须重新编译才能启动任务。任务启动与 Relaunch 复用已有编译产物记录的仿真器，不再检测编译工具是否可用。单任务 YAML 导入使用顶层 `simulator: vcs`，编译 API 使用字符串请求字段 `simulator`，省略时按配置顺序选择第一个可用项；批量任务统一使用表单选择。附加 `picker_args` 不能覆盖仿真器、访问模式、波形文件名或目标名称。各后端输入与配置见[单元测试仿真器指南](15_simulators.md)。

Launch 默认设置 `mcp_server: true`、`mcp_server_no_file_tools: false`，为新任务启动包含文件工具的 MCP；实际工具仍受工作流注册、`tools.ignore_tools` / `tools.selected_tools` 和文件权限约束。切换 backend、生成命令预览与提交单个或批量任务均保留文件工具开关的当前选择。

普通任务工作流可以用 `runtime_options.required_mcp_tools` 声明必需的 MCP 工具名列表，默认空列表表示没有额外要求。MCP 启动前检查最终工具集合；缺失必需工具时返回缺失项与恢复方式。多 Agent 监督器的 MCP 端点按委派权限提供工具，不套用业务工作流的这份清单。

默认配置只影响新启动的任务。已有任务先暂停，在任务 Console 用 `mcp_server_status` 记下当前监听主机和实际端口，再用 `stop_mcp_server` 停止 MCP。用 `start_mcp_server <host> <port>` 按原地址启动，省略 `--no-file-ops`。再次查询状态，等 `state` 为 `ready` 后按实际地址重新连接 `/mcp`，刷新客户端工具列表并确认所需的文件工具可用。

Docker、Docker Swarm 和 Kubernetes 启动会保留 Master 已解析的应用来源。本地应用项目及清单声明的额外 Python 导入目录会挂载到容器中的相同绝对路径；已有覆盖这些路径的挂载会复用。使用 `UCAGENT_MASTER_SOURCE` 时，仓库内应用的挂载来源按该宿主机路径换算。运行节点必须能访问这些宿主机目录，镜像仍需安装应用依赖；安装态应用则继续按 ID 从镜像中加载。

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
7. 等待任务可在 Launch Queue 面板撤销（Cancel），撤销会删除任务记录及其工作区目录

---

## 5. Task（托管任务页）

### 5.1 页面能力

1. 按状态、关键字、DUT 过滤（waiting 任务仅在 Launch Queue 面板显示，见 4.3）
2. 分页查看任务
3. 查看任务详情（命令、注册状态、PID）
4. 查看 stdout/stderr 日志
5. 停止任务与删除记录
6. 在 Launch Queue 面板调整等待任务的启动顺序并撤销等待任务（见 4.3）

### 5.2 典型排障路径

1. 任务卡在 starting：先看 command 与环境变量展开结果
2. 任务 failed：优先看 stderr，再看 workspace 与 DUT 参数
3. Agent 未注册：检查 --master 地址、key、网络连通性
4. 任务一直 waiting：并行任务已达到 `master_api.max_task_count` 上限，详情页可见队列位置，等待自动启动或撤销任务

若启动报 `HTTP listeners failed to start`，错误信息会标明服务名称及冲突的 TCP 地址或 Unix socket 路径。默认自动生成的 socket 路径遇到占用时会改用唯一名称，并通过服务状态和心跳公布实际路径；显式指定的 `--sock` 路径冲突仍会报错，已有路径不会被自动删除。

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

### 6.4 执行信息与系统日志

右下角 Output 默认显示 **Activity（执行信息）**：模型/后端消息、工具调用与结果，以及操作结果通知。工具和阶段运行日志、普通 stdout/stderr、命令流式输出、HTTP 访问记录与服务诊断归入 **System logs（系统日志）**；警告或错误会在页签上提示。**Raw output（原始输出）** 保留当前进程捕获的控制台原文，用于排查问题。长工具结果及最近的命令结果可以展开查看。

Web 与 TUI 可以同时显示模型消息，打开或关闭 TUI 不会使 Web 丢失模型输出。向上滚动时暂停跟随，点击新内容提示回到底部；Clear 只清空当前浏览器的当前视图，不删除公共日志或其他终端的内容。各视图独立限制记录数量和文本大小，缓冲淘汰、超长记录截断及服务重启都会明确提示。

这里展示框架已记录的交互和运行日志，不代表外部命令行后端的完整私有上下文。Multi 输出仅在启用日志参数时保存为按 Agent 分开的文本文件；实时事件不落盘，历史任务可查看已保存的文本日志。位置与保留边界见 [Global Agent](13_global_agent.md#消息与日志的本地保存)。Web 保留 Activity / System logs / Raw output 三个实时视图；Super/Sub TUI Console 只展示系统输出，不展示 HTTP。

升级后需要重启对应 UCAgent 进程并刷新页面。仅刷新页面不会让运行中的旧进程具备分类接口。

---

### 6.5 报告与波形同步

使用压缩工作区启动任务时，子 Agent 的 `master_api.sync_workspace.on_stage_complete` 和 `on_exit` 默认在阶段完成及退出时将工作区同步回 Master。默认规则保留单元测试结果目录（默认为 `ut_project/results/`）与 Picker 原生数据库，排除缓存等临时文件。依赖原运行路径的情形见 [VCS 查看指南](10_vcs.md)和 [UVS 配置](15_simulators.md#uvs)。

`master_api.sync_workspace.ignore_patterns` 在 Master 端用于打包下载，在子 Agent 端用于打包回传；两端各用自己的生效配置。自定义列表会完整替换默认列表；排除 DUT 数据库会影响子任务的覆盖率收集，排除结果目录会使 Master 端缺少报告及其引用的波形。修改配置后需重新加载相关服务/任务，已经被过滤的文件不会自动恢复。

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


### 历史分页与长期运行

任务页及等待队列按服务端游标分页，单页最多 100 条；队列顺序调整只作用于当前连续窗口。任务详情的 Executions / Subs 可分页查看旧执行或 Sub，并按完整执行身份打开详情。Agent Dashboard 的筛选和分页在服务端完成，后台刷新不再下载整个历史列表。管理记录使用 `.ucagent/master_db/management.sqlite3`，旧 JSON 管理目录需先停机显式导入，详见 [开发架构](../03_develop/12_multi_agent_architecture.md#历史存储与资源边界)。
