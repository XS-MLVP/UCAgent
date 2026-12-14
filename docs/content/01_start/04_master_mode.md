
# Master 模式

Master 用于创建、启动和监控多个验证任务。浏览器面板负责创建工作区、上传和编译 RTL、下发任务以及查看日志。

## 4.1 启动 Master

源码仓库中：

```bash

# 默认持久 Master 工作区 ./workspace
make as_master

# 指定或使用默认持久化工作区（默认 ./workspace）
make as_master_persist
```

不使用 Makefile 时：

```bash
ucagent --as-master --export-cmd-api
ucagent --as-master-persist --as-master --export-cmd-api
```

`--as-master-persist` 必须和 `--as-master` 一起使用。Master 默认监听 `0.0.0.0:8800`，默认端口被占用时会另选可用端口。在本机浏览器打开启动信息或 `master_api_status` 返回的 `endpoint.url`（通常为 `http://127.0.0.1:8800`）。可在 `--as-master` 后指定监听地址。需要保护面板时加 `--as-master-password <password>`，需要限制客户端注册时加 `--as-master-key <key>`。

### 打开 single 或 multi 项目

从首页进入 **Projects**，填写 workspace；新项目选择 single/multi，已有项目选择 **Read existing project**，依次点击 **Create / open project** 和 **Start / resume**。single 需要填写 DUT。停止 Web 执行后，可通过 CLI 使用同一路径续跑。项目入口当前使用本地进程；输入准备、路径范围和参数保存规则见[项目工作区](../02_usage/15_workspaces.md)。

以下 Launch 流程适用于需要上传和编译 DUT 的任务；在 Projects 打开已有项目不会重复执行准备流程。

## 4.2 创建并编译任务

1. 在浏览器打开 Master 地址，进入 **Launch**。
2. 等页面自动预留工作区，确认 **Workspace ID** 和 **Reserved Path** 后上传 RTL、README 或其他需求文件。
3. 标记一个 **Main RTL** 或提供 `.f` 文件列表，并将验证需求文件标为 **Verification Needs**。
4. 选择或输入顶层模块，选择 **Picker Simulator**，再点击显示模块名的编译按钮（如 **Compile Adder**）。按 **Compile Console** 中的日志修复编译错误；仿真器及其依赖见[仿真器指南](../02_usage/15_simulators.md)。

标签和页面字段会随版本变化；以当前页面的必填提示和命令预览为准。编译成功只表示 DUT 包生成成功，不代表验证已经完成。

## 4.3 启动子 Agent

在 **Launch Settings** 中选择：

- **Config Path**：新建单元测试任务时选择 `UT`（`toffee-ut:ut`）。
- **Backend**：默认来自 `launch.default_args.backend`，当前为 `opencode`；也可以选择 `langchain`、`codex` 等已配置后端。
- **Launch Mode**：默认只启用 `process`。Docker、Docker Swarm 和 Kubernetes 还需要在 `launch.default_args.launch_mode` 中启用相应模式，并准备对应环境。
- **CLI Flags**：按需开启 TUI、流式输出或完成后退出。

在 **Environment Variables** 中填写所选后端需要的变量，删除不使用的空行。子 Agent 的配置方式见 [Web Master 使用指南](../02_usage/07_web_master.md)。核对 **Resolved Command Preview** 后，点击 **Launch Task**；Master 拉起子 Agent 并等待其通过 `--master` 注册。

## 4.4 监控和复盘

- **Dashboard**：查看 Agent 在线状态、进度和离线任务。
- **Task**：查看启动命令、stdout/stderr、任务状态，停止或删除托管任务。
- **Agent**：查看阶段、文件和 Diff，可批量切换 HM、Skip、LFail、LPass。
- **Web Terminal**：进入子 Agent 的终端；是否可与本地终端并行取决于子 Agent 启动参数。

核对 Checker 返回值和任务工作区 `ut_project/` 下的[实际证据](06_summary.md)。是否生成缺陷报告、波形和覆盖率报告取决于工作流、测试结果和配置。

更多页面能力、代理和访问控制见 [Web Master 使用指南](../02_usage/07_web_master.md)。

## 4.5 Docker Swarm 部署

需要让 Master 和子 Agent 运行在 Docker Swarm 中时，按 [Docker Swarm 部署](../02_usage/11_docker_swarm.md)
搭建 2-3 节点集群，并在 manager 上执行 `make swarm_master`。该目标会启动
Master Web、创建 overlay 网络，并把 Launch 页的默认启动模式设置为
`docker_swarm`。集群网络、镜像、Docker socket 和持久化目录要求见部署指南。
