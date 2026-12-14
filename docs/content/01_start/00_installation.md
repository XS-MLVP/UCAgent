
# 安装与首次运行

选择 pip 发布版或源码安装中的一条路径即可。两条路径共享模型与 RTL 工具准备步骤；pip 用户无需克隆仓库或运行 Make。

## 1. 系统与输入要求

- Linux / macOS，以下命令使用 Bash/Zsh。先用 `python3 --version` 确认 Python ≥ 3.11；若默认版本较低，创建虚拟环境时改用已安装的 `python3.11` 或更高版本。Debian/Ubuntu 若提示缺少 `ensurepip`，安装匹配的 venv 包（例如 `sudo apt install python3.11-venv`）后重新创建环境。
- Git：用于工作区历史。
- 内存：建议至少 4GB，RTL 编译与仿真所需内存取决于 DUT。
- 可访问的模型服务：通过 OpenCode 或直接 API 连接，按下文选择一种方式。
- RTL 和独立需求资料：至少说明顶层模块、接口、时序、预期行为和验证范围。没有示例时可使用[普通模式的 Adder](02_normal_mode.md#21-准备-dut)。


## 2. 安装 UCAgent：二选一

### 路径 A：pip 发布版

适合验证自己的 DUT。安装后使用 `ucagent` 命令；不需要 UCAgent 源码目录。

```bash
python3 -m venv ~/.venvs/ucagent
source ~/.venvs/ucagent/bin/activate
python -m pip install UCAgent
ucagent --version
ucagent --list-apps
```

用 `python -m pip install --upgrade UCAgent` 升级。新终端中重新执行 `source ~/.venvs/ucagent/bin/activate`。

运行单元测试示例前，确认 `ucagent --list-apps` 列出了 `toffee-ut`。如果已安装的发布版没有该应用，请按下方步骤在独立环境中从源码安装。

### 路径 B：源码安装

适合运行仓库示例、修改源码或使用仓库内扩展应用。`examples/` 和 Makefile 由仓库提供，pip 安装不会把它们复制到当前目录。

```bash
git clone https://github.com/XS-MLVP/UCAgent.git
cd UCAgent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install .
```

这条路径从当前源码安装 UCAgent、依赖和 `ucagent` 命令。Make 命令仍从仓库运行源码；新终端先进入仓库，再运行 `source .venv/bin/activate`。修改源码后，要更新已安装的命令，重新执行 `python -m pip install .`。

### 安装包与工作流的关系

当前源码构建的框架 wheel 内置 ToffeeUT，并安装兼容的运行依赖。Formal、RTL2Spec、DesignWithPPA、ACT4 不随框架 wheel 分发；源码中的扩展也有各自的依赖要求。

`python -m ucagent --list-apps` 列出当前环境发现的应用，`python -m ucagent toffee-ut --help` 查看应用帮助。当前源码的新单任务默认使用 `toffee-ut:ut`（用户配置可覆盖），pip 发布版以安装后的帮助为准；首次运行显式选择 ToffeeUT。显式选择、其他工作流的输入要求见[任务、工作区和工作流](05_architecture.md)。

## 3. 配置模型后端

本文的首次运行使用 OpenCode，需先安装并配置它；选择 [LangChain 直接连接 API](../02_usage/01_direct.md) 时不需要安装外部 Code Agent。

[Global 上手](../02_usage/13_global_agent.md)使用 OpenCode V2。请按 [OpenCode 官方安装方式](https://opencode.ai/docs/)安装，并检查版本：

```bash
opencode --version
```

打开 OpenCode，通过 [`/connect` 和 `/models`](https://opencode.ai/docs/cli/providers) 连接服务并选择可用模型。启动 UCAgent 时须能从 `PATH` 找到 `opencode`。

UCAgent 当前内置的命令行后端包括 `claude`、`opencode`、`copilot`、`qwen`、`kilo` 和 `codex`。安装客户端后，通过 `--backend=<name>` 选择；客户端的登录、模型和版本要求以其官方文档为准。

## 4. RTL 构建与仿真

编译 RTL 需要 Picker、Verilator（含 `verilator_coverage`）、CMake、Make、C++ 编译器及匹配当前 Python 的开发头文件。在安装 UCAgent 的同一个虚拟环境中安装 Picker：

```bash
python -m pip install uc-picker
```

在 Linux x86-64 上使用预编译工具时，建议选用 CPython 3.11 或 3.12。请确认 Picker 和 xcomm 均提供适配当前平台和解释器的安装包。

`uc-picker` 会安装 SWIG，其他构建工具由系统提供。其他平台的安装方式、工具版本要求及 Python 绑定见 [Picker 安装指南](https://github.com/XS-MLVP/picker/blob/master/doc/zh/guides/installation.md)。使用已有原生 DUT 包时，包须匹配当前 Python 和 xcomm ABI；纯文档类的 [Mini 示例](../03_develop/08_mini_example.md) 无需安装原生构建工具。

## 5. 启动前自检

在对应的虚拟环境中运行；源码用户在仓库根目录执行：

```bash
python -m pip check
python -m ucagent --version
python -m ucagent --list-apps
opencode --version
picker --check
verilator --version
verilator_coverage --version
cmake --version
make --version
c++ --version
```

查看 `picker --check` 的逐项输出，确认模板和 Python 资源显示 `[OK]`；使用 `mem_direct` 时还要核对 C++。未使用的语言绑定可选。仅凭退出码不能确认资源齐全，该命令也不会编译 DUT。单独打开 OpenCode，确认选定模型能正常对话。Verilator 版本要求随 Picker 发布版变化，按[Picker 兼容性说明](https://github.com/XS-MLVP/picker/blob/master/doc/zh/reference/compatibility.md)匹配。

- `ucagent` 找不到：pip 用户重新激活虚拟环境；源码用户在仓库根目录使用 Make 或 `python -m ucagent`。
- 模型连接失败：核对 OpenCode 认证，或实际使用的 API 地址、模型和凭据。
- 编译失败：按日志核对构建工具与 Python 开发头文件；不要通过重装 UCAgent 替代系统工具安装。

## 6. 第一次运行

### pip 用户：运行自己的 DUT

按[普通模式的完整示例](02_normal_mode.md#21-准备-dut)准备 `Adder/Adder.v` 和 `Adder/README.md`，或换成自己的 DUT。在包含 `Adder/` 的项目目录运行：

```bash
ucagent --agent-mode multi --backend opencode --tui --log
```

在 Global 对话框输入：

> 对 Adder 进行 ToffeeUT 验证。

### 源码用户：运行仓库 Adder

在仓库根目录运行：

```bash
make multi
```

在 Global 对话框输入：

> 对 examples/Adder 进行 ToffeeUT 验证。

也可以用 `make test_Adder` 直接准备并启动单任务验证，产物位于 `workspace/Adder/ut_project/`。

### 查看结果与继续

Global 打开后先等待输入；提交请求后才准备任务并执行。项目默认位于 `./workspace`，任务结果在 `workspace/output/task-*/workspace/ut_project/`；可在侧栏查看实际任务和进度。示例 Adder 故意包含位宽缺陷，测试发现失败时应查看证据，不应把它视为安装失败。

重开同一项目后，在 Global 输入“继续任务 task-000001”（使用实际任务 ID）恢复暂停任务。独立项目使用不同 workspace：pip 用户可运行 `ucagent workspace_B --agent-mode multi --backend opencode --tui --log`；源码用户使用 `make multi MULTI_WORKSPACE=workspace_B`。

只想直接运行一个固定 DUT，可使用[普通模式](02_normal_mode.md)的准备与启动命令。更多操作见 [Global Agent](../02_usage/13_global_agent.md)、[结果分析](06_summary.md)和[运行排障](../02_usage/14_troubleshooting.md)。

### 项目目录在哪里

相对路径从执行启动命令的目录计算，与虚拟环境或安装包目录无关。pip 安装的命令在启动准备阶段创建 `<启动目录>/workspace/`；源码 `make multi` 在仓库根目录创建 `workspace/`。两者都不需要等到提交 Adder 任务。

Global 会话保存在 `workspace/output/default/`，ToffeeUT 任务结果位于 `workspace/output/task-000001/workspace/ut_project/`，任务编号以实际为准。

在启动 UCAgent 的同一目录运行：

```bash
pwd  # 查看启动目录的绝对路径
ls workspace/output  # 查看 Global 会话和已创建的任务目录
```

若初始化就报错，先排除该错误；尚未进入工作区准备阶段时，目录可能还未创建。

`ucagent --help` 的界面示例：

![ucagent --help](ucagent_help.png)

各参数的说明见[参数说明](../02_usage/03_option.md)。
