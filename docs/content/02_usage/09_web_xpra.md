
# Xpra 图形应用与交互式 Console

CMD WebUI 可以通过 Xpra 在浏览器中显示服务端的图形应用，也可以通过图形终端运行交互式命令。Agent Dashboard 的 **Xpra** 按钮打开会话管理页；点击 **Create session** 弹出创建窗口；每个会话的 **Open** 链接直接打开应用显示页。显示页使用 UCAgent 的界面，复用官方 HTML5 客户端的协议和渲染库，不再展示官方的连接表单。

会话属于创建它的 CMD 服务，不会发现、接管或删除同机其他用户或服务启动的 Xpra 会话。Xpra 连接独立于 Web Terminal 和 Web Console，可与同一个 Agent 启动的任一种终端模式共用。

## 安装与启动条件

在运行 CMD 服务的环境中安装 Xpra 服务端、X11 服务支持、虚拟显示程序（如 Xvfb）及官方 [xpra-html5](https://github.com/Xpra-org/xpra-html5) 客户端资源。Console 模式还需要图形终端，默认是 `xterm`。服务端需支持 `seamless` 模式和私有 Unix socket 上的 HTML5 服务；集成测试使用本机安装的版本。

CMD 服务和目标应用可部署在具备上述依赖的 Linux 主机或 Docker 容器中，用户通过浏览器访问会话管理页和应用显示页。浏览器回归测试支持 Chromium 和 WebKit，也可指定本机的 Chrome 验证直连及 Master 代理访问。

CMD 服务缺少 Xpra 时仍可启动，其他 API 继续可用。管理页会显示缺少程序或资源的提示。`status` 接口检查可执行程序、版本及显式配置的资源路径；实际创建会话时进一步检查服务端和 HTML5 服务是否能够启动。

Xpra 沿用 CMD 服务的认证设置。通过 Master 进入时直接打开任务的 **Xpra** 页面。要为受管任务指定独立访问地址和密码，请在启动参数中加入以下选项。

```text
--cmd-api --cmd-listen 127.0.0.1:8765 --cmd-password-file ./cmd.password
```

直接访问 `http://127.0.0.1:8765/api/xpra/` 时，使用与其他 CMD API 相同的 Basic 认证（未配置密码时允许无密码访问）；HTML5 页面、静态资源和 WebSocket 同样遵守这一策略，且密码不会写入连接 URL。登录管理页后点击 **Open**，界面会根据 URL 中的会话 ID 自动校验权限并连接，无需再填 Xpra 主机、端口或账号密码；未登录的新浏览器访问时，仍需先完成当前入口的认证。

由于部分浏览器不会在 WebSocket 握手中携带页面的 Basic 认证头，显示页每次连接前都会通过已认证的 HTTP 请求获取一个有效期为 5 分钟的连接 Cookie（设置了 HttpOnly、SameSite=Strict，HTTPS 下附带 Secure）。该 Cookie 仅限当前会话与代理路径的 WebSocket 使用，无法访问管理接口或其他会话；连接建立后即使 Cookie 过期也不会断开，重连时会自动重新签发。命令行 WebSocket 客户端仍可直接传 Basic 认证头。

## 配置

将以下设置放入 UCAgent 配置文件；字段从当前生效的配置读取，修改文件后重启运行 CMD 服务的 UCAgent：

```yaml
services:
  cmd:
    xpra:
      executable: xpra
      max_sessions: 5
      terminal_command: [xterm, -e]
      html_dir: null
      startup_timeout: 20
      shutdown_timeout: 5
      presets:
        - label: Terminal
          name: Terminal
          mode: console
          command: bash -l
          cwd: .
          env: {}
          idle_timeout: -1
        - label: Browser
          name: Browser
          mode: gui
          command: chromium --no-first-run --no-default-browser-check about:blank
          cwd: .
          env: {}
          idle_timeout: -1
        - label: Codex
          name: Codex
          mode: console
          command: codex
          cwd: .
          env: {}
          idle_timeout: -1
        - label: OpenCode
          name: OpenCode
          mode: console
          command: opencode
          cwd: .
          env: {}
          idle_timeout: -1
        - label: Qwen Code
          name: Qwen Code
          mode: console
          command: qwen
          cwd: .
          env: {}
          idle_timeout: -1
```

| 字段 | 用途 |
| --- | --- |
| `executable` | Xpra 程序名或可执行文件路径 |
| `max_sessions` | 同时活动的会话数，默认 5；必须为正整数 |
| `terminal_command` | Console 的图形终端启动参数列表，随后追加应用命令及其参数 |
| `html_dir` | 官方 HTML5 资源目录，必须包含 `index.html`；`null` 让 Xpra 从安装环境查找资源 |
| `startup_timeout` | 等待 HTML5 服务就绪的秒数，必须为正数 |
| `shutdown_timeout` | 等待所属 Xpra 正常停止的秒数，超时后强制回收 |
| `presets` | 创建表单的快捷按钮列表；`[]` 隐藏全部按钮。自定义列表会完整替换默认列表 |

Xpra 使用私有临时目录和 Unix socket，不另外开放 Xpra TCP 端口。会话隔离 Xpra 的系统/用户配置目录，避免其中的监听设置或额外启动命令绕过 CMD 管理；通过上述 UCAgent 配置调整本功能。

## 创建快捷按钮与 Code Agent

点击 **Create session** 打开创建弹窗后，表单默认提供 **Terminal**、**Browser**、**Codex**、**OpenCode** 和 **Qwen Code** 五个快捷按钮。点击按钮会自动填充名称、模式、命令、工作目录、环境变量和空闲超时（按钮本身不会启动会话或占用配额），确认或按需修改后再点击 **Create session** 即可启动：

- **Terminal**：以 Console 模式启动 `bash -l`，通过配置的图形终端显示交互式 shell（也可改为 `zsh -l` 等已安装的 shell）。
- **Browser**：以 GUI 模式启动 `chromium --no-first-run --no-default-browser-check about:blank`（也可改为实际浏览器路径或 Firefox 等）。浏览器运行在 CMD 服务所在环境中，使用的网络与文件也来自该环境。

配置 `presets` 时，每项必须填写 `label`（按钮文字）和 `command`；其余字段与创建接口一致（`name` 默认空字符串，`mode` 默认 `gui`，`cwd` 默认 `.`，`env` 默认 `{}`，`idle_timeout` 默认 `-1`）。Code Agent 预设应显式设置 `mode: console`，以便在图形终端中运行交互界面；命令可换成可执行文件绝对路径或追加参数，工作目录需位于 workspace 内。

`codex`、`opencode`、`qwen` 必须安装在 **CMD 服务实际运行的环境** 中并可在其 PATH 中找到（若 CMD 运行在容器内，容器不会自动复用主机上安装的 CLI）。快捷按钮使用交互式启动命令，CLI 自身的首次登录、模型配置和授权仍由该 CLI 完成；缺少对应命令时，创建接口和页面会提示安装或修正路径。

由于预设参数会通过已认证的 API 下发给浏览器展示和编辑，请勿在预设命令或 `env` 中写入 API 密钥、令牌或密码——应将凭据配置在 CMD 运行环境中由子进程继承。快捷按钮也不会修改 Code Agent 的登录配置或审批选项。

预设列表即使在缺少 Xpra 或目标 CLI 时仍可读取。格式无效时，页面显示配置错误，手动创建表单继续可用。

## API

全部接口统一使用 `/api/xpra/` 前缀。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/xpra/` | 会话管理页面 |
| GET | `/api/xpra/status` | 程序可用性、版本、Console 终端可用性和诊断 |
| GET | `/api/xpra/presets` | 返回 `{"presets": [...]}`，供创建页填充参数；沿用 CMD／Master 认证 |
| GET | `/api/xpra/sessions` | 所属会话列表、活动数量、最大数量 |
| POST | `/api/xpra/sessions` | 创建会话；HTML5 服务就绪后返回 201 |
| GET | `/api/xpra/sessions/{id}` | 单个会话详情、最近错误和有长度限制的日志 |
| DELETE | `/api/xpra/sessions/{id}` | 停止并删除所属会话 |
| POST | `/api/xpra/sessions/{id}/connect` | 检查会话并签发或刷新当前浏览器的连接 Cookie，成功返回 204；仍需 CMD／Master HTTP 认证 |
| GET | `/api/xpra/sessions/{id}/view` | 自动连接的 HTML5 显示页面 |
| GET / HEAD | `/api/xpra/sessions/{id}/client/{path}` | UCAgent 应用显示界面及官方协议、渲染资源 |
| WebSocket | `/api/xpra/sessions/{id}/client/` | 画面、键鼠及客户端协议交互 |

创建 GUI 会话：

```bash
curl -u :your-password \
  -H 'Content-Type: application/json' \
  -d '{"name":"Clock","mode":"gui","command":"xclock","cwd":".","env":{}}' \
  http://127.0.0.1:8765/api/xpra/sessions
```

创建 Console 会话使用相同接口和字段，例如：

```json
{
  "name": "Interactive shell",
  "mode": "console",
  "command": "bash -l",
  "cwd": ".",
  "env": {"TERM": "xterm-256color"},
  "idle_timeout": 300
}
```

启动 GUI 或 Console 会话时，`command` 必填；`mode` 默认为 `gui`，`name` 留空时使用启动程序名称（Console 模式为配置的图形终端）。`cwd` 默认是工作区根目录，`env` 默认是空对象。工作目录必须存在且位于工作区内，符号链接不能指向外部目录。

波形查看器也使用这个创建接口。它单独提交 `wave_meta`，由服务端根据波形元数据启动查看器，无需再传 `command`。

命令按引号拆分为参数，不自动解释 shell 表达式。需要管道、重定向或 shell 初始化时明确提交 `bash -lc 'your command'`。Console 模式将拆分后的参数追加到 `terminal_command` 后；GUI 模式直接启动应用。

会话包含 `id`、`name`、`mode`、`command`、`cwd`、`idle_timeout`、`status`、`created_at`、`viewer_path` 和 `last_error`；详情还包括最多 200 条输出的 `log_tail`。`viewer_path` 相对于当前 `/api/xpra/` 基址解析。`created_at` 是 Unix 时间戳。环境变量值不会作为会话字段返回，已知凭据及提交的环境变量值会在捕获日志中遮盖。

## 覆盖率报告与 Xpra

从 UCAgent 工作区浏览器打开 `RunToffee` 返回的 `vendor-coverage.html`，再通过原生查看器链接进入 `native-viewers.html`。Verdi 和 UVS 按钮分别通过 Xpra 启动 `verdi` 和 `uvd`，使用生成报告时记录的数据库绝对路径。CMD 服务环境须安装相应查看器，并能访问这些路径。Verilator 行覆盖率直接在 `coverage.html` 中查看。

## 显示页操作

点击 **Open** 后直接进入应用显示页。Console 默认铺满可用区域，GUI 则保留应用自身的窗口尺寸和调整能力；顶部栏会显示实时连接状态，并提供 **Reconnect**、**Full screen**、**Sessions**、**Exit** 以及窗口切换列表（最小化的窗口可从该列表恢复）。

- **复制与粘贴（Console）**：拖动鼠标选中文本后，右键选择 **Copy selection** 复制到本地剪贴板（菜单打开不会改变当前选区，未选中时复制按钮不可用），右键选择 **Paste** 粘贴进终端；也支持 `⌘C` / `⌘V` 与 `Ctrl+Shift+C` / `Ctrl+Shift+V`（普通 `Ctrl+C` 仍用于中断终端进程）。如果浏览器弹出剪贴板权限提示请点击允许；在普通 HTTP 环境或权限受限时，系统会自动打开手动复制/粘贴窗口。也可以直接选 **Paste text…**，在本地文本框粘贴后点击 **Paste into terminal**（提交前不会发送给远端，发送时按原文传入，其中的换行可能触发终端执行）。
- **右键菜单行为**：在 Console 中按住修饰键（Shift、Control、Command 或 Alt）再右键，会把右键事件直接交给远端应用处理；GUI 模式下应用区域内的右键始终交给远端应用，不弹出浏览器菜单（顶部导航栏和按钮仍保留浏览器默认右键菜单）。
- **退出、刷新与重连**：点击 **Exit** 并确认后会停止应用、删除当前 session 并返回会话管理页（退出过程中会暂停自动重连，失败时可查看原因并重试）；若只是关闭浏览器标签页，则按该 session 的 `idle_timeout` 决定是否保留应用。刷新页面会重新鉴权并自动重连，临时断线时最多自动重试 5 次（也可点击 **Reconnect** 手动重连）；若会话已退出、被删或权限不足，页面会直接显示原因与操作提示。初次连接不会读取本地剪贴板或申请音频权限，剪贴板访问只在用户触发复制/粘贴时进行。
- **单客户端控制权**：同一会话同一时间只能由一个客户端控制。新打开的显示页会自动抢占原连接，原页面会停止重连并提示 **Session opened in another client**，同时提供 **Take back** 按钮用于抢回控制权（直连、Master task 代理与 agent 代理均遵循此规则）。

## 生命周期与错误处理

状态包括 `starting`、`running`、`stopping`、`exited` 和 `failed`。启动中、运行中、停止中的会话都占用活动名额；已退出或启动失败的会话不占用名额，仍可查看日志或删除记录。

创建会话时可传入整数秒的 `idle_timeout`：

- `-1`（默认）表示永不超时；正整数表示连续无客户端连接达到该秒数后自动退出应用（`0`、其他负数、非整数或超过 `4294967` 均为无效值）。
- 计时在会话服务就绪且无客户端时启动，有客户端连接时取消（抢占期间新客户端会接续保持），最后一个客户端断开后重新计时；只要有客户端保持连接，即使没有键鼠操作也不会超时。管理页轮询、查看详情和加载资源不计入客户端连接。

空闲超时退出后，列表会保留 `exited` 记录供查看日志或删除，但活动名额与进程资源均已释放。设置为 `-1` 时关闭浏览器或断网不会终止应用；有限超时在到期前重连即可恢复。应用退出、删除会话、停止 CMD 服务或正常退出 UCAgent 时，都会清理所属 Xpra 进程、子进程和临时资源；服务重启后不会自动恢复旧会话。

接口失败通过 `detail` 返回结构化诊断：

```json
{
  "detail": {
    "error_code": "XPRA_SESSION_LIMIT",
    "message": "The maximum number of active Xpra sessions has been reached.",
    "next_action": "Delete an unused session or increase services.cmd.xpra.max_sessions."
  }
}
```

| 状态码 | 典型原因 | 操作 |
| --- | --- | --- |
| 401 | 缺少或错误的 CMD / Master 凭据 | 使用当前入口的认证信息 |
| 404 | 会话不存在或已删除 | 刷新列表并打开现有会话 |
| 409 | 达到容量上限或创建被停止操作取消 | 删除空闲会话，或重试创建 |
| 422 | 命令、工作目录、环境变量或请求字段无效 | 按诊断修正输入 |
| 502 | 无法连接所属 Xpra 上游 | 查看会话状态和日志，再重连 |
| 503 | 程序、终端、HTML5 资源或服务端能力缺失；会话不在运行 | 按诊断安装/配置运行条件，或创建新会话 |
| 504 | 启动未在期限内完成 | 查看日志，修复显示环境，必要时调整启动等待时间 |

创建失败会返回可查询的 `session_id` 和日志；提交参数本身无效或程序不存在时，可能尚未分配会话 ID。管理页和显示页直接展示错误原因与下一步操作。

## Master 代理与现有终端

通过现有 Master CMD 代理访问时，在上述地址前增加 `/task/{task_id}/cmd` 或 `/agent/{agent_id}/cmd`，例如：

```text
/task/{task_id}/cmd/api/xpra/
/agent/{agent_id}/cmd/api/xpra/sessions/{id}/view
```

管理页、HTML5 资源和 WebSocket 使用同一代理前缀。浏览器使用 Master 认证，Master 为上游 CMD 连接提供对应凭据。HTTPS 页面自动使用 WSS，部署到外部反向代理后应继续允许 WebSocket Upgrade。

Agent 通过实际注册和心跳向所连接的 Master 更新 CMD 代理凭据；Master 在内存中用于 HTTP/WebSocket 转发，不在 Agent 列表、详情或持久化的 Agent 快照中返回或保存该密码。Master 重启后由新的心跳恢复凭据。

现有终端保持独立服务的 `/ws`，Master 保持 `/terminal/ws` 和 `/web-console/ws`。Xpra 使用 CMD 下的 `/api/xpra/sessions/{id}/client/`，删除、刷新或重连 Xpra 不会接管终端连接，也不会终止终端进程。

## 完整运行环境集成测试

在安装了项目完整依赖、picker、Verilator、Xpra 服务端、官方 HTML5 资源、Xvfb、xterm 和 xclock 的 Linux 环境中，可运行：

```bash
UCAGENT_RUN_XPRA_INTEGRATION=1 python -m pytest -q tests/test_api_xpra_full_runtime.py
```

该测试先用 Picker 和 Verilator 从 Adder RTL 导出并编译真实 DUT 包，再通过 UCAgent CLI 加载默认工作流，依次验证 Web Terminal、Web Console 模式与 CMD API、Xpra 的共存表现——包括真实 Console 命令执行、终端输入输出、心跳注册后的 Master 认证代理、GUI/Console 会话的创建与删除，以及正常退出 UCAgent 后的进程清理。

测试不发起模型请求；仅在显式设置环境变量时运行，普通单元测试不要求本机安装 Xpra 服务端。

## 运行工作区与历史副本

从运行中的 Sub 打开 Xpra 时，默认目录与相对工作目录均在该 Sub 实际使用的共享或独立工作区内解析。Sub 只能访问本次尝试创建的会话，父 Super 可管理所属会话。重试后请从 Agents 重新进入。从 History 选择 **Open copies in Xpra**，服务会在临时目录中复制已保存文件或通过摘要校验的验收产物，不启动验证工作流。对临时副本的修改不回写归档。工具仍以服务账户的权限执行，工作目录不提供操作系统级沙箱。提供历史页面的 Global 或 Master 停止时释放查看进程和临时副本。
