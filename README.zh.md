
# UCAgent（UnityChip Verification Agent）

基于大模型进行自动化 UT 验证的 AI 代理。

[English](README.en.md) | [UCAgent 在线文档](https://ucagent.open-verify.cc)

[![PyPI](https://img.shields.io/pypi/v/ucagent?style=flat-square&logo=pypi&logoColor=white)](https://pypi.org/project/ucagent/)

## 项目简介

UCAgent 专注于芯片设计的单元测试（Unit Test）。它会读取 RTL 和设计规格，自动编写测试用例、运行仿真并整理交付报告，同时用阶段检查保证文档、代码和仿真结果一致。

主要能力：

- 自动推进芯片单元测试流程，支持功能覆盖率与代码覆盖率分析
- 在各阶段检查文档、代码与报告的一致性
- 通过 MCP 接入 OpenCode、Claude Code 等外部 Code Agent
- 提供终端界面（TUI）、多 Agent 协作和 Web 任务管理

> [!TIP]
> RISC-V Summit Europe 2026 UCAgent workshop 的幻灯片、代码和环境见 [tutorial-records](https://github.com/XS-MLVP/tutorial-records)。

## 系统要求

- Linux / macOS，Python 3.11+，Git
- 内存建议 4GB 以上，实际需求取决于 DUT 规模
- 本文示例使用 OpenCode，需完成安装、登录和模型配置。其他 Code Agent 的接入方式见 [MCP 文档](https://ucagent.open-verify.cc/content/01_start/03_mcp_mode/)。
- Adder 构建需要 Picker、Verilator（含 `verilator_coverage`）、CMake、Make、C++ 编译器和 Python 开发头文件。激活下方虚拟环境后，运行 `python -m pip install uc-picker`，并按[安装指南](https://ucagent.open-verify.cc/content/01_start/00_installation/)检查工具链。

以下命令在 Bash 中执行（其他 Shell 可先运行 `bash` 切换），`python3` 须为 3.11 或更高版本。先完成上述 Code Agent 和依赖工具的准备，再启动验证。

想使用 OpenCode 的免费模型，可以先查看本机可用列表，再在启动 UCAgent 的同一终端设置：

```bash
opencode models | grep free  # 筛选名称含 free 的模型，查看当前可选的免费模型 ID
export UC_ENV_CMD_BACKEND_EX_ARGS="-m opencode/deepseek-v4.1-flash-free"  # 使用此免费模型；若列表中没有它，替换为列表中的其他可用模型 ID
```

设置后再启动 UCAgent；新终端需重新设置。

下面 **pip 和源码安装二选一**：直接用发布版验证自己的 DUT 选 pip；想跑仓库里的示例或修改源码，选源码安装。

## 从 pip 安装与使用

### 1. 安装

```bash
python3 -m venv ~/.venvs/ucagent  # 创建独立的 Python 虚拟环境
source ~/.venvs/ucagent/bin/activate  # 激活环境，后续安装和运行都使用它
python -m pip install UCAgent  # 从 PyPI 安装 UCAgent 及其 Python 依赖
ucagent --version  # 显示版本号，检查命令是否安装成功
```

新终端中先执行 `source ~/.venvs/ucagent/bin/activate`。升级使用 `python -m pip install --upgrade UCAgent`。

### 2. 准备 DUT

在自己的项目目录中放好 RTL 和设计规格，例如：

```text
my-project/
└── Adder/
    ├── Adder.v
    └── README.md
```

`README.md` 写明接口、预期行为和验证要求。没有现成 DUT 时，可直接使用[教程中的 Adder 示例](https://ucagent.open-verify.cc/content/01_start/02_normal_mode/)。

### 3. 启动验证

在包含 `Adder/` 的项目目录运行：

```bash
ucagent --agent-mode multi --backend opencode --tui --log  # 打开 Global 对话界面，使用 OpenCode 并记录日志
```

在 Global 对话框输入：

> 对 Adder 进行 ToffeeUT 验证。

在上面的 `my-project/` 中启动后，会自动创建 `workspace/` 项目目录，首个任务的验证结果位于：

```text
my-project/workspace/output/task-000001/workspace/ut_project/
```

其中 `docs/` 保存规格和报告，`tests/` 保存测试，`results/` 保存运行记录和覆盖率；`task-000001` 请替换为实际任务编号。

## 从源码安装与使用

### 1. 下载源码并安装依赖

```bash
git clone https://github.com/XS-MLVP/UCAgent.git  # 下载 UCAgent 源码到当前目录下的 UCAgent 文件夹
cd UCAgent  # 进入仓库根目录，后续源码命令在这里执行
python3 -m venv .venv  # 在仓库内创建独立的 Python 虚拟环境
source .venv/bin/activate  # 激活仓库的虚拟环境
python -m pip install --upgrade pip  # 更新当前虚拟环境的 pip
python -m pip install .  # 从当前源码安装 UCAgent 及依赖，并注册 ucagent 命令
```

以上 Make 命令都在仓库根目录执行；每次新开终端后，先进入仓库并激活 `.venv`。Make 会直接运行本地源码，如果修改了源码并想让系统里的 `ucagent` 命令同步更新，再运行一次 `python -m pip install .` 即可。

### 2. 启动验证

下面验证仓库自带的 64 位加法器 **Adder**：RTL 位于 [examples/Adder/Adder.v](examples/Adder/Adder.v)，接口与验证要求见 [examples/Adder/README.md](examples/Adder/README.md)。两种启动方式使用同一个示例。

```bash
make multi  # 打开 Global 对话界面，等待输入验证任务
```

在 Global 对话框输入：

> 对 examples/Adder 进行 ToffeeUT 验证。

`make multi` 默认在仓库根目录下创建 `workspace/`，首个任务的结果保存在 `workspace/output/task-000001/workspace/ut_project/`（以实际任务编号为准）。运行过程中，在 Global 终端右侧的 Agent 树里点开对应的任务（Super），就能看到它的阶段进度、对话消息和运行日志。

也可以直接以单任务模式运行仓库自带的 Adder：

```bash
make test_Adder  # 准备 workspace/Adder 并自动开始 Adder 单任务验证
```

这两个入口默认都走 OpenCode。注意 `make test_Adder` 会重新复制输入文件，但不会清空已有阶段进度；想从头重跑请换一个空工作区，想保留现有输入直接续跑则执行 `make continue_Adder ARGS='--tui --loop'`。此外，示例 Adder 的位宽是故意写错的，如果看到用例失败，记得核对逐例结果和 CASE 报告，区分这是 DUT 本身的缺陷，还是环境、构建或仿真器配置问题。更多 Make 目标请运行 `make help`。

## 工作流选择

工作流规定验证阶段、产物和验收标准。首次使用推荐 **ToffeeUT**：从 RTL 和规格开始，完成验证规划、测试环境与用例编写、仿真、覆盖率分析和报告交付。

安装包内置以下常用工作流：

| 工作流 | 用途 |
| --- | --- |
| `toffee-ut:ut` | 新 DUT 的完整 UT 验证 |

当前源码默认将新单任务指向 `toffee-ut:ut`（可通过用户配置覆盖）；pip 发布版以安装后的帮助输出为准。使用 Global 时，模型会根据对话意图挑选工作流，上面的提示词已经显式指定了 ToffeeUT。

pip 用户可以通过 `ucagent --list-apps` 查看可用应用，单任务通过 `--application 应用ID:工作流名` 指定；源码仓库的 Make 入口则通过 `APPLICATION` 变量传入：

```bash
make test_Adder APPLICATION=toffee-ut:ut  # 显式选择 ToffeeUT 工作流运行 Adder
```

Formal、RTL2Spec、DesignWithPPA、ACT4 等扩展在源码仓库中提供，不随框架 wheel 分发。其他工作流及其输入要求见[按任务选择应用](https://ucagent.open-verify.cc/content/04_case/applications/)。

排查编译和仿真环境时，可用仓库的[回归脚本](examples/ToffeeUT/README.md)执行预先写好的测试。仿真器配置和报告位置见[仿真器指南](https://ucagent.open-verify.cc/content/02_usage/15_simulators/)。

## 查看结果与继续任务

默认情况下，ToffeeUT 的结果存放在启动命令所在目录的以下位置（如果选择了其他工作流或自定义了工作区和输出目录，以实际路径为准）：

- **Global 任务：** 结果位于 `workspace/output/task-*/workspace/ut_project/`。
- **`make test_Adder`：** 结果位于 `workspace/Adder/ut_project/`。

其中 `docs/` 保存规格与交付报告，`tests/` 保存测试，`results/` 保存运行记录和覆盖率。详细说明见[结果分析](https://ucagent.open-verify.cc/content/01_start/06_summary/)。

Global 中输入“继续任务 task-000001”（替换为实际任务 ID）可恢复暂停任务。单任务控制台使用 `task_status` 查看进度，`loop` 继续。

需要换个新项目时，指定另一个目录即可：pip 用户运行 `ucagent workspace_B --agent-mode multi --backend opencode --tui --log`，源码用户运行 `make multi MULTI_WORKSPACE=workspace_B`。如果仍传入原 workspace，则会继续上次的任务。

## TUI 界面与基本操作

### Global 首页与任务界面

`make multi` 或前面的 pip 启动命令会打开 **Global 首页**：在对话区输入验证需求，右侧 Agent 树显示任务及其状态。点击 Super（任务负责人）或 Sub（子任务执行者）查看执行详情，按 `Esc` 返回上一级；切换页面不会停止任务。

单任务及 Super/Sub 的执行界面主要包含：

- **Mission（左侧）：** 阶段进度、文件变更和工具调用；Super 还会显示 Sub 列表。
- **Messages（右侧）：** 当前 Agent 的模型回复、工具调用和返回结果。
- **Console（下方）：** 运行日志、命令输出和命令输入框。

阶段颜色：默认文字颜色表示待执行，🔴 红色表示当前阶段，🟢 绿色表示已完成，🟡 黄色表示跳过。阶段旁的 `*` 表示额外检查：🔵 蓝色为失败后 LLM 建议，🟢 绿色为通过后 LLM 复核，🔴 红色为人工检查。

### 常用快捷键

- `Ctrl+左/右`：调整左右面板宽度，也可用鼠标拖动分隔条。
- `Ctrl+上/下`：调整执行界面的 Console 高度。
- `Tab`：补全 Console 命令；`↑/↓`：浏览命令历史。
- `PageUp / PageDown`：翻阅 Console 输出，翻到末尾恢复跟随。单任务输入行获焦时，`Esc` 会清空草稿；帮助打开时先关闭帮助。
- `F1` / `Ctrl+T`：在执行界面查看快捷键 / 切换主题。
- `Ctrl+C`：在 Global 首页取消当前请求，在单任务界面请求取消前台操作，在 Super 页面请求暂停任务。Sub 需返回所属 Super 操作。
- `Ctrl+Q`：在首页或单任务 TUI 返回 Console，任务继续运行；在 Super/Sub 页面返回上一级。

### 常用交互命令

在 **Global 对话框**中直接描述任务，也可输入 `/agents` 查看 Agent 状态、`/help` 查看命令。输入 `/quit` 退出 Global 并回收子进程。

在 **单任务或 Super 的 Console** 中，`task_status` 查看阶段进度，`status` 查看运行统计，`tool_list` 列出工具，`loop` 继续任务，`help` 查看命令。单任务 TUI 中输入 `q` 返回普通 Console，输入 `tui` 可重新进入界面；结束整个单任务实例使用 `shutdown`。

更多操作见 [TUI 使用说明](https://ucagent.open-verify.cc/content/02_usage/04_tui/)和 [Global Agent 指南](https://ucagent.open-verify.cc/content/02_usage/13_global_agent/)。

## 通过 Web 界面管理任务

pip 安装后运行：

```bash
ucagent --as-master-persist --as-master  # 启动 Web 管理服务，项目保存在 ./workspace
```

源码仓库中运行：

```bash
make as_master_persist  # 从源码启动同一 Web 管理服务
```

浏览器访问 `http://localhost:8800`，进入管理页面。

### 基本操作

1. 打开 **Projects**，填写项目 workspace；新项目选择 `multi`，Backend 填 `opencode`，点击 **Create / open project**。已有 CLI 项目可填写原工作区路径，使用 **Read existing project**。
2. 点击项目的 **Start / resume** 启动或恢复项目，再通过 **Open console** 进入 Global，输入验证需求。
3. 在 **Task** 页面查看执行状态、准备日志和运行日志；需要中断时使用停止操作。
4. 在 Dashboard 的 Agent 列表中点击 **Open** 进入 Agent 控制页，查看阶段进度和产物。点击 **Web Terminal** 打开在线终端；按钮不可用时，先在该 Agent 的命令输入框执行 `terminal_api_start` 启用终端服务。
5. 下次从 **Projects** 打开相同 workspace，并点击 **Start / resume**，继续原项目。

### 文件上传与结果查看

- **Launch：** 在浏览器中创建工作区、上传 RTL 和规格、解析模块、编译，并预览启动命令。
- **Agent：** 查看阶段产物及文件 Diff；按需设置人工检查（HM）、跳过（Skip）及 LLM 检查（LFail/LPass），支持批量操作。

容器部署、已有 Agent 接入及完整操作见 [Web Master 指南](https://ucagent.open-verify.cc/content/02_usage/07_web_master/)。

## 常见问题

**找不到 `ucagent` 命令？**

pip 用户先激活安装时的虚拟环境。源码用户激活安装依赖的虚拟环境后，在仓库根目录使用 Make 命令。

**找不到 `examples/Adder` 或 Make 目标？**

这些资源随源码仓库提供；pip 用户使用自己的 DUT 或教程示例。

**模型连接或 RTL 编译失败？**

先确认 OpenCode 能正常对话，并按安装指南运行 `picker --check` 检查构建环境。具体诊断见[运行排障](https://ucagent.open-verify.cc/content/02_usage/14_troubleshooting/)。

**如何提升验证质量？**

可增加 [LLM 阶段复核](https://ucagent.open-verify.cc/content/02_usage/06_llm_check/)和[人工审核](https://ucagent.open-verify.cc/content/02_usage/02_assit/)。交付前仍需核对真实测试结果、覆盖目标和未验证范围。

更多问题见 [FAQ](https://ucagent.open-verify.cc/content/02_usage/05_faq/)。

## 获取更多帮助

- [认识 UCAgent](https://ucagent.open-verify.cc/content/01_start/05_architecture/)
- [用户手册](https://ucagent.open-verify.cc/content/user/)
- [开发者手册](https://ucagent.open-verify.cc/content/03_develop/00_index/)
- [Global Agent 上手](https://ucagent.open-verify.cc/content/02_usage/13_global_agent/)
- [TUI 使用说明](https://ucagent.open-verify.cc/content/02_usage/04_tui/)
- [参数说明](https://ucagent.open-verify.cc/content/02_usage/03_option/)
- [GitHub Issues](https://github.com/XS-MLVP/UCAgent/issues)

## 参与贡献

欢迎提交 Issue 和 Pull Request！

<div align="center">
<img src="/.github/group.png"/>
</div>
