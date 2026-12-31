
# 安装与环境自检

先安装 UCAgent，连接一个支持工具调用的大语言模型，再按所选工作流准备额外工具。本文用 OpenCode 连接模型。

- **跟随快速开始**：按顺序完成全部步骤。内置应用 ToffeeUT 要调用仿真器运行电路，教程提供[完整输入](first_verification.md#adder-input)。
- **运行其他工作流**：完成第 1–3 步和第 5 步的通用自检，再查看[应用要求](../04_case/applications.md)。例如，[开发入门](../03_develop/01_quick_start.md)只处理文档，跳过第 4 步。

## 1. 系统与输入要求

建议使用 Linux x86-64、Bash 或 Zsh 终端，至少 4 GB 内存。准备好模型服务账号或团队提供的访问方式。

用 `python3 --version` 确认 Python ≥ 3.11。Linux x86-64 建议使用 CPython 3.11 或 3.12。如果默认 Python 较旧，创建虚拟环境时把 `python3` 换成已安装的相应版本，例如 `python3.12`。

在 Ubuntu 24.04 上使用系统 Python 时，先安装 Git、curl 和虚拟环境支持：

```bash
sudo apt update
sudo apt install git curl python3-venv
```

在 macOS 上，用 `xcode-select --install` 安装命令行工具。需要安装 Python 时，可用 Homebrew 执行 `brew install python3`。

## 2. 安装 UCAgent：二选一

### 路径 A：pip 发布版

**使用发布版或跟随快速开始，选这条。** 安装后直接使用 `ucagent` 命令。需要修改源码或运行仓库中的示例时，选路径 B。

```bash
python3 -m venv ~/.venvs/ucagent
source ~/.venvs/ucagent/bin/activate
python -m pip install UCAgent
ucagent --version
ucagent apps
```

用 `python -m pip install --upgrade UCAgent` 升级。新终端中重新执行 `source ~/.venvs/ucagent/bin/activate`。

安装后即可[连接模型](#3-配置模型后端)。跟随快速开始时，确认 `ucagent apps` 列出了 `toffee-ut`；若缺少该应用，在独立环境中改用源码安装。

### 路径 B：源码安装

适合运行仓库示例、修改源码或使用仓库内扩展应用。`examples/` 和 Makefile 由仓库提供，pip 安装不会把它们复制到当前目录。

```bash
git clone https://github.com/XS-MLVP/UCAgent.git
cd UCAgent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e .
```

每次新开终端时，在仓库根目录执行 `source .venv/bin/activate`。可编辑安装让 `ucagent` 和 Make 命令直接使用当前源码，修改 Python 代码后再次运行命令即可看到更新。

### 选装桌面工作台（Linux x64） {#desktop}

常规安装不会安装 Electron。需要工作台时，在提供配套客户端 wheel 的环境中安装 `UCAgent[desktop]`。使用 UC-Desktop 本地构建产物时，以下命令会选中同次构建的框架和客户端。把 `WHEELS` 设为实际目录。

```bash
WHEELS=/path/to/UC-Desktop/release/wheels
python -m pip install --find-links "$WHEELS" -r "$WHEELS/desktop-extra.txt"
cd /path/to/project
ucagent desktop
```

开发环境可改用 `python -m pip install --find-links "$WHEELS" -e '.[desktop]'`，在本仓库根目录执行。启动时优先使用当前解释器对应的客户端，找不到时从 PATH 查找 `uc-desktop`。加载的 UCAgent 由发起命令的 Python 和源码位置决定。默认在当前目录下启动 Global。使用 `ucagent desktop --connect server-01` 可改为连接已启动的服务器，不会创建本地 Global。图形会话需支持 Chromium 沙箱。

### 安装包与工作流的关系

当前源码构建的框架 wheel 内置 ToffeeUT。安装时，pip 会一并安装工作流和测试运行器所需的 `uc-toffee[runner]>=2.5.0,<3`。复用已有环境时，可用 `python -m pip show uc-toffee` 核对版本。

Formal、RTL2Spec、DesignWithPPA、ACT4 不随框架 wheel 分发；源码中的扩展也有各自的依赖要求。

`python -m ucagent apps` 列出当前环境发现的应用，`python -m ucagent run --app toffee-ut --help` 查看启动参数。下图在源码仓库运行，安装版只需确认有 `toffee-ut` 即可继续。其他应用的输入要求见[按任务选择应用](../04_case/applications.md)。

![源码环境的应用清单，最后一行是 toffee-ut](available-apps.png)

### 从同一份源码配套安装独立应用 {#local-wheels}

独立应用的常规发行包要求 `UCAgent>=2.6.0,<4.0.0`。要在仓库外使用当前开发中的框架和应用，请在独立虚拟环境中从 Git 仓库根目录配套构建。每次构建使用一个新输出目录。

```bash
python -m pip install build 'setuptools>=80' 'setuptools-scm>=8' wheel 'tomlkit>=0.13,<1' packaging
python make/build_local.py dist/local
python -m pip install dist/local/*.whl
python -m pip check
ucagent apps
```

构建会包含当前未提交的源码修改和 Git 可见的新文件，在临时副本中生成 6 个 wheel。也可只安装框架和需要的应用，例如 `dist/local/ucagent-*.whl dist/local/ucagent_formal-*.whl`。同组包带有相同的 `+src.<标识>` 后缀，安装和运行时都会核对框架的完整版本。修改源码后重新构建并配套安装。已安装的应用不要再用 `plugin.search_paths` 重复指定。这些 wheel 仅供本地使用。

## 3. 配置模型后端 {#3-配置模型后端}

以下步骤适用于 OpenCode V2。若你使用模型服务的 API，可直接按 [LangChain 直连](../02_usage/01_direct.md#1-配置模型)配置。使用 OpenCode 且尚未安装命令行客户端时，可用[官方安装脚本](https://opencode.ai/docs/)：

```bash
curl -fsSL https://opencode.ai/v2/install | bash
```

按安装提示让 `opencode` 在当前终端可用。若重开了终端，先重新激活上一步的虚拟环境。检查版本并打开 OpenCode：

```bash
opencode --version
opencode
```

在 **OpenCode 的输入框**里依次操作：

1. 输入 `/connect`，选择模型服务商，按提示[登录或授权](https://opencode.ai/docs/cli/providers)。
2. 输入 `/models`，选择已授权且支持工具调用的模型。
3. 发送“请只回复 OK”。收到回复后退出 OpenCode，回到终端。若有认证或额度错误，先处理该问题。`opencode --version` 只能证明客户端已安装。

这一步用 `/models` 测试连接。UCAgent 会新建 OpenCode 会话，不要假定它沿用刚才的交互选择。启动时用 `--backend opencode`；若要固定模型，先在同一终端运行 `opencode models`，按[指定服务商和模型 ID](03_mcp_mode.md#32-使用命令行后端)设置 `UC_ENV_CMD_BACKEND_EX_ARGS`。其他方式见[后端选择](01_modes_overview.md)。

## 4. ToffeeUT 教程：构建与仿真 {#4-rtl-构建与仿真}

本教程用 Picker 将电路代码（RTL）构建成 Python 可调用的模块，用 Verilator 模拟电路行为。需要 CMake、Make、C++ 编译器及匹配当前 Python 的开发头文件。

在 Ubuntu 24.04 上使用系统 Python 时，执行：

```bash
sudo apt install python3-dev build-essential cmake zlib1g-dev verilator
```

在支持预编译包的 Linux 环境中，保持安装 UCAgent 的虚拟环境激活，执行：

```bash
python -m pip install uc-picker
```

`uc-picker` 会安装 SWIG 和 xcomm。若找不到匹配的安装包，先核对操作系统、CPU 架构和 Python 小版本。在 macOS 上，执行 `brew install cmake pkgconf swig verilator zlib lz4`，再按 [Picker 源码安装指南](https://github.com/XS-MLVP/picker/blob/master/doc/zh/guides/installation.md)准备 Python 绑定。

## 5. 启动前自检

**通用自检**：在对应的虚拟环境中运行；源码用户在仓库根目录执行：

```bash
python -m pip check
python -m ucagent --version
python -m ucagent apps
```

确认 `pip check` 显示 `No broken requirements found`，版本号正常显示。使用应用时，确认它出现在列表中。使用 OpenCode 时，还应在第 3 步收到模型的实际回复。如果用 uv 创建的环境没有安装 pip，可改用 `uv pip check` 检查依赖。

**ToffeeUT 教程自检**：确认列表中有 `toffee-ut`，再检查仿真工具：

```bash
picker --check
verilator --version
verilator_coverage --version
cmake --version
make --version
c++ --version
```

各版本命令应正常返回。查看 `picker --check` 的逐项结果：含 `Template path`、`Cpp`、`Python` 的三行都应显示 `OK`。本例用不到 Go、Java、Lua 和 Scala，它们显示 `Err` 也可继续。

本教程的 Adder 已在 Linux x86-64 上用 Python 3.12、UCAgent 2.4.5、Picker 3.1.1 和 Verilator 5.020 完成构建和仿真。其他设计的版本要求见 [Picker 兼容性说明](https://github.com/XS-MLVP/picker/blob/master/doc/zh/reference/compatibility.md)。

- `ucagent` 找不到：pip 用户重新激活虚拟环境；源码用户在仓库根目录使用 Make 或 `python -m ucagent`。
- 模型连接失败：核对 OpenCode 认证，或实际使用的 API 地址、模型和凭据。
- 编译失败：按日志检查构建工具和 Python 头文件是否齐全（重装 UCAgent 解决不了系统工具缺失的问题）。

## 6. 第一次运行

保持虚拟环境激活。跟随快速开始的读者，接下来[用 Global 提交第一次验证任务](first_verification.md)。已有项目的读者，按[运行模式](01_modes_overview.md)选择启动入口。
