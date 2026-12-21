
# Web Master 使用指南

CLI 和 Web 共用的目录规则见[任务工作区](15_workspaces.md)。

本文给出 UCAgent Web Master 的完整操作流：

1. 进入 Master 仪表盘查看任务和客户端状态
2. 在 Launch 选择 DUT 和 Single/Multi 模式，配置并启动任务
3. 在 Task 页面管理任务生命周期
4. 在 Agent 页面执行阶段批量操作与结果复盘

---

## 1. 功能概览

Web Master 不只是状态展示，而是完整的任务管理入口，核心能力包括：

1. Dashboard 支持查看任务和客户端、筛选、排序、分页及离线清理
2. Launch 支持本地文件上传、服务器目录选择、工作流和运行参数配置
3. Task：托管任务列表、状态筛选、日志查看、停止/删除
4. Agent：阶段快捷操作（HM/Skip/LFail/LPass）、阶段文件查看、Diff 对比
5. Web Terminal：在线终端访问（可与本地终端并行）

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
ucagent --as-master-persist --as-master --export-cmd-api
```

默认访问地址：

```text
http://localhost:8800
```

如需密码保护：

```bash
ucagent --as-master-persist --as-master --export-cmd-api --as-master-password "your_password"
```

该密码同时保护 HTTP 页面以及四个 task/agent 的终端和 Web Console WebSocket 代理（代理会先验证 Master 凭据，再使用子 Agent 凭据连接上游）。未设置密码时，页面和代理均不校验登录，切勿把无密码的 Master 暴露到不可信网络。如需为心跳注册设置密钥，在 Master 端加 `--as-master-key <key>`，各 Agent 启动时传入 `--master <host:port> <key>`。

Master 本身启动不需要模型地址、API Key 或模型名称；如果想通过 Launch 页面启动子 Agent，可在 Master 进程环境中预先配置好模型变量，供启动子 Agent 时继承。

Master 模式下的 `--backend` 仅用于设置 Launch 页启动子 Agent 时的默认 backend；Master 当前进程始终运行在无模型 backend 上。

如果 Master 和子 Agent 需要运行在 Docker Swarm 中，请先按 [Docker Swarm 部署](11_docker_swarm.md)准备好 2–3 节点集群，再在 manager 节点上执行 `make swarm_master`——该目标会启动 Master Web，并将 Launch 页默认模式设为 `docker_swarm`。

### 在同一工作区管理任务

在 **Launch** 选择 DUT 来源和应用工作流，填写模块名，选择 **Single** 或 **Multi**。Single 创建独立验证任务，Multi 创建 Super 并按工作流委派 Sub。每次提交都会在 Master 管理根下分配新的任务目录。

用同一用户、同一管理根启动 CLI 和 Master。Master 自动发现本地已执行的编号 Single，Global 启动的 Super 也出现在 **Task** 中。添加文件来源只影响 Launch 浏览范围。Global 控制器由 CLI 或 TUI 操作。目录和命令见[任务工作区](15_workspaces.md)。

点击 **Open** 连接当前执行。执行结束后，优先打开已保存的进度，缺少进度时查看执行历史。重启 Master 时沿用原管理根。可续跑的任务在详情中提供 **Resume task**，续跑后需重新打开连接。远端 Agent 可通过 `--master` 发送心跳，心跳本身不会把远端目录变成本地任务。

### 与 Multi 共用管理空间

同一管理根只有一个 Master 写入数据库。Multi 连接该 Master，复用 `/api/tasks`、`/api/relaunch`、停止、CMD 控制和事件接口；Web 页面能看到相同任务。新任务默认使用 `task-1` 等持久递增编号，已结束记录保留。原工作区 relaunch 保持 `task_id/workspace_id`，新进程使用新的 `client_id`，准备日志和已验收产物保存在 `.ucagent/master_db/task_history/`；Global/Super/Sub 文本日志位置见[日志说明](13_global_agent.md#消息与日志的本地保存)。

- 新任务默认分配 `task-1` 等持久递增编号，已结束记录会保留。
- 原工作区 relaunch 会沿用原 `task_id/workspace_id` 并生成新的 `client_id`，准备日志与已验收产物保存在 `.ucagent/master_db/task_history/`（Global/Super/Sub 文本日志位置见[日志说明](13_global_agent.md#消息与日志的本地保存)）。

共享队列仍受 `master_api.max_task_count` 的物理任务上限约束；Multi 还会额外管理会话执行容量与命名资源，任务暂停后需要等正在执行的任务进程完全退出才会释放名额。Global 的默认会话、复用判定与功能差异见 [Global Agent](13_global_agent.md)。

在 Master Console/TUI 中运行 `stop_tasks` 可取消排队或准备中的 Single 和 Super，并请求运行中的任务正常关闭。`stop_tasks task-2` 只选择一个任务。命令会逐项报告结果。退出 Master 本身不会停止已启动的托管进程。

### 2.2 连接 Agent 到 Master

在任务的启动命令中用 `--master` 指定 Master 的地址。以下用[准备好的 ToffeeUT 工作区](../01_start/02_normal_mode.md)演示。Master 要求注册密钥时：

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --master 127.0.0.1:8800 your_key
```

