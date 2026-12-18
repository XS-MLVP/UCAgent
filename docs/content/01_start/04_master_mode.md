
# Master 模式

用 Master 在浏览器中打开项目、启动任务和跟踪进度。已有项目可以从 **Projects** 打开命令行创建的工作区。需要在服务器上上传和编译电路时，选择 **Launch**。

## 1. 启动 Master

在安装 UCAgent 的环境中启动 Master，默认工作区为 `./workspace`：

```bash
ucagent --as-master --export-cmd-api
```

需要指定管理目录时，改用下面的命令：

```bash
ucagent --as-master-persist ./web_management --as-master --export-cmd-api
```

源码仓库根目录下，等价的 Make 入口分别是 `make as_master` 和 `make as_master_persist PATH_PERSISTENT=./web_management`。选择一种启动方式即可。

在本机浏览器打开启动信息或 `master_api_status` 返回的 `endpoint.url`（通常为 `http://127.0.0.1:8800`）。Master 默认监听 `0.0.0.0:8800`，默认端口被占用时会另选可用端口。可在 `--as-master` 后指定监听地址。需要保护面板时加 `--as-master-password <password>`，需要限制客户端注册时加 `--as-master-key <key>`。

## 2. 选择 Projects 或 Launch

已有工作区、要管理 single 或 multi 项目，走 **Projects**。从原始 RTL 和需求文件开始、需要先在服务器编译，走 **Launch**。这两个入口任选其一。

### Projects：打开 single 或 multi 项目

从首页打开 **Projects**，填好 workspace：新建项目选 single 或 multi，已有项目点 **Read existing project**，然后依次点 **Create / open project** 和 **Start / resume**（single 模式还需填 DUT 名称）。如果在 Web 里停掉了任务，之后可以直接用 CLI 对着同一路径续跑。Projects 入口目前只用本地进程启动；关于输入准备和目录规则，见[项目工作区](../02_usage/15_workspaces.md)。

![Projects 表单：项目 adder-demo，模式 single，DUT 为 Adder，工作流 toffee-ut:ut](master-projects.png)

项目启动后，直接[监控和复盘](#monitor-master)。

### Launch：上传并编译 DUT

以下用仓库 `examples/Adder/` 里的 `Adder.v` 和 `README.md` 演示。也可以[手动创建这两个输入](first_verification.md#adder-input)。

1. 在浏览器打开 Master 地址，进入 **Launch**。
2. 等页面自动预留工作区，确认 **Workspace ID** 和 **Reserved Path** 后上传 RTL、README 或其他需求文件。
3. 标记一个 **Main RTL** 或提供 `.f` 文件列表，并将验证需求文件标为 **Verification Needs**。

![Launch 识别 Adder.v 和 README.md 的文件标签，顶层列出 Adder](master-inputs.png)

确认顶层模块为 `Adder`，在 **Picker Simulator** 选择 Verilator，点击 **Compile Adder**，等界面提示 `Compiled package Adder` 再继续配置任务。这一步只编译出 DUT 包，还没开始跑测试；如果编译报错，先看 **Compile Console** 里的第一条错误信息和[仿真器依赖](../02_usage/15_simulators.md)。

![Web Master 已用 Verilator 编译 Adder，状态行显示 Compiled package Adder](master-compiled.png)

### Launch：启动子 Agent

在 **Launch Settings** 中选择：

- **Config Path**：新建单元测试任务时选择 `UT`（`toffee-ut:ut`）。
- **Backend**：默认来自 `launch.default_args.backend`，当前为 `opencode`；也可以选择 `langchain`、`codex` 等已配置后端。
- **Launch Mode**：默认只启用 `process`。Docker、Docker Swarm 和 Kubernetes 还需要在 `launch.default_args.launch_mode` 中启用相应模式，并准备对应环境。
- **CLI Flags**：按需开启 TUI、流式输出或完成后退出。

在 **Environment Variables** 中填写所选后端需要的变量，删除不使用的空行。子 Agent 的配置方式见 [Web Master 使用指南](../02_usage/07_web_master.md)。核对 **Resolved Command Preview** 后，点击 **Launch Task**；Master 拉起子 Agent 并等待其通过 `--master` 注册。

## 3. 监控和复盘 {#monitor-master}

- **Dashboard**：查看 Agent 在线状态、进度和离线任务。
- **Task**：查看启动命令、stdout/stderr 和任务状态。这里的 **Stop** 会触发自动删除记录。要保留记录，在 Dashboard 勾选 **Show stop**，再点对应实例的 **Stop**。
- **Agent**：查看阶段、文件和 Diff，可批量切换 HM、Skip、LFail、LPass。
- **Web Terminal**：进入子 Agent 的终端；是否可与本地终端并行取决于子 Agent 启动参数。

核对 Checker 返回结果以及任务工作区 `ut_project/` 下的[实际交付文件](06_summary.md)。最终会不会产出缺陷报告、波形和覆盖率报告，取决于所选工作流、测试结果和配置。

更多页面能力、代理和访问控制见 [Web Master 使用指南](../02_usage/07_web_master.md)。

## 4. Docker Swarm 部署

需要让 Master 和子 Agent 运行在 Docker Swarm 中时，按 [Docker Swarm 部署](../02_usage/11_docker_swarm.md)
搭建 2-3 节点集群，并在 manager 上执行 `make swarm_master`。该目标会启动
Master Web、创建 overlay 网络，并把 Launch 页的默认启动模式设置为
`docker_swarm`。集群网络、镜像、Docker socket 和持久化目录要求见部署指南。
