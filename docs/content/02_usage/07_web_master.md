
# Web Master 使用指南

在 Global Console 中用 `/agents` 列出任务。Shell 命令 `ucagent tasks --root DIR` 只列出基础操作。要确认能否续跑，执行 `ucagent resume TASK --root DIR --preview`。

CLI 和 Web 共用的目录规则见[任务工作区](15_workspaces.md)。

本文给出 UCAgent Web Master 的完整操作流：

1. 进入 Master 仪表盘查看任务和客户端状态
2. 在 Launch 选择 DUT 和 Single/Multi 模式，配置并启动任务
3. 在 **Tasks** 页面管理任务生命周期
4. 在 Agent 页面执行阶段批量操作与结果复盘

---

## 1. 功能概览

Web Master 不只是状态展示，而是完整的任务管理入口，核心能力包括：

1. Dashboard 分开展示受管任务和外部客户端，支持任务控制、筛选、排序、分页和外部注册清理
2. Launch 支持本地文件上传、服务器目录选择、工作流和运行参数配置
3. **Tasks** 支持筛选任务、查看日志、调整队列以及与 Dashboard 相同的任务操作
4. Agent：阶段快捷操作（HM/Skip/LFail/LPass）、阶段文件查看、Diff 对比
5. Web Terminal：在线终端访问（可与本地终端并行）

---

## 2. 快速开始

### 2.1 启动 Master

本地管理控制台连接工作区 Master，不创建 Agent、工作流或模型会话。用 `help` 查命令，`status` 查看监听和任务。`--default-backend` 只设置子任务的默认后端。`loop` 和 `chat` 在任务终端中执行。

在管理 TUI 中，输入 `q`、按 Ctrl+Q 或点击 **Close TUI** 返回管理 Console。Esc 留在根页，Ctrl+C 清空输入。Console 输入 `tui` 重开面板，输入 `q` 关闭本次管理进程并释放它发布的监听。退出时按管理根列出仍在执行的顶层任务。后台任务继续运行。关闭浏览器标签只断开该连接。`--ui none` 不读取本地输入。

```bash

# 源码仓库：默认持久工作区 ./workspace
make as_master

# 选择其他管理根

make as_master WORKSPACE=workspace_B

# 安装后的命令
ucagent master
```

启动后，终端会显示 UCAgent 标志和版本、工作区路径、已开启的服务地址和启动时间。用 `master ready at` 对应的地址打开 Web 页面。输入 `tui` 查看实时任务列表，输入 `q` 或按 Ctrl+Q 返回控制台。

默认访问地址：

```text
http://127.0.0.1:8800
```

默认监听 `127.0.0.1:8800`。`--listen 127.0.0.1:0` 由系统分配端口，固定端口被占用时启动失败。远程访问需明确指定监听地址，分别通过 `--password-file` 和 `--key-file` 设置面板密码与注册密钥，并限制文件读取权限。可选命令服务使用独立的 `--cmd-password-file`。

如需密码保护：

```bash
ucagent master --password-file ./master.password --key-file ./registration.key
```

该密码同时保护 HTTP 页面以及四个 task/agent 的终端和 Web Console WebSocket 代理（代理会先验证 Master 凭据，再使用子 Agent 凭据连接上游）。未设置密码时，页面和代理均不校验登录，切勿把无密码的 Master 暴露到不可信网络。如需为心跳注册设置密钥，在 Master 端加 `--key-file FILE`，各 Agent 启动时传入 `--connect-master HOST:PORT --connect-key-file FILE`。

Master 本身启动不需要模型地址、API Key 或模型名称；如果想通过 Launch 页面启动子 Agent，可在 Master 进程环境中预先配置好模型变量，供启动子 Agent 时继承。

如果 Master 和子 Agent 需要运行在 Docker Swarm 中，请先按 [Docker Swarm 部署](11_docker_swarm.md)准备好 2–3 节点集群，再在 manager 节点上执行 `make swarm_master`——该目标会启动 Master Web，并将 Launch 页默认模式设为 `docker_swarm`。

### 在同一工作区管理任务

在 **Launch → New Task** 选择 DUT 来源和应用工作流，填写模块名，选择 **Single** 或 **Multi**。Single 创建独立验证任务，Multi 创建 Super 并按工作流委派 Sub。每个新任务都会在 Master 管理根下分配独立目录。

CLI、Make、Web 和 Global 共享同根的 Master、准备队列和执行容量。首次本地提交会按需启动只监听回环地址的管理服务。`master` 在同一服务上开放独立认证的 Web 入口。关闭该入口或离开页面都不会停止已有任务。请在管理根使用 `master` 开放入口。已受管的工作流会拒绝在任务目录里用 `master_api_start` 再建管理服务。Global 编排会话从终端启动和接入。Web 可查看和管理它提交的工作流。文件来源只决定 Launch 的浏览范围。详见[任务工作区](15_workspaces.md)。

后台 Master 在队列、准备、执行、上传和待验收记录全部清空，且没有活动 Global 控制器或已开放的 Web 监听器后，默认空闲 60 秒退出。再次提交会重新发现或启动服务。根级容量和部署策略宜放在管理根的 `.ucagent/setting.yaml`。显式启动时若指定的管理配置与运行中的 Master 冲突，先等已有工作收尾，再按新的策略启动。

远端 Agent 可通过 `--connect-master` 发送心跳。仅注册心跳不会把远端目录变成本地任务。

### Single、Multi 与 Global 共用管理空间

同一管理根只有一个 Master 写入数据库。直接提交的 Single、Multi 和 Global 编排的任务共用任务列表、续跑、停止、CMD 控制和事件接口。Web 页面能看到相同任务。