未配置注册密钥时：

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --master 127.0.0.1:8800
```

### 2.3 单机容器启动

以下命令仅向本机发布管理端口。请分别持久化任务、执行记录和波形签名密钥。`--export-cmd-api` 开启 **Saved Workspaces**。

```bash
mkdir -p web_management
mkdir -p -m 700 web_executions
docker run --init -it --rm -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" -v "$PWD/web_executions:/root/.ucagent/executions" -v ucagent_web_waveform_keys:/root/.ucagent/waveform_keys ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master 0.0.0.0:8800 --export-cmd-api  # 在容器内启动 Master
```

示例按容器用户为 root 编写。使用 `--rm` 重建容器时，请沿用同一用户、挂载和容器内的绝对路径。

- `web_management/` 保存任务目录和管理数据库。
- `web_executions/` 挂载到 `~/.ucagent/executions/`，保存本机连接信息以及 Web Single 的阶段快照、事件和留存文件。缺少这个挂载时，任务列表仍可能可见，但历史事件和文件可能无法读取。
- 命名卷 `ucagent_web_waveform_keys` 保留 `~/.ucagent/waveform_keys/` 下的密钥，确保 **Wave** 可以重新打开已签名的波形链接。不同部署请使用各自的卷名。密钥和执行记录都应放在工作区外并限制访问。

浏览器访问 `http://localhost:8800`。容器内路径以 `/workspaces` 为准，可将已有 DUT 放入主机的挂载目录或通过 Launch 上传；容器内的模型客户端需要单独配置，不会自动复用主机上未挂载的登录状态。

