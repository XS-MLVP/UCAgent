
## Web API：CMD API 与 Master 集中管理面板

UCAgent 内置了两套独立的 Web API 服务，均基于 FastAPI + uvicorn，支持 TCP 与 Unix Socket 双监听：

| 服务 | 命令 | 默认地址 | 用途 |
|------|------|---------|------|
| **CMD API** | `cmd_api_start` | `http://127.0.0.1:8765` | 单 Agent 控制与查询 |
| **Master API** | `master_api_start` | `127.0.0.1:8800` | 多 Agent 集中管理；本机浏览器访问 `http://127.0.0.1:8800` |

---

## 一、CMD API Server — 单 Agent REST 接口

### 启动

在自行管理服务的独立实例中执行。受管任务由 Master 启动并维护 CMD API。

```
cmd_api_start                          # TCP 127.0.0.1:8765 + Unix Socket（默认）
cmd_api_start 0.0.0.0 9000             # 自定义 TCP 地址
cmd_api_start --sock /run/uc.sock      # 自定义 Unix Socket 路径
cmd_api_start --sock none              # 仅 TCP，不启用 Socket
cmd_api_start --no-tcp                 # 仅 Unix Socket
```

也可用 `--cmd-api` 随 Agent 启动。在本仓库根目录执行以下命令。

```bash
ucagent run examples/Adder --root output/webapi_Adder --app toffee-ut --ui console --no-loop --override runtime_options.agent_model_enabled=False --cmd-api
```

记录启动时打印的完整任务目录和 `cmd_api` 地址。以下示例以 `output/webapi_Adder/task-1@Adder@toffee-ut@ut` 为例，请替换为实际路径。后文的 `8765` 也换成实际端口，按配置提供认证。已有实例运行时直接使用该服务。重新启动前先停止该执行并确认已退出。

### 查看状态 / 停止

```
cmd_api_status    # 显示实际 TCP 和 Unix socket 监听地址
cmd_api_stop      # 仅限自行管理服务的独立实例
```

需要认证时，可用 `cmd_api_start --passwd your-password` 启动；`curl` 使用 `-u :your-password` 访问受保护的接口，包括通过 Unix socket 的请求。

### 可用接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/status` | Agent 运行状态 |
| GET | `/api/tasks` | 当前阶段与阶段列表 |
| GET | `/api/task/{index}` | 指定阶段详情 |
| GET | `/api/mission` | JSON 形式的 Mission 进度（`?strip_ansi=true` 去掉阶段文本中的 ANSI 颜色） |
| GET | `/api/cmds[?prefix=]` | 已注册命令及补全候选 |
| GET | `/api/help[?cmd=]` | 指定命令的帮助文档 |
| GET | `/api/tools` | 工具列表 |
| GET | `/api/changed_files[?count=10]` | 最近修改的输出文件 |
| POST | `/api/cmd` | 提交单条命令 `{"cmd": "..."}`，返回 `operation_id` |
| POST | `/api/cmds/batch` | 按顺序执行命令 `{"cmds": [...]}`，返回批次 `operation_id` |
| GET | `/api/operations/{operation_id}` | 查询操作状态、结果或错误 |
| GET | `/docs` | Swagger UI（交互式文档） |

### 使用 Unix Socket 访问

```bash
# 使用 cmd_api_status 返回的实际 sock 路径；下例是 8765 端口的默认路径
sock=/tmp/ucagent_cmd_8765.sock

# 查询 Agent 状态
curl --unix-socket "$sock" http://localhost/api/status

# 发送命令
curl --unix-socket "$sock" \
     -X POST http://localhost/api/cmd \
     -H 'Content-Type: application/json' \
     -d '{"cmd": "pwd"}'

# 查看 Swagger 文档
curl --unix-socket "$sock" http://localhost/docs
```

### 使用 TCP 访问

