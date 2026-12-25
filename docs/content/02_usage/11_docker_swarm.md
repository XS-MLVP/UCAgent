
# Docker Swarm 部署

本文介绍如何搭建一个 2–3 节点的 Docker Swarm 集群，并使用仓库中的 `make/master.mk` 启动 UCAgent Master Web。Master 以 Swarm service 运行，从 Master Web 的 Launch 页面创建的验证任务则作为单实例 `replicated-job` 运行（需要支持该模式的 [Docker Engine API 1.41 或更新版本](https://docs.docker.com/reference/api/engine/version-history/#v141-api-changes)）。

下面的示例在 Linux manager 主机上直接执行 Make 和 Docker Engine。使用 Colima 时，Make 会通过 `colima ssh` 检查 socket 并创建持久化目录；其他远程 Docker context 下，这两步发生在运行 Make 的本机，而挂载路径由远端守护进程解析。因此建议直接登录 manager 节点执行，只切换 context 无法完成远端目录和 socket 的准备。

## 1. 节点规划

以下示例使用 3 台主机；如果只有 2 台，略过 `swarm-worker-2` 即可。

| 节点 | 示例地址 | 角色 | 用途 |
| --- | --- | --- | --- |
| `swarm-manager-1` | `192.168.10.11` | manager | 执行 `make swarm_master`，运行 Master Web |
| `swarm-worker-1` | `192.168.10.12` | worker | 运行 Master Web 启动的验证 job |
| `swarm-worker-2` | `192.168.10.13` | worker | 可选的第二个验证节点 |

表中的地址和后续命令里的 IP 均为示例，请替换为各节点之间实际可互通的地址。

所有节点需要能够通过主机名或 IP 互相访问，并安装兼容的 Docker Engine 版本。任务镜像也必须能被所有可能运行任务的节点拉取：

- 默认镜像为 `ghcr.nju.edu.cn/xs-mlvp/ucagent:latest`。由于 Make 目标不会自动转发私有仓库凭据，如果使用私有镜像，请在所有候选节点上提前登录并拉取镜像，或将 `SWARM_IMAGE` 改为各节点均可拉取的地址。
- 镜像体积较大，建议首次部署前先在 manager 和 worker 上执行 `docker pull <SWARM_IMAGE>`。如果使用可变 tag，`swarm_init` 也会在 manager 上重新拉取一次，避免本地旧 tag 与 Swarm 解析出的最新 digest 不一致；固定 digest 可以确保所有节点运行同一版本。

请在防火墙或云安全组中放行以下端口：

| 端口 | 协议 | 用途 |
| --- | --- | --- |
| `2377` | TCP | Swarm manager 与节点的集群管理 |
| `7946` | TCP/UDP | 节点发现和 gossip |
| `4789` | UDP | overlay 网络的 VXLAN 流量 |
| `8800` | TCP | Master Web，由 `make swarm_master` 发布 |

`8800` 仅需对浏览器所在网络开放，前三个端口需要在所有 Swarm 节点之间互通。生产环境中请按网络边界限制访问来源，避免将 Docker socket 或 Swarm 管理端口直接暴露在公网。

## 2. 安装 Docker 并初始化 manager

在三台主机上安装并启动 Docker Engine。以 Ubuntu 为例：

```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker "$USER"
```

重新登录，使当前用户获得 Docker 权限，然后在 `swarm-manager-1` 上检查：

```bash
docker version
docker info
```

使用 manager 节点在集群中的可达地址初始化 Swarm：

```bash
docker swarm init --advertise-addr 192.168.10.11
```

`--advertise-addr` 必须是其他节点能访问的 manager 地址。多网卡主机不要直接
依赖 Docker 的自动选择，否则节点可能加入错误的网络。

初始化后检查 manager：

```bash
docker node ls
docker info --format '{{.Swarm.LocalNodeState}} {{.Swarm.ControlAvailable}}'
```

预期结果是本机状态为 `active`、控制能力为 `true`，并且 `docker node ls` 中
manager 为 `Leader` 或 `Reachable`。

## 3. 加入 1-2 个 worker

仍在 manager 上生成 worker join 命令：

```bash
docker swarm join-token worker
```

把命令输出的完整 `docker swarm join --token ... 192.168.10.11:2377` 命令分别
复制到 `swarm-worker-1` 和可选的 `swarm-worker-2` 上执行。不要在 worker 上再次
运行 `docker swarm init`。

在 manager 上确认节点状态：

```bash
docker node ls
```

应看到类似以下的 3 节点结果（节点 ID 和版本会不同）：

```text
ID                            HOSTNAME         STATUS  AVAILABILITY  MANAGER STATUS
... *                         swarm-manager-1  Ready   Active         Leader
...                           swarm-worker-1   Ready   Active
...                           swarm-worker-2   Ready   Active
```

- `Down` 表示节点离线，检查 Docker 服务和节点间网络。
- `Drain` 表示节点暂不接收任务。维护结束且准备恢复调度时，在 manager 上执行 `docker node update --availability active swarm-worker-1`（换成实际节点名），再用 `docker node ls` 确认 `Ready` 和 `Active`。

验证任务默认没有节点约束，因此可被调度到任一可用 worker 或 manager；若需要
限制任务节点，可在 Master 配置的 `launch.cluster.swarm_extra_args` 中加入
`--constraint` 等 `docker service create` 参数。该选项要求 Master 容器内有 Docker CLI；Python Docker SDK 路径不应用这些参数。

## 4. 准备镜像、环境变量和源码路径

在将要执行 `make swarm_master` 的 manager 上进入 UCAgent 源码根目录，并设置
模型环境变量。Makefile 只转发变量名，实际值由 Docker 从当前 shell 环境读取：

```bash
cd /path/to/UCAgent

export OPENAI_API_BASE="https://<openai-compatible-endpoint>/v1"
export OPENAI_API_KEY="<api-key>"
export OPENAI_MODEL="<model-name>"
```

如果子 Agent 选择内置 `claude` backend，请将上述三项设为 Anthropic 兼容服务的
地址、凭据和模型；该 backend 从这三项生成 Claude CLI 的模型环境。可在 Launch 的
**Environment Variables** 中为单个任务设置这些值。

这些变量用于 Master 从 Launch 页面构造子 Agent 的启动环境。
所选 backend 的认证必须在子 Agent 容器内可用；仅在 manager 主机上登录
命令行工具，不会自动把该主机的登录状态传给 Swarm job。

默认情况下 `make swarm_master` 使用已发布的 `SWARM_IMAGE`。如果需要让 Master
容器直接运行当前源码树，可指定源码目录：

```bash
make swarm_master UCAGENT_MASTER_SOURCE=/path/to/UCAgent
```

源码以 `/UCAgent` 挂载到 Master 和子任务容器，二者都通过
`python3 /UCAgent/ucagent/__main__.py` 启动。Master service 只调度到 manager；
同一个宿主机源码路径也须存在于每个可运行子任务的节点上。镜像还须包含与源码匹配
的 Python 依赖。使用已发布镜像时可省略这个变量。

## 5. 启动 Swarm Master Web

在 manager 上执行：

```bash
make swarm_master
```

该目标会依次完成以下工作：

1. 检查 Docker CLI、curl、Docker daemon、Docker socket、Swarm active 状态和 manager 权限。
2. 创建名为 `ucagent_net` 的可 attach `overlay` 网络，或检查已有网络的 driver/scope。
3. 拉取 `SWARM_IMAGE`（可变 tag 每次拉取，固定 digest 只在本机不存在时拉取）。
4. 在 manager 节点创建单副本 `ucagent_master` service。
5. 将 `/var/run/docker.sock` 和 `SWARM_MASTER_PERSIST` 挂载到 Master 容器。
6. 默认监听并发布 `8800`，并把默认任务启动模式覆盖为 `docker_swarm`。

`make swarm_master` 会等待 service 达到 1/1，并在浏览器地址探测 `/api/launch/config`。
HTTP 200 或 401 均表示服务已响应；如果失败，使用 `docker service ps` 和
`docker service logs` 检查启动错误。

常用 Make 目标和变量如下：

| 目标或变量 | 默认值 | 说明 |
| --- | --- | --- |
| `swarm_check` | - | 检查 Docker、socket、Swarm active 状态和 manager 权限 |
| `swarm_init` | - | 执行 `swarm_check`，创建 overlay 网络并确保 Master 镜像存在 |
| `swarm_master` | - | 创建或重建 Master service |
| `swarm_clean` | - | 只删除与 `SWARM_MASTER_SERVICE` 同名的 Master 服务 |
| `SWARM_IMAGE` | `ghcr.nju.edu.cn/xs-mlvp/ucagent:latest` | Master 和子 Agent 使用的容器镜像 |
| `SWARM_NETWORK` | `ucagent_net` | attachable overlay 网络名 |
| `SWARM_MASTER_SERVICE` | `ucagent_master` | Master service 名称和容器内回连地址 |
| `SWARM_MASTER_PORT` | `8800` | Master Web 容器内监听端口和发布端口 |
| `SWARM_MASTER_PERSIST` | `/tmp/ucagent_master` | manager 上的持久化目录 |
| `SWARM_MASTER_HOST` | 自动推导 | HTTP 就绪探测和浏览器访问使用的主机名或 IP |
| `SWARM_MASTER_WAIT_SECONDS` | `300` | 等待 service 达到 1/1 且 Master API 响应的秒数；正整数 |
| `SWARM_DOCKER_SOCK` | `/var/run/docker.sock` | Master 创建子 Agent service 使用的 Docker socket |
| `UCAGENT_MASTER_SOURCE` | 空 | 可选的宿主机源码目录，挂载到 Master 和子任务的 `/UCAgent` |
| `ARGS` | 空 | 追加到 Master CLI 的 UCAgent 参数 |

该目标显式传入 `SWARM_MASTER_PERSIST`（默认是 manager 上的 `/tmp/ucagent_master`），用来覆盖裸 CLI 的 `./workspace` 默认值。通过 **Launch** 选择 Single 和 `docker_swarm` 发起任务。长期运行时，建议为 Master 指定专用目录，例如：

```bash
sudo mkdir -p /srv/ucagent/master
sudo chown "$USER" /srv/ucagent/master

make swarm_master \
  SWARM_MASTER_PERSIST=/srv/ucagent/master \
  SWARM_MASTER_HOST=192.168.10.11
```

`SWARM_MASTER_HOST` 用于 HTTP 就绪探测和最后打印的浏览器地址，应设置为运行 Make 的主机与浏览器都能访问到的 manager IP 或 DNS 名称（使用 Colima 的 host 发布模式时默认为 `127.0.0.1`；使用远程 Docker context 或其他拓扑时请显式指定）。Master 与子 Agent 在 overlay 网络中通过服务名 `ucagent_master:8800` 通信，不要将 `SWARM_MASTER_HOST` 填作子 Agent 的内部回连地址。

启动时需要调整默认 backend 或其他 CLI 参数时，通过 `ARGS` 追加：

```bash
make swarm_master \
  SWARM_MASTER_HOST=192.168.10.11 \
  ARGS="--override launch.default_args.backend=codex --override launch.default_args.mcp_server_no_file_tools=True"
```

这个示例选择 `codex` 作为子 Agent 的 backend；保留 Launch 默认启用的 MCP，关闭其中的文件工具。所选 CLI 及其认证须在任务容器内可用。

命令成功后会打印两种地址：

- `http://ucagent_master:8800`：只适用于同一 overlay 网络中的容器。
- `http://192.168.10.11:8800`：浏览器访问地址，应使用实际输出的 manager 地址。

在 Launch 选择 **Single** 和 **Docker Swarm**，选好工作流，标记 RTL 和验证需求，再点击 **Launch Task**。准备完成后，Swarm 任务 `ucagent-<task-id>` 通过 `ucagent_master:8800` 注册回 Master。各可调度节点都需要任务镜像和 overlay 网络。

默认 `use_zip_workspace: false`，容器按绝对路径挂载任务目录。请确保所有可调度节点在该路径访问同一份数据，或将任务限制在已有该挂载的节点。仅在 manager 本机创建目录无法供其他 worker 使用。UVS 的路径要求见[仿真器指南](15_simulators.md#uvs)。

启动编号任务时，若管理根下有 `.ucagent/setting.yaml`，Master 会按相同绝对路径只读挂载该文件。请在各可调度节点提供普通文件，避免使用符号链接。设置中引用的其他文件和插件目录若不在已有挂载内，请通过 `launch.cluster.extra_mounts` 单独提供，避免暴露整个管理根和 Master 数据库。

## 6. 验证 service 和任务

在 manager 上查看 Master：

```bash
docker service ls
docker service ps ucagent_master --no-trunc
docker service logs -f ucagent_master
```

Master Web 启动任务后，使用任务详情中的 service 名称检查子 Agent：

```bash
docker service ls --filter name=ucagent-
task_service=ucagent-task-1  # 替换为任务详情中的实际名称
docker service ps "$task_service" --no-trunc
docker service logs -f "$task_service"
```

如果任务一直没有进入运行状态，先查看 `docker service ps ... --no-trunc` 的报错，再确认目标节点能否拉取 `SWARM_IMAGE`、是否连通 overlay 网络，以及工作区同步和挂载配置是否正确。Master 的 **Tasks** 页面也会保存 stdout/stderr 和 Swarm service 状态。

看到 service 达到 `1/1` 且子 Agent 注册成功，说明部署链路已经打通；要确认任务是否真正完成，还需核对验证阶段的推进、最终状态以及工作区内的测试报告和产物。

## 7. 更新、停止和清理

重复执行 `make swarm_master` 会删除同名 Master 服务后重新创建它，保留持久化目录。结束演练时，先确认并单独删除本次任务服务，再删除 Master：

```bash
docker service ls
task_service=ucagent-task-1  # 替换为本次演练的实际服务名
docker service rm "$task_service"
make swarm_clean
```

`make swarm_clean` 只按完整服务名匹配 `SWARM_MASTER_SERVICE`，默认值为 `ucagent_master`。若部署时改过名称，清理时使用同一名称，例如 `make swarm_clean SWARM_MASTER_SERVICE=lab_master`。服务不存在时正常返回。任务服务、独立容器、网络和持久化目录均保留。

测试集群不再使用时，在各节点执行：

```bash

# worker 节点
docker swarm leave

# 最后处理 manager；单 manager 集群需要强制离开
docker swarm leave --force
```

## 8. 常见问题

### `make swarm_master` 报 Swarm is not active

在当前 Docker context 上执行 `docker info` 和 `docker node ls`。该命令必须在
active 的 manager 节点执行；worker 不能创建 Master service。

### overlay 网络已存在但类型不对

Makefile 要求 `ucagent_net` 的 driver 为 `overlay`、scope 为 `swarm`。检查：

```bash
docker network inspect ucagent_net
```

删除或改用其他网络名后重试：

```bash
make swarm_master SWARM_NETWORK=ucagent_verification_net
```

### Master Web 能打开，但 Launch 任务无法启动

确认所有可调度节点都能拉取 `SWARM_IMAGE`，并检查 Master service 是否挂载了
可用的 Docker socket：

```bash
docker service ps ucagent_master --no-trunc
docker service logs ucagent_master
```

如果使用了 `UCAGENT_MASTER_SOURCE`，确认任务节点上有同一路径的源码。若任务需要
访问额外的本地工具或目录，在 Master 的 `launch.cluster.extra_mounts` 中声明
`source` 和 `target`；来源路径须能被 Master 进程看到，并存在于每个可能的任务节点。

### 子 Agent 已注册，但验证阶段没有推进

先查看 **Tasks** 页输出，并检查子 Agent 容器内所选 backend 的认证状态，确认模型所需的环境变量或凭据已经正确注入任务容器（Master Web 能打开或 Swarm service 显示 `1/1` 只说明容器已启动，后续推进还取决于模型调用和阶段验证）。

### 浏览器无法访问打印的地址

使用 manager 的可达 IP 或 DNS 重新执行：

```bash
make swarm_master SWARM_MASTER_HOST=192.168.10.11
```

将地址换成浏览器可达的地址，并检查主机防火墙和云安全组是否放行 TCP `8800`。
只有在发布端口可从浏览器主机的本地回环访问时才使用 `127.0.0.1`。