如果子 Agent 使用 LangChain，先按[模型 API 配置](01_direct.md#1-配置模型)在当前主机导出模型变量，再用下面的命令替换上面的 `docker run`（`-e` 只写变量名，由 Docker 读取当前环境）：

```bash
docker run --init -it --rm -e OPENAI_API_BASE -e OPENAI_API_KEY -e OPENAI_MODEL -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" -v "$PWD/web_executions:/root/.ucagent/executions" -v ucagent_web_waveform_keys:/root/.ucagent/waveform_keys ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master 0.0.0.0:8800 --export-cmd-api --backend langchain  # 为子 Agent 传入 API 配置
```

也可自行创建 `~/.ucagent_docker_env`，填写以下占位值；与 shell 配置不同，此文件不写 `export`，注释必须独占一行：

```dotenv
OPENAI_MODEL=<model_name>
OPENAI_API_KEY=<your_key>
OPENAI_API_BASE=https://<provider>/v1
# 可按模型能力添加 OPENAI_CONTEXT_SIZE 和 OPENAI_OUTPUT_SIZE
```

```bash
docker run --init -it --rm --env-file "$HOME/.ucagent_docker_env" -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" -v "$PWD/web_executions:/root/.ucagent/executions" -v ucagent_web_waveform_keys:/root/.ucagent/waveform_keys ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master 0.0.0.0:8800 --export-cmd-api --backend langchain  # 从文件加载子 Agent 的 API 配置
```

`-e` 和 `--env-file` 二选一。妥善保管凭据文件，不提交到仓库。无法访问 `ghcr.io` 时，可尝试项目 Make 配置中使用的 `ghcr.nju.edu.cn/xs-mlvp/ucagent:latest`，以镜像站实际可用版本为准。多机部署见 [Docker Swarm 部署](11_docker_swarm.md)。

---

## 3. Dashboard（总览页）

### 3.1 常用操作

首页按任务编号展示，每个任务占一行。Master 在同一工作区发现的命令行 Single 即使已退出、从未注册心跳，也会出现在首页。当前执行有注册记录时，客户端信息显示在同一行。独立注册的客户端单独列出。

1. 点击 **Task ID** 查看任务详情和历史执行。
2. 分别查看 **Task status** 和 **Client status**。**No heartbeat** 筛选没有心跳记录的任务。取消 **Show offline** 仍会保留这些任务。同根 CLI Single 的本地连接无需心跳。
3. 按任务编号、DUT、工作流、客户端 ID、主机或任务描述搜索，再按最近活跃时间等字段排序和翻页。
4. 注销客户端或清理离线记录会保留任务。没有注册记录的任务不能勾选或批量清理。

Master 先搜索和筛选状态，再对结果分页。找不到任务时，先清除筛选，确认 Master 使用的是原来的管理根。

重启 Master 时沿用原来的 `WORKSPACE`，打开本次启动打印的地址。**Task status** 中的任务状态和进程状态不同时，页面会同时显示两者，例如 `cancelled · stopped`。根据进程状态选择操作。

- **Running** 时，等 CMD 服务就绪后，点击 **Open** 连接当前执行。
- **Stopped** 或 **Failed** 时，点击 **Open** 查看已保存的阶段和文件，任务仍保持停止。**Saved Workspaces** 汇总管理根下已准备好且有进度文件的直属任务目录。两个入口都需要 Master 自身的 CMD 服务，`make as_master` 已启用，直接运行时加 `--export-cmd-api`。
- 续跑时保留任务记录，点击 **Task ID → Resume task**，或通过 **Open → Relaunch → Resume task** 进入，将 **Stage index** 留空。若准备失败，先修复报错，再到任务详情点击 **Retry preparation**。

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

1. 在 **Workflow** 中选择 **Application / Workflow** 和 **Single** 或 **Multi**。Multi 需选择配置档。先阅读工作流的来源要求，按需填写准备参数和前序产物。
2. 在 **Source files** 浏览默认的 `UCAgent/examples/`，在同一浏览框中逐级进入 DUT 目录并勾选所需文件。首次勾选会将当前目录设为 DUT 来源。需要从多个子目录选择文件时，可先在共同父目录点击 **Select DUT Directory**。所选文件会列在下方表格中，可调整标签或移除。需要其他路径时，在 **Add source path** 填写路径并点击 **Add Path**。
3. 切换工作流后重新核对文件标签，工作流专用参数和前序输入会重置。在 **Launch Settings** 确认 DUT 名称，按需选择任务名、Backend、配置文件、输出目录、执行方式和 CLI 参数。
4. 在底部 **Environment Variables** 表格编辑环境变量。默认显示三行，可增加显示数量、展开全部、添加或删除行。继承的密钥保持遮蔽显示，只有显式编辑的值才会提交为覆盖。仅配置为必填的环境变量会阻止启动；固定值和变量引用继续使用继承值。
5. 黄色提示会列出当前缺少的 DUT 目录、工作流必需的文件标签、工作流或环境变量。补齐后核对 **Resolved Command Preview** 并点击 **Launch Task**。成功回执提供任务编号和任务页链接，失败回执显示原因。**Latest Response** 默认折叠，可展开查看回执。

文件浏览默认使用安装源码旁的 `examples/`，`launch.file_browser_roots` 中的目录作为附加来源。如果这些目录都不存在，浏览器会显示 Master 工作区。通过 **Add Path** 添加的目录在当前 Master 进程内有效，需重启后保留的路径可写入该配置。启动时仅复制勾选的文件，保留它们在 DUT 来源目录下的相对路径，准备结果写入新任务目录。

按所选工作流的要求标记文件。

- `toffee-ut:ut` 需要一份 **Main RTL** 和一份 **Verification Needs**。主文件和 **Extra RTL** 组成 `ut_rtl_dirs`，需求文件和 **Spec** 组成 `ut_documents`。**Other Source** 只复制，不参与自动盘点。启动时不展开 `.f` 列表，请逐个选择实际源码。
- ToffeeUT 将原始输入放到 `<DUT>/` 下，已有工程保留原目录结构。显式文件列表须使用复制后的工作区相对路径，`runtime_options.ut_native_build_recipe.source_file` 须指向选中的主文件。预览和提交时，会根据实际将复制的文件核对显式配置的文件和目录。
- `formal:formal` 只要求 **Main RTL**。`toffee-ut:bug_review` 需要 `prepare-review` 生成的完整交接目录。`review`、`adopt` 和 `fix` 请在已有工程上使用 CLI 启动。
- DesignWithPPA 将 `README.md` 标为 **Case README**，将规格 Markdown 标为 **Specification**。`unit-design-tdd` 至少需要一份规格。与 README 同级的规格会放入案例的 `spec/`，已有的 `spec/` 层次保持原样。两个文件映射到同一路径时，请只选一个。`repo-module-tdd` 还需要通过 `design_with_ppa.repo.source_path` 指定 Git 仓库。
- `rtl2spec:generic-design-document` 需要目标模块和依赖文件。**Output Directory** 留空时，默认使用 `output`。未完成的任务可以沿用首次解析的目录续跑，已有证据须通过校验。`-fmagent` 变体还需启用 `fmagent.enabled`，准备可用的 FM-Agent 或复用输入。该变体要求空输出目录，结束后可查看历史，重新执行请创建新任务。
- `act4:xiangshan-v3-handoff` 使用应用要求的资源配置。只选择已准备好的交接文件，按需设置 **Config Path**。

通过文件标签创建的 ToffeeUT 和 Formal 任务需要保留 `.ucagent/` 中的输入清单。清单丢失时，请恢复原始清单或新建任务，避免续跑时改用其他文件。

**Upload Files** 按文件名暂存本地文件。若输入依赖目录结构或有同名文件，请从服务器目录选择。每次上传只允许一个任务成功领取。准备失败时保留来源供 **Retry preparation** 使用，准备成功或显式删除记录后清理。另一个任务需要重新上传。正常关闭 Master 时会清理尚未领取的上传。

选择 YAML 后点击 **Apply YAML Config** 应用启动字段和文件分类。文件引用（含 `config`）相对 YAML 所在目录解析，必须留在浏览根内。手工指定来源目录内的配置时，需勾选该文件并标记为 **Config**。启动时使用工作流准备好的副本。切换清单时，上份清单独有的字段恢复到导入前的值，导入后手动修改的值会保留。YAML 可指定业务配置中声明的后端。请等当前预览更新后再提交。

来源内的配置通过 `include`、`ref` 或 `expand` 使用相对路径时，请将直接和间接引用的片段都标为 **Config**，或列在启动清单的 `files.config` 中。漏选会阻止预览和提交。

例如，在 `Adder.v` 和 `README.md` 旁创建 `defaults.yaml`，写入 `seed: 42`。在同目录的 `knobs.yaml` 中写入 `runtime_options: {ut_run_seed: "$(ref: defaults.yaml::seed)"}`。将以下内容保存为同目录的 `launch.yaml`，勾选后点击 **Apply YAML Config**。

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

只验证启动和历史时，可将 **Backend** 设为 `blank`，取消 **CLI Flags** 中的 `loop`、`tui`、`mcp_server` 和 `exit_on_completion`。若提示缺少模型变量，可在 **Environment Variables** 中删除本次不用的 `OPENAI_MODEL`、`OPENAI_API_KEY` 和 `OPENAI_API_BASE` 三行。点击 **Launch Task**。启动后，任务目录下 `.ucagent/runtime_config.json` 的 `runtime_options.ut_run_seed` 应为 `42`。

**Config Path** 留空时，依次使用 Multi 配置档中的配置、`launch.default_args.config`、默认的 `config.yaml` 查找规则。相对默认路径从 Master 管理根开始解析，子进程沿用解析结果。标记为 **Other Source** 的同名 `config.yaml` 仅作为数据。填写 **Config Path** 可覆盖默认配置。

**Backend** 列表随模式、工作流、Multi 配置档和 **Config Path** 更新。仍可用的选项会保留。Multi 不提供 `blank`。后端留空时，预览和提交也会检查配置中的默认后端。后端不可用时，请选择有效后端或更正配置。

启用 **Batch** 后，从服务器文件浏览器选择 YAML 并点击 **Add YAML Tasks**。**Launch Batch** 按队列顺序提交，复用当前模式、工作流、配置路径、输出、执行参数和环境设置。每项独立使用自己的来源和任务名。YAML 中的 `backend` 等启动字段优先于表单默认值。解析或提交失败的条目显示错误，其他条目继续。修正原文件后再次点击 **Launch Batch**，会重读失败项并跳过已受理任务。**Clear Batch** 仅清空页面队列，可在下一批复用相同路径，已提交的任务仍保留在 Master 中。

每份 YAML 可指定 `workflow`、`agent_mode`（`single` 或 `multi`）、`launch_profile`（Multi）、`workflow_settings`、`preparation` 和 `inputs`。`files` 按所选工作流的角色填写。混合批次中，切换工作流的条目只使用该条目自己的工作流参数、准备参数和前序产物。

### 4.2 参数与执行

CLI 参数由 `launch.default_args` 生成。命令预览复用执行器的命令构建逻辑，任务路径、客户端标识和服务端口在启动前显示占位值。预览不分配任务编号或创建任务目录，凭据会被遮蔽。

简单的准备参数和前序产物在 **Workflow** 中填写。每项前序产物引用需要 `task_id`、`client_id` 和 `path`，必须来自已验收的执行。**Advanced task options** 可设置工作流配置和复杂的准备参数（JSON 对象）。

Single 使用已配置的进程或容器执行器，容器节点必须以相同绝对路径挂载任务目录。Multi 在本机运行 Super，使用 `multi.global.launch_profiles`、`multi.global.policy.max_parallel_supers` 和 `multi.global.policy.resources` 中的命名资源容量。预览和提交都会检查准备参数。若排队后准备失败，请查看准备日志，排除原因后点击 **Retry preparation**。已完成准备且执行结束的任务可点击 **Resume task**。两种操作均保留任务编号。Web Multi 恢复执行时会核对首次调度时的业务配置。若已修改，请恢复原配置或新建任务。

### 4.3 并行任务上限与等待队列

`master_api.max_task_count` 控制 Master 同时执行的最大任务数，默认 100：

1. 达到上限后再启动的任务进入 waiting 状态，不占用执行额度
2. 有任务结束释放额度后，等待任务按启动顺序自动启动
3. 首页显示等待中的任务。在 Task 页，等待任务单独列在 Launch Queue 面板中，主任务列表不重复显示
4. Launch Queue 面板支持拖拽或 ▲▼ 按钮调整等待任务的启动顺序，重新提交的任务排在队尾
5. Master 页的 Waiting 统计与 TOTAL/ONLINE/OFFLINE 同级展示当前等待任务数
6. Task 页摘要栏常驻显示当前最大并发数（`master_api.max_task_count`）
7. 等待任务可在 Launch Queue 面板撤销（Cancel），撤销会删除队列记录和未开始准备的上传来源，已准备的任务工作区保留

### 4.4 Launch API 迁移

客户端无需再调用 `POST /api/workspace` 创建临时工作区。每次请求直接带上选中的来源与文件。

1. 用 `GET /api/launch/workflows` 查询工作流。用 `GET /api/launch/file-roots` 和 `GET /api/launch/files` 浏览文件，`POST /api/launch/file-roots` 添加来源，或用 `POST /api/launch/upload` 上传。`POST /api/launch/apply-yaml` 解析清单。
2. `GET /api/launch/config` 返回初始 Single 选择的后端列表。其他选择可将 `agent_mode`、`workflow` 和 Multi 使用的 `launch_profile` 以 JSON 发送到 `POST /api/launch/backends`。指定 `config` 时同时传入与预览相同的来源和文件字段。
3. 向 `POST /api/launch/preview` 发送 JSON，向 `POST /api/launch/start` 提交表单。`source_files` 和 `source_categories` 均编码为 JSON 字符串。编译和模拟器选择由工作流处理。原工作区编辑、心跳、编译、Picker、归档接口及 `GET /api/launch/simulators` 已移除。
4. 用 `GET /api/dashboard`、`GET /api/tasks` 和 `GET /api/task/{task_id}` 查看任务。详情的 `actions` 列出当前可用操作和阻塞原因。用 `GET /api/task/{task_id}/history` 列出历史，`GET /api/task/{task_id}/execution/{client_id}` 查看一次执行。
5. 用 `GET /api/task/{task_id}/events?client_id={client_id}` 读取该次事件。用 `GET /api/task/{task_id}/execution/{client_id}/file?path=...` 读取 `saved_files` 中的文件，路径须做 URL 编码。向 `POST /api/history/viewer?task={task_id}&client={client_id}` 发送请求，打开返回的 `url`。

---

## 5. Task（托管任务页）

### 5.1 页面能力

1. 按状态、关键字、DUT 过滤（waiting 任务仅在 Launch Queue 面板显示，见 4.3）
2. 分页查看任务
3. 查看任务详情（命令、当前执行、PID）
4. 查看 stdout/stderr 日志
5. 勾选 **Show delete** 后可操作 **Stop** 和 **Delete**。停止会保留记录，执行结束后可另行删除，删除会归档该次执行并从当前列表移除。HTTP 客户端须在 `POST /api/task/{task_id}/stop` 的 JSON 请求体或 `DELETE /api/task/{task_id}` 的查询参数中传入 `expected_client_id`。`POST /api/relaunch` 恢复已有执行时也须在 JSON 中提供 `expected_client_id`。发生冲突时请刷新。不同管理根下的同号任务需用不同 Master 打开。

托管任务运行中，**Stop** 先通过子任务命令服务请求正常退出。服务不可用或请求被拒绝时，Master 可直接终止执行进程。请求被受理后，最多等待 30 秒完成清理。执行身份冲突时需刷新页面。删除准备失败的记录会释放任务名，保留未完成的目录和历史。需要沿用任务编号时，请保留记录并使用 **Retry preparation**。
6. 在 Launch Queue 面板调整等待任务的启动顺序并撤销等待任务（见 4.3）

### 5.2 典型排障路径

1. 任务卡在 starting：先看 command 与环境变量展开结果
2. 任务 failed：优先看 stderr，再看 workspace 与 DUT 参数
3. Agent 未注册：检查 --master 地址、key、网络连通性
4. 任务一直 waiting：并行任务已达到 `master_api.max_task_count` 上限，详情页可见队列位置，等待自动启动或撤销任务

若启动报 `HTTP listeners failed to start`，错误信息会标明服务名称及冲突的 TCP 地址或 Unix socket 路径。默认自动生成的 socket 路径遇到占用时会改用唯一名称，并通过服务状态和心跳公布实际路径；显式指定的 `--sock` 路径冲突仍会报错，已有路径不会被自动删除。

### 5.3 历史分页与长期运行

任务页及等待队列采用服务端游标分页，每页最多 100 条（调整队列顺序只作用于当前连续窗口）。任务详情中的 Executions / Subs 支持分页回看历史执行与 Sub，并可按完整执行 ID 打开对应详情。

运行时点击 **Connect to execution** 打开当前执行的控制台。Single 正常停止后，点击 **View execution** 查看该次保存的阶段、事件和留存文件。首次停止后 **Executions** 有一条记录，续跑并再次停止后有两条，按 `client_id` 区分。续跑后原执行的实时链接会返回 409，请从任务详情重新连接。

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

从 **Saved Workspaces** 选择任务后，文件管理器显示该工作区当前的文件。点击 **View** 在弹窗中阅读，或用 **Open in browser** 打开独立预览。Markdown 的相对链接和图片会沿用选中的工作区。点击支持的波形文件旁的 **Wave** 打开查看器。详见[文件预览](10_runtime_control.md)。

对阶段输出文件可进行：

1. 内容查看
2. Diff 查看（当前结果与变更对比）
3. 快速定位失败阶段对应产物

文件查看窗口默认占屏幕宽度约 92%、高度约 88%，打开后即可用滚轮阅读；标题和底部按钮保持固定。边缘拖动仍可调整大小并记忆布局；标题栏的 Reset size 可单独恢复文件窗口的默认大小及居中位置。

在 Master 的地址后加上 `/view/ut_project/results`，可浏览其管理工作区中对应的目录。`/view/` 打开工作区根目录。点击目录名可进入下一级，点击文件名可预览文件。也可以在任务或 Agent 的 CMD 代理地址后加上同样的路径，浏览该实例的工作区。Master 的私有数据库目录仅供服务端使用。

独立目录页和文件预览沿用 Master 在当前浏览器中保存的主题。可在页头选择 **Dark**、**Light** 或 **Graphite**，同一 Master 地址下已打开的页面也会同步更新。

### 6.4 Message 与 Console

从 **Task** 打开运行中的 Single 或 Super。通过 **Agents** 查看下级任务，选择 Sub 时核对所属执行和尝试次数。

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

### Q1：为什么任务提交成功但执行失败？

优先检查：

1. backend 是否可用
2. 启动环境变量是否完整
3. master 地址与 key 是否正确

### Q2：为什么 Task 显示 running，但 Agent 页面打不开？

通常是注册延迟或代理链路问题，先看 Task 详情中的注册状态与日志。

### Q3：什么时候用 TUI，什么时候用 Web？

1. TUI：本地快速调试、命令细粒度操作
2. Web：集中管理、多任务运维、远程协作