```bash
# 获取 Mission 进度（带 ANSI 颜色）
curl http://127.0.0.1:8765/api/mission

# 获取 Mission 进度（去除 ANSI 颜色，仍返回 JSON）
curl "http://127.0.0.1:8765/api/mission?strip_ansi=true"

# 批量发送命令
curl -X POST http://127.0.0.1:8765/api/cmds/batch \
     -H 'Content-Type: application/json' \
     -d '{"cmds": ["ls", "pwd"]}'
```

将命令响应中的 `operation_id` 代入 `GET /api/operations/{operation_id}` 查看执行结果。

---

## 二、Master API Server — 多 Agent 集中管理

多个 Agent 通过心跳注册到同一个 Master，Master 提供统一的 Web 面板查看状态并管理任务。任务创建、权限和代理访问见 [Web Master 使用指南](../../docs/content/02_usage/07_web_master.md)。

### 架构

```
Agent A ──┐
Agent B ──┼──▶  POST /api/register（心跳）──▶  Master API Server
Agent C ──┘                                         │
                                                    ├── GET  /         (Web 面板)
                                                    ├── GET  /api/agents
                                                    └── DELETE /api/agent/{id}
```

### 启动 Master

在独立实例的终端中运行以下命令。受管子任务不能再启动 Master，请在管理根使用 `master`。

```
master_api_start                       # 默认 127.0.0.1:8800 + Unix Socket
master_api_start 127.0.0.1 9900          # 自定义端口
master_api_start --sock none           # 仅 TCP
master_api_start --no-tcp              # 仅 Unix Socket
master_api_start --timeout 60          # 心跳超时阈值改为 60 秒（默认 30）
```

或使用命令行参数直接开启 Master：

```bash

# 最简：管理目录默认持久保存到 ./workspace，不需要 DUT
ucagent master

# 指定监听地址
ucagent master --listen 127.0.0.1:9900

# 选择独立的管理目录
ucagent master web_management
```

> 在 **Launch** 创建 Single 或 Multi 任务。**Task** 自动展示同一管理根下已执行的编号 Single 和 Global 启动的 Super。CLI 和 Web 的目录与恢复规则见[任务工作区](../../docs/content/02_usage/15_workspaces.md)，操作步骤见[Web Master 指南](../../docs/content/02_usage/07_web_master.md)。

### Web 面板

Master 启动后，在浏览器访问 `http://<host>:8800/` 即可看到实时 Web 面板，支持：

- 统计卡片：在线 / 离线 Agent 数量、任务完成情况
- 可搜索 / 过滤的 Agent 列表（ID、Host、Mission、Stage 等）
- 点击 **Detail** 查看单个 Agent 完整信息，含 ANSI 彩色任务进度
- 点击 **↻ Refresh** 手动拉取最新数据（不关闭弹窗）
- Raw JSON 折叠展示
- 批量 / 单个删除 Agent
- 自动每 5 秒刷新

### Master REST 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/` | Web 面板（HTML） |
| GET | `/api/agents` | 分页 Agent 列表（`page`、`page_size`、`q`；`include_offline` 和 `strip_ansi` 默认 `true`） |
| GET | `/api/agent/{id}` | 单个 Agent 详情 |
| DELETE | `/api/agent/{id}` | 删除 Agent；默认阻止原客户端通过后续心跳重新注册，传 `?block_rejoin=false` 可允许 |
| POST | `/api/register` | Agent 注册 / 心跳（由客户端自动调用） |
| GET | `/docs` | Swagger UI |

### 命令行查询已注册的 Agent

在任意 UCAgent 终端中（本地 Master 在线则自动使用）：

```
master_api_list            # 查询在线 Agent 的第一页
master_api_list --all      # 查询第一页，包含离线 Agent
master_api_list --master http://192.168.1.10:8800   # 查询远程 Master
```

查询开启密码保护的远程 Master 时，加 `--passwd`；需要换页时使用 `/api/agents` 的分页参数。

---

## 三、Agent 连接到 Master（心跳客户端）

