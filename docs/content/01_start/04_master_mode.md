
# Master 模式

用 Master 在浏览器中打开项目、启动任务和跟踪进度。已有项目可以从 **Projects** 打开命令行创建的工作区。需要在服务器上选择或上传输入文件时，选择 **Launch**。

## 1. 启动 Master

在安装 UCAgent 的环境中启动 Master，默认工作区为 `./workspace`：

```bash
ucagent --as-master --export-cmd-api
```

需要指定管理目录时，改用下面的命令：

```bash
ucagent --as-master-persist ./web_management --as-master --export-cmd-api
```

源码仓库根目录下，等价的 Make 入口分别是 `make as_master` 和 `make as_master WORKSPACE=./web_management`。选择一种启动方式即可。

在本机浏览器打开启动信息或 `master_api_status` 返回的 `endpoint.url`（通常为 `http://127.0.0.1:8800`）。Master 默认监听 `0.0.0.0:8800`，默认端口被占用时会另选可用端口。可在 `--as-master` 后指定监听地址。需要保护面板时加 `--as-master-password <password>`，需要限制客户端注册时加 `--as-master-key <key>`。

## 2. 选择 Projects 或 Launch

在 **Projects** 中恢复 Single 任务或连接运行中的控制器。要从源文件创建任务，请使用 **Launch**。

### Projects

打开已有 Single 任务目录，或登记管理根的 Global 控制器。选择 **Attach** 查看运行中的任务。目录命名和续跑命令见[项目工作区](../02_usage/15_workspaces.md)。

### Launch

1. 在 **Select DUT** 中选择 `examples/Adder/` 下的 `Adder.v` 和 `README.md`，也可以通过 **Upload Files** 上传[本地输入文件](first_verification.md#adder-input)。
2. 在 **Launch Settings** 中确认 DUT 名为 `Adder`，选择 **Single** 或 **Multi** 和工作流 `toffee-ut:ut`，核对后端和必填环境变量。
3. 核对 **Resolved Command Preview**，点击 **Launch Task**，通过回执中的链接打开任务。准备失败时，修复原因后点击 **Retry preparation**。详见 [Web Master 使用指南](../02_usage/07_web_master.md)。

## 3. 监控和复盘 {#monitor-master}

- **Dashboard**：查看 Agent 在线状态、进度和离线任务。
- **Task**：查看启动命令、stdout/stderr 和任务状态。**Stop** 会保留记录。要继续已停止的 Single 或 Super，点击任务编号，再选 **Resume task**。**Delete** 会归档该次执行并从列表移除。
- **Agent**：查看阶段、文件和 Diff，可批量切换 HM、Skip、LFail、LPass。
- **Web Terminal**：进入子 Agent 的终端；是否可与本地终端并行取决于子 Agent 启动参数。

核对 Checker 返回结果以及任务工作区 `ut_project/` 下的[实际交付文件](06_summary.md)。最终会不会产出缺陷报告、波形和覆盖率报告，取决于所选工作流、测试结果和配置。

更多页面能力、代理和访问控制见 [Web Master 使用指南](../02_usage/07_web_master.md)。

## 4. Docker Swarm 部署

需要让 Master 和子 Agent 运行在 Docker Swarm 中时，按 [Docker Swarm 部署](../02_usage/11_docker_swarm.md)
搭建 2-3 节点集群，并在 manager 上执行 `make swarm_master`。该目标会启动
Master Web、创建 overlay 网络，并把 Launch 页的默认启动模式设置为
`docker_swarm`。集群网络、镜像、Docker socket 和持久化目录要求见部署指南。
