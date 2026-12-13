
# Docker Swarm Master 示例

完整的 2-3 节点集群规划、网络端口、worker 加入、Master Web 启动、任务检查和
故障排查请参阅 [Docker Swarm 部署指南](../../docs/content/02_usage/11_docker_swarm.md)。

从仓库根目录执行最小启动流程：

```bash

# 1. 在 manager 上初始化或加入现有 Swarm，并确认节点为 Ready/Active
docker node ls

# 2. 为从 Launch 启动的验证任务配置模型
export OPENAI_API_BASE="https://<your-openai-compatible-endpoint>/v1"
export OPENAI_API_KEY="<your-api-key>"
export OPENAI_MODEL="<your-model>"

# 3. 创建 Master service，并将 Launch 默认模式设为 docker_swarm
make swarm_master \
  SWARM_MASTER_HOST=192.168.10.11 \
  ARGS="--override launch.default_args.backend=codex --override launch.default_args.mcp_server_no_file_tools=True"
```

将 `SWARM_MASTER_HOST` 换成运行 Make 的主机和浏览器都可访问的地址。示例为子任务选择 `codex`，并关闭默认启用的 MCP 服务中的文件工具；CLI 及认证须在任务容器中可用。

`make swarm_master` 默认使用 `ucagent_master` service、`ucagent_net` overlay
网络、`8800` Web 端口和由 `SWARM_MASTER_PERSIST` 显式选择的 `/tmp/ucagent_master` 持久化目录。该部署路径覆盖 CLI 默认的 `./workspace`；本地 single/multi 项目入口见[项目工作区](../../docs/content/02_usage/15_workspaces.md)。常用排查命令：

```bash
docker service ls
docker service ps ucagent_master --no-trunc
docker service logs -f ucagent_master
```

只清理本次演练的 service：

```bash
task_service=ucagent-task-000001  # 替换为 Task 详情中的实际名称
docker service rm "$task_service"
docker service rm ucagent_master
```
