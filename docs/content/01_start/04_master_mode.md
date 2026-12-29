
# Master 模式

Master 可在浏览器中创建任务、操作同一工作区内的已有任务并跟踪进度。

## 1. 启动 Master

在安装 UCAgent 的环境中启动 Master，默认工作区为 `./workspace`：

```bash
ucagent master --cmd-api
```

需要指定管理目录时，改用下面的命令：

```bash
ucagent master ./web_management --cmd-api
```

源码仓库根目录下，等价的 Make 入口分别是 `make as_master` 和 `make as_master WORKSPACE=./web_management`。选择一种启动方式即可。

在本机浏览器打开启动信息中 `master ready at` 后的地址，默认是 `http://127.0.0.1:8800`。也可以输入 `master_api_status` 查看 `endpoint.url`。固定端口被占用时启动会失败，加 `--listen 127.0.0.1:0` 可让系统分配端口。用 `--password-file FILE` 设置面板密码，用 `--key-file FILE` 设置注册密钥。

## 2. 打开或创建任务

### 已有任务

找到同一管理根下的 Single 或 Super，包括由终端 Global 提交的任务。服务就绪后，在 **Dashboard** 点击 **Open**，或在 **Tasks** 点击行内的 **CMD**、详情中的 **Connect to execution**。目录命名和 CLI 命令见[任务工作区](../02_usage/15_workspaces.md)。

### Launch

1. 在 **Launch → New Task → Workflow** 选择 `toffee-ut:ut` 和 **Single** 或 **Multi**。使用 Multi 时需选择配置档。
2. 在 **Source files** 打开 `examples/Adder/`，点击 `launch.yaml` 行的 **Apply YAML**。核对 `Adder.v` 为 **Main RTL**、`README.md` 为 **Verification Needs**，DUT 名为 `Adder`，输出目录为 `ut_project`。也可手动勾选这两个输入文件，或用 **Upload files** 上传[本地输入文件](first_verification.md#adder-input)。
3. 在 **Launch Settings** 核对后端和必填环境变量，展开 **Launch preview** 检查命令。点击 **Launch Task**，收到回执后点击 **Open Task** 查看该次执行。准备失败时，修复原因后在 **Launch → Resume Task** 选择原任务，点击 **Retry preparation**。详见 [Web Master 使用指南](../02_usage/07_web_master.md)。

## 3. 监控和复盘 {#monitor-master}

- 在 **Dashboard → Managed tasks** 看任务状态和进度。**External clients** 单独显示外部客户端连接。
- 在 **Tasks** 查看命令和日志。用 **Pause**、**Continue** 控制当前执行。勾选 **Show delete** 可撤销排队（**Cancel**）、停止并保留任务（**Stop**），或永久删除已结束任务及工作区和历史（**Delete Task**）。需要续跑时，点任务编号，选择 **Resume task in Launch**，在 Launch 确认。
- 在 **Agent** 查看阶段文件和变更。用 **HM** 设置人工检查，对允许跳过的阶段使用 **Skip**。批量操作 **LFail** 和 **LPass** 需要先启用对应的 [LLM Check](../02_usage/06_llm_check.md) 功能。
- **Web Terminal**：进入子 Agent 的终端；是否可与本地终端并行取决于子 Agent 启动参数。

核对 Checker 返回结果以及任务工作区 `ut_project/` 下的[实际交付文件](06_summary.md)。最终会不会产出缺陷报告、波形和覆盖率报告，取决于所选工作流、测试结果和配置。

更多页面能力、代理和访问控制见 [Web Master 使用指南](../02_usage/07_web_master.md)。

## 4. Docker Swarm 部署

需要让 Master 和子 Agent 运行在 Docker Swarm 中时，按 [Docker Swarm 部署](../02_usage/11_docker_swarm.md)
搭建 2-3 节点集群，并在 manager 上执行 `make swarm_master`。该目标会启动
Master Web、创建 overlay 网络，并把 Launch 页的默认启动模式设置为
`docker_swarm`。集群网络、镜像、Docker socket 和持久化目录要求见部署指南。