- 新任务默认分配 `task-1` 等持久递增编号，已结束记录会保留。
- 原工作区 relaunch 会沿用原 `task_id/workspace_id` 并生成新的 `client_id`，准备日志与已验收产物保存在 `.ucagent/master_db/task_history/`（Global/Super/Sub 文本日志位置见[日志说明](13_global_agent.md#消息与日志的本地保存)）。

将项目设置写入管理根下的 `.ucagent/setting.yaml`，或在启动 Master 时用 `--override management.max_task_count=1` 设置并发上限。该值必须是正整数。监听和工作区同步参数放在 `services.master` 下。

`deployment.launch_mode` 可以是单个执行方式或按优先级排列的非空列表，例如 `[docker, process]`。Launch 默认选中列表中首个可用项。全部不可用时请先修复执行环境或调整配置。单次提交只选一个执行方式。未知配置字段、无效执行方式和错误类型会在 Master 启动时报告。

`deployment.default_env` 按列表顺序生效。单个名称（如 `TEAM_JOB`）表示必填，单键映射可指定标量默认值或引用环境变量（如 `$TEAM_JOB`）。引用可以使用列表中前面已赋的值。变量名限英文字母、数字和下划线，不能以数字开头。预览会遮蔽直接或间接引用的凭据。

`management.max_task_count` 限制根内同时运行的任务数。具名资源按同一根的容量分配，`max_parallel_supers` 只统计 Super。暂停后需等待仍在写入的执行收拢才能释放相应资源。编排规则见 [Global Agent](13_global_agent.md)。

在 Master Console 或 TUI 输入 `master_api_list --tasks` 查询任务摘要，用 `master_api_list --queue` 按队列顺序查看等待任务。加 `--after task-2` 可从该条记录后继续。默认的 `master_api_list` 仍列出已连接的实例。Dashboard 与 Tasks 共享任务来源、执行方式、工作流、资源、排队位置、准备进度和验收结果。只有 `evidence_status=accepted` 的成功执行可交付给下游。

在 Master Console 或 TUI 按任务编号操作。用 `pause_task task-2` 暂停，`continue_task task-2` 继续当前执行，`stop_tasks task-2` 停止并保留进度，`cancel_task task-2` 撤销排队。`stop_tasks` 不带编号时请求停止全部任务，包含排队和准备中的任务，并逐项报告结果。

永久删除前输入 `delete_task task-2`，核对目录后输入提示中带当前执行编号的完整命令。若任务已换为其他执行，确认会失败。命令行和 Make 用法见[工作区管理](15_workspaces.md)。

### 2.2 连接 Agent 到 Master

同一管理根下的任务已由本地 Master 管理。要额外向指定的 Master 上报心跳，在启动命令中加 `--connect-master`。以下示例从[单任务指南](../01_start/02_normal_mode.md)中的 `Adder/` 新建任务，任选一条。

```bash
ucagent run Adder --app toffee-ut --ui tui --connect-master 127.0.0.1:8800 --connect-key-file ./registration.key
```

未配置注册密钥时：

```bash
ucagent run Adder --app toffee-ut --ui tui --connect-master 127.0.0.1:8800
```

自行实现心跳客户端时，向 `POST /api/register` 提交带非空字符串 `id` 的 JSON 对象。`client_exit` 和 `force` 使用布尔值，`web_console` 和 `terminal_api` 使用服务对象。Master 根据任务绑定确定启动任务编号。请省略未上报的服务，未知顶层字段会导致整次注册失败。

### 2.3 单机容器启动

以下命令仅向本机发布管理端口。请分别持久化任务、执行记录和波形签名密钥。`--cmd-api` 开启 **Saved Workspaces**。

```bash
mkdir -p web_management
mkdir -p -m 700 web_executions
docker run --init -it --rm -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" -v "$PWD/web_executions:/root/.ucagent/executions" -v ucagent_web_waveform_keys:/root/.ucagent/waveform_keys ghcr.io/xs-mlvp/ucagent:latest ucagent master /workspaces --listen 0.0.0.0:8800 --cmd-api  # 在容器内启动 Master
```

示例按容器用户为 root 编写。使用 `--rm` 重建容器时，请沿用同一用户、挂载和容器内的绝对路径。

- `web_management/` 保存任务目录和管理数据库。
- `web_executions/` 挂载到 `~/.ucagent/executions/`，保存本机连接信息以及 Web Single 的阶段快照、事件和留存文件。缺少这个挂载时，任务列表仍可能可见，但历史事件和文件可能无法读取。
- 命名卷 `ucagent_web_waveform_keys` 保留 `~/.ucagent/waveform_keys/` 下的密钥，确保 **Wave** 可以重新打开已签名的波形链接。不同部署请使用各自的卷名。密钥和执行记录都应放在工作区外并限制访问。

浏览器访问 `http://127.0.0.1:8800`。容器内路径以 `/workspaces` 为准，可将已有 DUT 放入主机的挂载目录或通过 Launch 上传；容器内的模型客户端需要单独配置，不会自动复用主机上未挂载的登录状态。

如果子 Agent 使用 LangChain，先按[模型 API 配置](01_direct.md#1-配置模型)在当前主机导出模型变量，再用下面的命令替换上面的 `docker run`（`-e` 只写变量名，由 Docker 读取当前环境）：

```bash
docker run --init -it --rm -e OPENAI_API_BASE -e OPENAI_API_KEY -e OPENAI_MODEL -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" -v "$PWD/web_executions:/root/.ucagent/executions" -v ucagent_web_waveform_keys:/root/.ucagent/waveform_keys ghcr.io/xs-mlvp/ucagent:latest ucagent master /workspaces --listen 0.0.0.0:8800 --cmd-api --default-backend langchain  # 为子 Agent 传入 API 配置
```

也可自行创建 `~/.ucagent_docker_env`，填写以下占位值；与 shell 配置不同，此文件不写 `export`，注释必须独占一行：

```dotenv
OPENAI_MODEL=<model_name>
OPENAI_API_KEY=<your_key>
OPENAI_API_BASE=https://<provider>/v1
# 可按模型能力添加 OPENAI_CONTEXT_SIZE 和 OPENAI_OUTPUT_SIZE
```

```bash
docker run --init -it --rm --env-file "$HOME/.ucagent_docker_env" -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" -v "$PWD/web_executions:/root/.ucagent/executions" -v ucagent_web_waveform_keys:/root/.ucagent/waveform_keys ghcr.io/xs-mlvp/ucagent:latest ucagent master /workspaces --listen 0.0.0.0:8800 --cmd-api --default-backend langchain  # 从文件加载子 Agent 的 API 配置
```

`-e` 和 `--env-file` 二选一。妥善保管凭据文件，不提交到仓库。无法访问 `ghcr.io` 时，可尝试项目 Make 配置中使用的 `ghcr.nju.edu.cn/xs-mlvp/ucagent:latest`，以镜像站实际可用版本为准。多机部署见 [Docker Swarm 部署](11_docker_swarm.md)。

---

## 3. Dashboard（总览页）

### 3.1 常用操作

首页按任务编号展示当前执行。CLI 和 Web 提交的任务从排队起即可查看。独立注册的外部客户端单独列出。

1. 点击 **Task ID** 查看任务详情和历史执行。
2. 默认的 **Managed tasks** 显示排队、准备、执行、暂停和结束状态。任务不依赖心跳注册。已有注册时点 **Connection** 查看连接详情。
3. 按任务编号、DUT、工作流、客户端 ID、主机或任务描述搜索，再按最近活跃时间等字段排序和翻页。
4. 切换到 **External clients** 查看在线状态。**Show self** 显示 Master。**Show remove** 显示在线客户端的 **Unregister** 和离线记录的 **Remove client**，可勾选多条外部注册批量移除。移除只影响注册。
5. **Managed tasks** 与 **Tasks** 共用 [任务操作](#task-actions)。勾选 **Show delete** 显示适用的 **Stop**、**Cancel** 和 **Delete Task**。

Master 先搜索和筛选状态，再对结果分页。找不到任务时，先清除筛选，确认 Master 使用的是原来的管理根。

重启 Master 时沿用原来的 `WORKSPACE`，打开本次启动打印的地址。**Task status** 显示任务的主要状态，把鼠标停在状态上可查看进程状态。例如任务已暂停时，进程仍可处于 `running`。

- **Running** 时，等 CMD 服务就绪后，点击 **Open** 连接当前执行。
- **Stopped** 或 **Failed** 时，点击 **Open** 查看已保存的阶段和文件，任务仍保持停止。**Saved Workspaces** 汇总管理根下已准备好且有进度文件的直属任务目录。两个入口都需要 Master 自身的 CMD 服务，`make as_master` 已启用，直接运行时加 `--cmd-api`。
- 点击 **Task ID** 后，可用 **Resume task in Launch** 或 **Retry preparation in Launch** 打开[已有任务](#existing-task)。从 **Saved progress** 或 **Saved Workspaces → Open** 进入时，可勾选一个阶段，再点 **Open in Launch**。这些入口只预填目标。只查结果时点击 **View execution**。

查看当前工具活动时，请通过 **Open** 连接运行中的任务。Master 保存的展示快照在心跳时更新，可能落后于实时状态。任务配置中的 `services.master.display_snapshot_interval` 控制定期检查的间隔，单位为秒，必须是正整数，默认值为 `30`。阶段、Sub 状态、工具调用次数或活跃标记发生变化时，下一次心跳会提前检查。任务退出时还会保存最终快照。

在同一浏览器中打开另一个 Dashboard 标签页时，旧标签页会显示 **Dashboard opened in another tab**，停止访问 Master，并取消仍在等待的请求。点击 **Reactivate this tab** 会重新加载当前页并恢复刷新。

列表和 Detail 中的进度条按已完成及跳过的阶段数计算，分别显示 completed 和 skipped 数量；开始最后一个阶段不会自动显示满条。缺少阶段状态的记录显示完成情况不可用，不根据当前阶段序号猜测完成数量。

### 3.2 离线清理策略

只有当前活动的 Dashboard 切换到 **External clients** 并勾选 **Auto-delete offline** 后才检查离线注册。**Settings** 中的默认检查间隔是 30 秒，离线阈值为 60 分钟。设置保存在当前浏览器中。

只检查当前页筛选后可见的注册记录，跳过 Master 自身。搜索、翻页、关闭 **Show offline** 都会改变清理范围。关闭活动页后清理停止。清理只移除注册记录，任务、执行历史和工作区仍然保留。

---

## 4. Launch（启动任务）

Web 页面统一在 Launch 确认新建、续跑和重试准备。打开页面、刷新或切换选项都不会启动任务。运行中的暂停、继续、审核、追加额度和结束验收仍在 Agent 页操作。已提交的队列由 Master 自动派发。

### 续跑任务 {#existing-task}

1. 在 **Resume Task** 选择任务，或输入任务编号后点击 **Review current task**。核对 DUT、工作流、执行方式、目录、上一次执行编号和已存进度。若有阻塞提示，先按提示处理。要换 DUT、来源或工作流，请选择 **New Task**。
2. 已停止或执行失败的任务，点击 **Resume Task** 续跑。留空沿用已存设置和进度。Single 可覆盖 **Backend** 和 **Configuration file**。已完成的 Single 直接恢复时不会重做已完成的工作。
3. Super 仍存活时用 **Continue**。进程退出后，可展开 **Launch options** 修改本次参数，留空继承上次有效设置。**Reload last config** 与 **Configuration file** 二选一，服务器上的相对路径从任务目录解析。点击 **Preview** 核对结果，或用 **Restore inherited settings** 清除本次参数。详见[重启规则](00_lifecycle.md#super-resume)。
4. **Stage index** 从 0 开始，确认后重置该阶段和后续进度。已完成的 Super 必须指定阶段，未完成时可留空，或选择当前阶段及先前已通过且未跳过的阶段。**Instruction** 是本次可选指导。
5. 准备失败时，检查准备日志并排除原因，再点击 **Retry preparation**。确认后 Master 会归档失败目录并使用原输入重新准备。准备成功后自动进入执行队列。
6. 回执保留任务编号，给出新的执行编号。点击 **Open task** 查看这次执行。若别处已启动新执行，旧链接和提交会提示冲突。点击 **Review current task** 重新核对，系统不会自动重发。若只丢失回执，在同一标签页保持参数不变再次提交，Master 用同一提交标识核对结果。

### 4.1 新建任务

1. 在 **Workflow** 中选择 **Application / Workflow** 和 **Single** 或 **Multi**。Multi 需选择配置档。按需填写准备参数和前序产物。展开 **Launch preview** 查看来源要求、生效配置和来源摘要。
2. 在 **Source files** 打开 DUT 目录，勾选文件并核对角色。首次勾选时，当前目录成为 DUT 来源。跨子目录选择时，先在共同父目录打开表头右侧的 **Directory actions → Select DUT Directory**。重新指定 DUT 目录会清空已有选择。切换工作流会重置专用参数和前序输入，请重新核对角色。
3. 在右侧 **Launch Settings** 核对任务名、DUT 名、后端、启动方式、配置文件和输出目录。窄屏上这组设置位于文件列表下方。其余设置默认折叠，按需展开 **Agent & execution**、**Services & logging** 或 **Advanced options**。
4. 展开 **Environment variables** 编辑、添加或删除环境变量。初始显示三行，可调整数量或展开全部。继承的密钥保持遮蔽，只有显式编辑的值才会作为覆盖提交。缺少必填环境变量时无法启动。
5. 核对 **Launch preview**，点击一次 **Launch Task**。提交期间按钮显示 **Launching…** 并禁用。收到回执后，页面切换到只读的提交信息和 **Task details**。展开 **Task receipt** 核对任务编号和执行编号。点击 **Open Task** 打开该次执行。需要新建时，点击 **Create another task** 返回表单。已有回执但执行失败的任务请从 **Resume Task** 重试。

#### 浏览和选择文件

默认来源是安装源码旁的 `examples/`。也可通过 `management.file_browser_roots` 配置其他目录。若这些目录都不存在，浏览器会显示 Master 工作区。点击 **Add path**，输入服务器目录并按回车，即可在当前 Master 进程中使用该目录。

- 展开 **Folders** 浏览同级目录，点击路径中的目录名返回上级。按 `/` 聚焦搜索框。表头复选框只操作当前可见的文件，不会递归选择子目录。
- 点击 **Selected** 查看该 DUT 下的全部已选文件。点击行尾的 **···** 可用 **Open folder** 定位文件，或用 **Remove** 取消选择。**Clear selection** 取消全部选择，保留 DUT 目录。这些操作都不会删除源文件。
- 启动时仅复制勾选的文件，保留它们在 DUT 来源目录下的相对路径，准备结果写入新任务目录。

按所选工作流的要求标记文件。

- `toffee-ut:ut` 需要一份 **Main RTL** 和一份 **Verification Needs**。主文件和 **Extra RTL** 组成 `ut_rtl_dirs`，需求文件和 **Spec** 组成 `ut_documents`。**Other Source** 只复制，不参与自动盘点。启动时不展开 `.f` 列表，请逐个选择实际源码。
- ToffeeUT 将原始输入放到 `<DUT>/` 下，已有工程保留原目录结构。显式文件列表须使用复制后的工作区相对路径，`runtime_options.ut_native_build_recipe.source_file` 须指向选中的主文件。预览和提交时，会根据实际将复制的文件核对显式配置的文件和目录。
- `formal:formal` 只要求 **Main RTL**。`toffee-ut:bug_review` 需要 `prepare-review` 生成的完整交接目录。`review`、`adopt` 和 `fix` 请在已有工程上使用 CLI 启动。
- DesignWithPPA 将 `README.md` 标为 **Case README**，将规格 Markdown 标为 **Specification**。`unit-design-tdd` 至少需要一份规格。与 README 同级的规格会放入案例的 `spec/`，已有的 `spec/` 层次保持原样。两个文件映射到同一路径时，请只选一个。`repo-module-tdd` 还需要通过 `design_with_ppa.repo.source_path` 指定 Git 仓库。
- `rtl2spec:generic-design-document` 需要目标模块和依赖文件。**Output Directory** 留空时，默认使用 `output`。未完成的任务可以沿用首次解析的目录续跑，已有证据须通过校验。`-fmagent` 变体还需启用 `fmagent.enabled`，准备可用的 FM-Agent 或复用输入。该变体要求空输出目录，结束后可查看历史，重新执行请创建新任务。
- `act4:xiangshan-v3-handoff` 使用应用要求的资源配置。只选择已准备好的交接文件，按需设置 **Config Path**。

通过文件标签创建的 ToffeeUT 和 Formal 任务需要保留 `.ucagent/` 中的输入清单。清单丢失时，请恢复原始清单或新建任务，避免续跑时改用其他文件。

**Upload files** 按文件名暂存本地文件。若输入依赖目录结构或有同名文件，请从服务器目录选择。每次上传只允许一个任务成功领取。准备失败时保留来源供 **Retry preparation** 使用，准备成功或显式删除记录后清理。另一个任务需要重新上传。正常关闭 Master 时会清理尚未领取的上传。

#### 启动清单和任务配置

- **Apply YAML** 读取启动清单，用清单中的文件和角色替换当前选择，并填入启动参数。未勾选时直接点击该行的 **Apply YAML**，已勾选时从行尾的 **···** 中选择。文件引用（含 `config`）相对清单所在目录解析，必须留在浏览根内。切换清单时，上份清单独有的字段恢复到导入前的值，导入后手动修改的值会保留。
- 行尾 **··· → Use as Config** 将 DUT 内的 YAML 文件标为 **Config**，并在 **Config Path** 中填入相对路径。任务使用工作流准备好的副本。清单可指定该配置中声明的后端。请等预览更新后再提交。

来源内的配置通过 `include`、`ref` 或 `expand` 使用相对路径时，请将直接和间接引用的片段都标为 **Config**，或列在启动清单的 `files.config` 中。漏选会阻止预览和提交。

例如，将 `examples/Adder/` 中的 `Adder.v` 和 `README.md` 复制到一个新的服务器目录，通过 **Add path** 打开该目录。在其中创建 `defaults.yaml`，写入 `seed: 42`。在同目录的 `knobs.yaml` 中写入 `runtime_options: {ut_run_seed: "$(ref: defaults.yaml::seed)"}`。将以下内容保存为同目录的 `launch.yaml`，点击该行的 **Apply YAML**。

```yaml
workflow: toffee-ut:ut
agent_mode: single
dut: Adder
config: knobs.yaml
files:
  main_rtl: Adder.v
  requirement: README.md
  config: [defaults.yaml]
```

只验证 Single 启动和历史时，在 **Agent & execution → Current Agent model** 选择 **Disabled**，将同组的 **Loop** 与 **Exit On Completion** 设为 **Off**，再到 **Services & logging** 关闭 **Tui** 和 **Mcp Server**。点击 **Launch Task**。在任务目录的 `.ucagent/runtime_config.json` 中核对 `runtime_options.ut_run_seed` 为 `42`，`runtime_options.agent_model_enabled` 为 `false`。

#### 提交、刷新和再次新建

- **Task details** 显示本次提交的状态。任务可能还在排队、准备或等待输入。执行成功且证据通过验收后才显示 **Verified**。**Execution progress** 可跟踪多次执行，包括批量和续跑。**Dismiss** 清除本标签页的跟踪列表，保留当前详情，不会取消任务。
- 未收到回执时，在原标签页保持表单不变，点击 **Retry submission** 核对同一提交。若已刷新或修改输入，请先到 **Tasks** 核对是否已受理。
- 刷新后，页面按管理根、任务编号和执行编号重新查询已确认的记录。任务已续跑时，原回执的 **Open Task** 指向原执行的历史。页面的跟踪记录只保存管理根、任务编号和执行编号，不保存表单内容或待确认的提交标识。
- 直接点击 **Create another task** 会清空任务名，保留可复用的服务器文件选择和设置。上传的输入需重新上传。若已刷新页面，新建时从初始表单开始。

#### 配置继承

**Config Path** 标有 **Default** 时，使用 Master 解析的配置。管理根内的文件显示相对路径，悬停可查看完整路径。手动输入的相对路径从 DUT 目录解析，即使文字相同也可能指向另一份文件。例如，默认的 `config.yaml` 可以是管理根下的文件，手动输入 `config.yaml` 则必须在 DUT 中选中该文件并标为 **Config**。

默认配置按工作流的 `management.target_configs`、所选配置档、`management.task_config`、Master 启动时绑定的项目文件依次选取首个声明。选中的文件不存在会报错。配置中的相对路径以声明文件所在目录为准。手工指定外部配置时使用绝对路径，该配置及其本地引用须位于所选浏览根内。标记为 **Other Source** 的 `config.yaml` 仅作为输入数据。

**Backend** 列表随模式、工作流、Multi 配置档和 **Config Path** 更新。仍可用的选项会保留。未覆盖后端时，预览和提交也会检查配置中的默认后端。后端不可用时，请选择有效后端或更正配置。

#### 批量提交

启用 **Batch** 后，从服务器文件浏览器勾选 YAML 启动清单并点击 **Add YAML Tasks**。**Launch Batch** 按队列顺序提交，复用当前模式、工作流、配置路径、输出、执行参数和环境设置。每项独立使用自己的来源和任务名。YAML 中的 `backend` 等启动字段优先于表单默认值。解析或提交失败的条目显示错误，其他条目继续。如果解析失败或 Master 明确拒绝了表单，修正原文件后再次点击 **Launch Batch**，页面会重读对应 YAML。若连接中断、受理结果未知，页面会先按该项首次提交的参数和标识找回回执，期间对 YAML 或共享参数的修改不会应用到该项。每项回执都会显示任务编号、执行编号和任务页链接。已收到回执的条目会跳过，包括已经受理但执行失败的任务。要重试这类任务，请打开任务页并进入 **Resume Task**。**Clear Batch** 仅清空页面队列，可在下一批复用相同路径，已提交的任务仍保留在 Master 中。

清单中用 `dut` 指定模块名，用 `task_name` 指定可选的任务名。每份 YAML 可指定 `workflow`、`agent_mode`（`single` 或 `multi`）、`launch_profile`（Multi）、`workflow_settings`、`preparation` 和 `inputs`。`files` 按所选工作流的角色填写。混合批次中，切换工作流的条目只使用该条目自己的工作流参数、准备参数和前序产物。

### 4.2 参数与执行

标有 **Default** 的字段显示解析出的值，未编辑时继续继承配置。对于支持继承的下拉框，选择标有 **Default** 的第一项可恢复默认值。清空 **Config Path** 或 **Output Directory** 后移开焦点可恢复默认值。点击 **Reset** 清空任务名并重置启动设置、工作流参数、前序输入和环境变量修改，保留工作流和已选文件。

`management.web` 设置界面与服务，`management.task_defaults` 设置受管任务默认值。Backend 和 Use Skill 默认沿用工作流及任务配置。管理员可以显式设置默认值，提交者也可以在表单中指定。命令预览复用执行器的命令构建逻辑，任务路径、客户端标识和服务端口在启动前显示占位值。预览不分配任务编号或创建任务目录，凭据会被遮蔽。

- 显式设置 `mcp_server=false` 会关闭 MCP，即使 `management.web.services.mcp.mode` 为 `restricted`。开启 MCP 时，`mcp_server_no_file_tools` 决定是否禁用文件工具。服务的监听地址和端口沿用 `management.web.services.mcp` 中的配置。
- 启用 `management.web.services.web_console.enabled` 时使用浏览器控制台。选择 `management.web.ui.mode=web` 也会启用该服务，与显式关闭服务的配置冲突。
- 在 `management.web.logging` 中设置 `enabled`，可用 `file` 和 `message_file` 分别指定两个不同的文件名，不含目录。Single 写入编号任务的 `log/`，Super 每次执行写入独立的 `log/<task-id>/<client-id>/`。显式关闭日志会同时停用继承的文件路径。同一次请求中不要同时关闭日志和指定文件名。

| 控件 | 用法 |
| --- | --- |
| **Launch preview** | 显示所选执行方式是否可用及原因。`launch_mode` 的可选值为 `process`、`docker`、`docker_swarm`、`k8s`。Multi 只使用 `process`。 |
| **Workspace Base** | 指定压缩包解压位置。Web Launch 直接准备编号任务，修改此值不会改变管理根。 |
| **Master Override** | 为 Single 添加额外的心跳接收方 `host:port [access_key]`。当前 Master 仍负责调度和验收。Multi 在表单中没有此选项。 |
| **Web Terminal** 和 **Web Console** | 保留默认值可沿用服务配置，选 **On** 可填写监听地址，选 **Off** 关闭对应服务。 |
| **Stage index**（恢复任务） | 从 0 开始计数。通常留空，回退对已保存进度的影响见[第 4 节（恢复任务）](#existing-task)。 |
| **Extra Args** | 每行一个参数，选项和值分行填写。可补充日志、随机种子和参考文件等任务参数，例如 `--log`。应用、配置、执行模式、历史、服务与身份由专用字段和任务策略决定。管理命令需在终端单独执行。 |

简单的准备参数和前序产物在 **Workflow** 中填写。每项前序产物引用需要 `task_id`、`client_id` 和 `path`，必须来自已验收的执行。**Advanced options** 可设置工作流配置和复杂的准备参数（JSON 对象）。

Single 使用已配置的进程或容器执行器，容器节点必须以相同绝对路径挂载任务目录。Master 会将外部任务配置及其本地 YAML 依赖逐个只读挂载，执行节点需要能访问这些文件。通过 `deployment.default_env` 声明要传给容器的环境变量，发行配置已包含 `UC_ENV_CMD_BACKEND_EX_ARGS` 及其 `_N`、`_C` 变体。容器需要能访问上报地址，请保持对应的 Master 网络监听器可用直至执行结束。Multi 在本机运行 Super，使用 `management.profiles`、`management.max_parallel_supers` 和 `management.resources` 中的命名资源容量。预览和提交都会检查准备参数。Web Multi 恢复执行时会核对首次调度时的业务配置。若已修改，请恢复原配置或新建任务。

### 4.3 并行任务上限与等待队列

`management.max_task_count` 控制 Master 同时执行的最大任务数，默认 100：

1. 达到上限后再启动的任务进入 waiting 状态，不占用执行额度
2. 有任务结束释放额度后，等待任务按启动顺序自动启动
3. 首页显示等待中的任务。在 Tasks 页，等待任务单独列在 Launch Queue 面板中，主任务列表不重复显示
4. Launch Queue 面板支持拖拽或 ▲▼ 按钮调整等待任务的启动顺序，重新提交的任务排在队尾
5. **Managed tasks** 的 **Waiting** 统计排队任务数。在线和离线计数仅在 **External clients** 中显示
6. Tasks 页摘要栏常驻显示当前最大并发数（`management.max_task_count`）
7. 在 **Dashboard** 或 **Tasks** 勾选 **Show delete** 后点击 **Cancel**。撤销会移除该次排队和未用于准备的上传来源，已完成准备的新任务转为已停止，可续跑或永久删除。撤销排队中的续跑会恢复前一次执行，未启动的参数不会带入下次续跑。

### 4.4 Launch API

内置页面统一在 Launch 提交，已授权的脚本仍可调用管理接口。`GET /api/task/{task_id}` 的 `actions.launch` 给出可用的预填链接。`GET /api/relaunch/status` 查询目标与阻塞原因。对已有执行，向 `POST /api/relaunch` 提交 `task_id`、`expected_client_id` 和本次 `submission_key`。准备重试另传 `retry_preparation=true`。遇到 HTTP 409 时重新读取并核对执行编号。

Super 的预览与提交使用相同的参数校验。调用 `POST /api/relaunch/preview` 时传入任务编号、当前执行编号和本次要改的选项。省略的选项继承上次有效设置。已完成的任务须指定从 0 开始的 `force_stage_index`。可调配置可在 `override` 中使用点路径或嵌套对象。准备重试只提交目标、提交标识和重试标志。单独切换离线进度的 `DELETE /api/relaunch/ucagent-info` 仅适用于 Single。

Launch 页面为每个任务分配独立的提交标识，批量提交时每一项也各有标识。用原标识和原表单重试时，即使上传文件已被取走，Master 也会返回原提交的回执。若任务已续跑，新建表单的原回执仍指向首次执行。选择 **Create another task** 后，下次提交使用新标识。

API 调用方可以在 `POST /api/launch/start` 表单中传入 `submission_key`，值为 32 个小写十六进制字符。重试时保留同一标识和全部原始表单值。同一标识配合不同字段会被拒绝。省略该字段时，每次调用均视为新请求。预览和后端查询不使用该字段。执行角色明确时，任务摘要和详情会返回 `agent_mode`，取值为 `single` 或 `multi`。通过 Launch 新建的任务以 `submission_source=web` 标明来源。人工启动 Multi 不会创建 Global 会话。

在 YAML 清单中使用 `dut` 指定模块，`files` 按角色列出相对路径或路径列表。API 使用 `dut_name`，文件角色用工作流返回的 ID。例如 ToffeeUT 的 `files.main_rtl` 对应 API 中的 `main_verilog`。

1. 用 `GET /api/launch/workflows` 查询工作流。用 `GET /api/launch/file-roots` 和 `GET /api/launch/files` 浏览文件，`POST /api/launch/file-roots` 添加来源，或用 `POST /api/launch/upload` 上传。`POST /api/launch/apply-yaml` 解析清单。
2. `GET /api/launch/config` 返回初始 Single 选择的后端列表和解析出的 `defaults`。其他选择可将 `agent_mode`、`workflow` 和 Multi 使用的 `launch_profile` 以 JSON 发送到 `POST /api/launch/backends`，获取对应的后端列表和 `defaults`。配置引用 `{DUT}` 或 `{OUT}` 时，请传入与预览一致的 `dut_name` 和 `output`。指定 `config` 时同时传入与预览相同的来源和文件字段。
3. `POST /api/launch/preview` 接收 JSON。`source_files` 是相对路径数组，`source_categories` 是路径到角色 ID 的映射。`launch_options`、`env`、`workflow_settings`、`preparation` 和 `inputs` 均为对象。`POST /api/launch/start` 接收表单，数组和对象须编码为 JSON 字符串。预览和后端查询也可直接复用这些表单字段。
4. 用 `GET /api/dashboard`、`GET /api/tasks` 和 `GET /api/task/{task_id}` 查看任务。详情的 `actions` 列出当前可用操作和阻塞原因。对 Web 新建的任务，`GET /api/task/{task_id}?include_logs=false&include_launch=true` 还会返回 `launch_summary`，其中包含提交时的文件名、相对路径、角色、大小、配置路径、输出目录和后端。摘要不含环境变量或原始请求。用 `GET /api/task/{task_id}/history` 列出历史，`GET /api/task/{task_id}/execution/{client_id}` 查看一次执行。
5. 用 `GET /api/task/{task_id}/events?client_id={client_id}` 读取该次事件。用 `GET /api/task/{task_id}/execution/{client_id}/file?path=...` 读取 `saved_files` 中的文件，路径须做 URL 编码。向 `POST /api/history/viewer?task={task_id}&client={client_id}` 发送请求，打开返回的 `url`。

服务器来源使用 `source_root` 指定浏览根 ID，`source_path` 指定根下相对目录。上传时使用响应中的 `root.id` 和 `upload_id`，并将 `source_path` 置空。一次上传只能成功领取一次。停止和续跑已有执行时传入该次的 `client_id` 作为 `expected_client_id`。遇到 HTTP 409，请重新查询并核对执行身份。

在仓库根目录使用安装了 `httpx` 的 Python 运行下例。假设本机 Master 使用默认端口且未设置密码。示例上传 Adder，禁用主模型后启动，停止后续跑并再次停止。两次输出的任务编号相同，历史记录从一个执行 ID 增至两个。

```python
import json
import time
from pathlib import Path

import httpx


def request(method, path, **kwargs):
    """Return one successful Master response."""
    response = client.request(method, path, **kwargs)
    response.raise_for_status()
    return response.json()


def wait_for(action, client_id):
    """Wait for an action on the intended execution only."""
    for _ in range(120):
        task = request("GET", task_path)["task"]
        if task["client_id"] != client_id or task["process_status"] == "failed":
            raise RuntimeError((task["task_id"], task["process_status"], task["client_id"]))
        if task["actions"].get(action):
            return
        time.sleep(1)
    raise TimeoutError((task_path, action))


with httpx.Client(base_url="http://127.0.0.1:8800", timeout=30, trust_env=False) as client:
    roles = {"Adder.v": "main_verilog", "README.md": "requirement"}
    files = [("files", (name, Path("examples/Adder", name).read_bytes())) for name in roles]
    upload = request("POST", "/api/launch/upload", files=files)
    fields = {
        "agent_mode": "single", "workflow": "toffee-ut:ut",
        "workflow_settings": {"runtime_options.agent_model_enabled": False},
        "dut_name": "Adder", "source_root": upload["root"]["id"], "source_path": "",
        "upload_id": upload["upload_id"], "source_files": list(roles), "source_categories": roles,
        "launch_options": {"mcp_server": False, "loop": False, "tui": False, "exit_on_completion": False},
    }
    print(request("POST", "/api/launch/preview", json=fields)["command"])
    form = {k: v if isinstance(v, str) else json.dumps(v) for k, v in fields.items()}
    task = request("POST", "/api/launch/start", data=form)["task"]
    task_path = "/api/task/" + task["task_id"]
    for attempt in range(2):
        cid = task["client_id"]
        wait_for("connect", cid)
        request("POST", task_path + "/stop", json={"expected_client_id": cid})
        wait_for("resume", cid)
        history = request("GET", task_path + "/history")["history"]
        print(task_path, [run["client_id"] for run in history])
        if attempt == 0:
            task = request("POST", "/api/relaunch", json={
                "task_id": task["task_id"], "expected_client_id": cid,
            })["task"]
```

## 5. Tasks（托管任务页）

### 5.1 任务操作 {#task-actions}

1. 按状态、关键字、DUT 过滤（waiting 任务仅在 Launch Queue 面板显示，见 4.3）
2. 分页查看任务
3. 查看任务详情（命令、当前执行、PID）
4. 查看 stdout/stderr 日志
5. **Pause** 请求在安全边界暂停。**Continue** 在当前进程中运行模型循环。已退出的任务需从 **Launch → Resume Task** 启动新执行。
6. 在 Launch Queue 面板调整等待任务的启动顺序并撤销等待任务（见 4.3）

勾选 **Show delete** 后，Dashboard 和 Tasks 根据当前任务状态提供以下操作。

| 操作 | 适用范围与结果 |
| --- | --- |
| **Cancel** | 仅撤销仍在排队的提交。已开始准备时需使用 **Stop**。 |
| **Stop** | 结束本次执行，保留条目、文件与历史。Master 先请求正常关闭，受理后等待最多 30 秒完成清理。命令服务不可用或拒绝请求时可终止执行进程。 |
| **Delete Task** | 仅用于已停止或失败且完成收尾的任务。确认后永久删除任务条目、工作区、结果、所有执行的历史与日志及关联注册，并释放任务名。保留外部 DUT 原件。要重试准备，请保留任务并选择 **Retry preparation**。 |

在另一个页面恢复执行、仍有写入进程或其他任务仍依赖此目录时，删除会被拒绝。清理中途失败时，检查提示并重试 **Delete Task**。处于 `deleting` 的任务不能续跑。

脚本用 `GET /api/dashboard?scope=tasks` 查询任务，`scope=clients` 查询独立注册。`POST /api/task/{task_id}/stop`、`POST /api/task/{task_id}/cancel` 和 `POST /api/relaunch` 的 JSON 请求体必须携带 `expected_client_id`。永久删除使用 `DELETE /api/task/{task_id}?expected_client_id=执行编号&permanent=true`。遇到冲突先刷新并核对执行编号。不同管理根的同号任务由各自的 Master 管理。

### 5.2 典型排障路径

1. 任务卡在 starting：先看 command 与环境变量展开结果
2. 任务显示 failed 时，先核对执行编号，查看 `failure.phase`、`failure.message` 和 `failure.next_action`。`evidence_error` 单独记录回执或验收问题。若缺少回执，先处理启动或执行失败的原因。
3. Agent 未注册：检查 --connect-master 地址、key、网络连通性
4. 任务一直 waiting：并行任务已达到 `management.max_task_count` 上限，详情页可见队列位置，等待自动启动或撤销任务

若启动报 `HTTP listeners failed to start`，错误信息会标明服务名称及冲突的 TCP 地址或 Unix socket 路径。默认自动生成的 socket 路径遇到占用时会改用唯一名称，并通过服务状态和心跳公布实际路径；显式指定的 `--sock` 路径冲突仍会报错，已有路径不会被自动删除。

### 5.3 历史分页与长期运行

任务页及等待队列采用服务端游标分页，每页最多 100 条（调整队列顺序只作用于当前连续窗口）。任务详情中的 Executions / Subs 支持分页回看历史执行与 Sub，并可按完整执行 ID 打开对应详情。

运行时点击任务行的 **CMD** 或详情中的  **Connect to execution** 打开当前执行的控制台。Single 正常停止后，点击 **View execution** 查看该次保存的阶段、事件和留存文件。首次停止后 **Executions** 有一条记录，续跑并再次停止后有两条，按 `client_id` 区分。续跑后原执行的实时链接会返回 409，请从任务详情重新连接。

管理记录保存在 `.ucagent/master_db/management.sqlite3`。管理根的选择与复用见[任务工作区](15_workspaces.md)。

### 5.4 慢请求排查

Master 分别记录等锁时间和持锁时间。对照 `master.launch.wait`、`records.writer.wait` 与 `SQLite transaction` 中的 `sql_ms` 和 `commit_ms`，可以区分调度等待、写入排队、SQL 执行和提交调用耗时。提交耗时包括 SQLite 在提交时触发的其他工作。通过 `Master HTTP` 定位慢请求路由，查看 `Master event loop` 判断监听线程是否延迟。重复告警会限频，判断磁盘负载是否导致超时还需对照同一时段的主机存储指标。

Web Console 默认在内存保留最近 1 MiB 终端原始字节。异常退出时从最后 256 KiB 中回放最多 100 行，父进程退出后缓冲区释放。显式指定捕获路径时实时追加完整输出，保留文件原有内容。运行时消息与控制台历史各自遵循独立的留存策略。

---

## 6. Agent 页面高级操作

左侧依次显示阶段信息、工具调用次数和 Agent Status。三块区域独立滚动，拖动它们之间的横向分隔栏可以调整高度；高度比例会自动保存，Reset UI 可恢复默认布局。Agent Status 按可用宽度在同一行排列多项信息。

当 Agent 提示 **Stages complete · awaiting finalization** 时，可以先查看结果，再点击 **Finish & verify** 并确认关闭本次执行。返回 Tasks 查看 Master 的验收结果。退出策略见[运行控制](10_runtime_control.md)。

### 6.1 阶段快捷控制

阶段列表和 Master Detail 用绿色表示完成、红色表示当前阶段、黄色表示跳过，并附状态文字、阶段序号、失败次数和耗时。完成工作区使用相同的展示规则。

运行中的 Agent 在当前阶段和可编辑阶段显示 **HM**，用于切换人工检查。**Skip** 只在允许更改跳过状态的阶段显示。只读历史和已保存的工作区不提供这些开关。

**LF** 和 **LP** 分别控制失败建议与通过评审。两项功能默认关闭，只有先按 [LLM Check](06_llm_check.md) 启用相应功能，页面才会显示对应的单阶段和批量按钮。

### 6.2 阶段批量控制

勾选可编辑阶段后，使用 **HM On/Off**、**Skip/Unskip**、**LFail On/Off** 或 **LPass On/Off**。查看已保存的工作区时，勾选阶段用于指定续跑起点。

执行实例或阶段版本变化时，页面会清空勾选。请核对新列表后重新选择。被拒绝的修改不会自动重试。请求字段见[运行控制](10_runtime_control.md)。

### 6.3 阶段产物复盘

从 **Saved Workspaces** 选择任务后，文件管理器显示该工作区当前的文件。点击 **View** 在弹窗中阅读，或用 **Open in browser** 打开独立预览。Markdown 的相对链接和图片会沿用选中的工作区。点击支持的波形文件旁的 **Wave** 打开查看器。详见[文件预览](10_runtime_control.md)。

- **Show Files** 默认开启。**Max files** 默认每组显示 10 个文件。
- **Current Content** 默认关闭，查看阶段保存的版本。开启后读取工作区当前内容，后续修改也会显示。复盘某次执行时，请在 **View execution** 核对执行 ID 和该次留存的文件。
- **Show Git Diff** 默认关闭。开启后显示工作区已修改和未跟踪的文件，浏览器会记住选择。
- 文件管理器可下载 **Workspace**。对可写工作区，可用 **New File**、**Upload**、**Rename** 和 **Edit** 管理文件。勾选 **Show delete** 后显示删除操作。

文件查看窗口默认占屏幕宽度约 92%、高度约 88%，打开后即可用滚轮阅读；标题和底部按钮保持固定。边缘拖动仍可调整大小并记忆布局；标题栏的 Reset size 可单独恢复文件窗口的默认大小及居中位置。

Master 的 `/view/` 打开管理根。先选择完整任务目录名，再进入已生成的结果目录，例如 `/view/task-1@Adder@toffee-ut@ut/ut_project/results`。把示例中的目录名替换为实际名称。当前任务的 CMD 代理以该任务工作区为根，可在代理地址后直接追加 `/view/ut_project/results`。点击文件名即可预览。Master 私有数据库目录仅供服务端使用。

独立目录页和文件预览沿用 Master 在当前浏览器中保存的主题。可在页头选择 **Dark**、**Light** 或 **Graphite**，同一 Master 地址下已打开的页面也会同步更新。

### 6.4 Message 与 Console

从 **Tasks** 打开运行中的 Single 或 Super。通过 **Agents** 查看下级任务，选择 Sub 时核对所属执行和尝试次数。

Single、Super、Sub 共用阶段、工具、统计、文件与输出区布局。右下角共用一个输出面板，默认选中 **Message**，展示用户输入、模型回复、已公开的推理和工具调用与结果。**Console** 显示阶段和服务诊断、标准输出与错误、命令及执行结果。HTTP 访问记录和重复的终端回显不进入这两个视图。各视图独立保留游标、未读数、滚动位置和草稿，**Clear** 只清空当前标签页选中的视图。多个仪表盘可以和 TUI 同时打开。

需要人工介入时，两个切换按钮上方显示 **Details** 和当前问题允许的操作。查看详情不会修改任务。回复、追加额度、审核和恢复需要在弹窗中确认。问题或阶段版本已变化时，刷新后再操作。Sub 的补充指令交给父 Super。共享目录的 Sub 直接修改 Super 工作区，独立目录的 Sub 使用本次尝试的专属目录。文件操作和 Xpra 都使用选中对象的工作区。

**History** 读取冻结的快照与保留的输出。缺失内容会显示不可用，变更文件名本身不代表已保存副本。查看已存产物的方法见 [Xpra](09_web_xpra.md)，保留范围见 [Global Agent](13_global_agent.md#消息与日志的本地保存)。

---

### 6.5 报告与波形同步

Launch 直接使用准备好的任务目录（`use_zip_workspace: false`），报告和波形保留在该目录中。查看器需要原运行路径时，请参阅 [VCS 查看指南](10_vcs.md)和 [UVS 配置](15_simulators.md#uvs)。

---

## 7. Web Terminal 与访问模式

### 7.1 两种常见模式

1. web-console：浏览器控制台模式（独立 Web 入口）
2. web-terminal：Web 终端模式（可与本地终端并行）

需要同时保留本地交互时，选择 `--web-terminal`。对 CLI 提交的受管任务，浏览器终端和本地终端分别接入同一次执行。两边可以独立切换工作目录，断开浏览器不会结束任务。[Xpra](09_web_xpra.md) 使用独立连接，可与任一种终端模式共用。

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

### Q1：为什么任务提交成功但执行失败？

优先检查：

1. backend 是否可用
2. 启动环境变量是否完整
3. master 地址与 key 是否正确

### Q2：为什么 Tasks 显示 running，但 Agent 页面打不开？

在 **Tasks** 中打开任务详情，检查 CMD 服务状态和日志。服务就绪后点击 **Connect to execution**。续跑后请使用新执行的链接。

### Q3：什么时候用 TUI，什么时候用 Web？

1. TUI：本地快速调试、命令细粒度操作
2. Web：集中管理、多任务运维、远程协作