每个 Agent 端执行以下命令，即开始向 Master 定期发送心跳（默认间隔 5 秒）：

```
connect_master_to 192.168.1.10            # 连接到远程 Master（默认端口 8800）
connect_master_to 192.168.1.10 9900       # 自定义端口
connect_master_to 127.0.0.1 --interval 10 # 10 秒心跳间隔
connect_master_to 127.0.0.1 --id my-agent # 指定 Agent ID
```

命令行参数形式（启动 UCAgent 时自动连接）：

```bash
ucagent resume --path output/webapi_Adder/task-1@Adder@toffee-ut@ut --dut Adder --app toffee-ut --ui console --no-loop --override runtime_options.agent_model_enabled=False \
  --connect-master 192.168.1.10:8800
```

使用注册密钥时，写成 `--connect-master HOST:PORT --connect-key-file ./registration.key`，控制台对应 `connect_master_to host [port] --key access_key`。

断开连接：

```
connect_master_close
```

**删除后重连**：如果 Agent 被手动取消注册，再执行 `connect_master_to` 或重启并传入 `--connect-master`，客户端会显式重新注册。

---

## 四、日志

Master 服务端会在终端打印带时间戳的运行日志：

```
[Master 2026-03-04 15:00:00] Agent 'desktop-xxx' rejoined host=172.27.101.55
[Master 2026-03-04 15:02:00] Agent 'desktop-xxx' went offline (no heartbeat for 42s, host=172.27.101.55)
[Master 2026-03-04 15:03:10] Agent 'desktop-xxx' unregistered by operator
[Master 2026-03-04 15:04:00] Agent 'desktop-xxx' rejoined host=172.27.101.55
```

---

## 五、典型使用场景

### 场景 A：单机调试，通过 REST 控制 Agent

使用第一节记录的编号任务目录和实际监听地址。

```bash
# 启动 Agent 并自动开启 CMD API
ucagent resume --path output/webapi_Adder/task-1@Adder@toffee-ut@ut --dut Adder --app toffee-ut --ui console --no-loop --override runtime_options.agent_model_enabled=False --cmd-api

# 另一个终端：查询 Mission 进度
curl http://127.0.0.1:8765/api/mission

# 发送命令
curl -X POST http://127.0.0.1:8765/api/cmd \
     -H 'Content-Type: application/json' \
     -d '{"cmd": "status"}'
```

### 场景 B：多机分布式，统一监控

仅在受信网络中开放监听。先在管理机准备 `master.password`，在验证机准备 `cmd.password`，两端使用相同的 `registration.key`。各文件只写一行非空内容，并限制读取权限。

```bash
# 机器 A：启动监听 8800 的 Master，保护管理页面和注册接口
ucagent master --listen 0.0.0.0:8800 --password-file ./master.password --key-file ./registration.key

# 每台验证机用各自准备好的工作区连接 Master；替换地址为机器 A 的实际地址
ucagent resume --path output/webapi_Adder/task-1@Adder@toffee-ut@ut --dut Adder --app toffee-ut --ui console --no-loop --override runtime_options.agent_model_enabled=False \
  --cmd-api --cmd-listen 0.0.0.0:8765 --cmd-password-file ./cmd.password \
  --connect-master 192.168.1.10:8800 --connect-key-file ./registration.key

# 在浏览器打开面板
# http://192.168.1.10:8800/
```

### 场景 C：为已运行的托管任务打开 Web Master 面板

`ucagent run` 创建的任务已由对应管理根的 Master 托管（不能在受管子进程内再执行 `master_api_start`）。如需在浏览器查看面板，请直接针对同一管理根启动 Master Web 服务：

```bash
# 1. 启动受管任务
ucagent run examples/Adder --root output/webapi_Adder --app toffee-ut:ut --ui console --no-loop --override runtime_options.agent_model_enabled=False

# 2. 在另一终端为同一管理根打开 Web Master 面板
ucagent master output/webapi_Adder --listen 127.0.0.1:8800
```
