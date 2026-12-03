
# 前置依赖安装

> 注：本文所有示例输出目录统一以 `output` 为例，用户可自行修改自定义工作目录。

## 1.1 系统要求

- Python：3.11+
- 操作系统：Linux / macOS
- API 需求：选择 LangChain 或命令行后端时，都需要一个可访问的模型服务；具体环境变量见[直接使用](../02_usage/01_direct.md)
- 内存：建议 4GB+
- Git：用于工作区历史

## 1.2 安装 UCAgent 主体

### 从 PyPI 安装发布版

UCAgent 2.0 在 PyPI 上的发行名为 [`UCAgent`](https://pypi.org/project/ucagent/)，安装后可使用 `ucagent` 命令。

```bash
python3 -m venv ~/.venvs/ucagent
source ~/.venvs/ucagent/bin/activate
python -m pip install --upgrade pip
python -m pip install UCAgent
```

安装包内置 [ToffeeUT](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/README.md)，并安装 `uc-toffee[runner]>=2.4,<3` 及其所需的 `uc-xcomm` 和 pytest 运行依赖。

用 `python -m pip install --upgrade UCAgent` 升级，或用 `python -m pip install "UCAgent==2.0.0"` 固定版本。使用 `2.0.0` 时，直接启动用 `ucagent toffee-ut <workspace> <DUT>`，在 Global 中按上手示例点名 ToffeeUT。

### 从源码安装

要运行仓库自带的示例（如 Adder）或修改源码，请克隆仓库。示例和 Makefile 随仓库提供。

```bash
git clone https://github.com/XS-MLVP/UCAgent.git
cd UCAgent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install .
```

如果只需要 `main` 的开发版 CLI，也可以在虚拟环境中运行 `python -m pip install git+https://github.com/XS-MLVP/UCAgent@main`，无需保留仓库副本。

从 Toffee 1 升级时，请使用新建的虚拟环境。旧发行包 `pytoffee` 与 `uc-toffee` 共用 `toffee` 导入名。

## RTL 构建与仿真

编译 RTL 需要 Picker、Verilator（含 `verilator_coverage`）、CMake、Make、C++ 编译器及匹配当前 Python 的开发头文件。以下方法使用 Linux x86-64 的预编译包；配套的 `uc-xcomm 2.0.2` wheel 支持 CPython 3.11 和 3.12。在安装 UCAgent 的同一个虚拟环境中安装 Picker：

```bash
python -m pip install "uc-picker==3.0.2"
```

`uc-picker` 会安装 SWIG，其他构建工具由系统提供。其他平台的安装方式、工具版本要求及 Python 绑定见 [Picker 安装指南](https://github.com/XS-MLVP/picker/blob/master/doc/zh/guides/installation.md)。使用已有原生 DUT 包时，包须匹配当前 Python 和 xcomm ABI；纯文档类的 [Mini 示例](../03_develop/08_mini_example.md) 无需安装原生构建工具。

## 安装测试

在激活的虚拟环境中检查 Python 依赖和入口：

```bash
python -m pip check
ucagent --version
ucagent toffee-ut --help
```

验证 RTL 前也检查构建工具：

```bash
picker --check
verilator --version
verilator_coverage --version
cmake --version
```

`picker --check` 需要模板和 Python/C++ 资源检查通过；其他语言可按需安装。每次打开新终端时，重新激活这个虚拟环境。

`ucagent --help` 的界面示例：

![ucagent --help](ucagent_help.png)

各参数的分组说明、默认值与完整示例见[参数说明](../02_usage/03_option.md)。

## 1.3 安装 Code Agent（可选）

[Global 上手](../02_usage/13_global_agent.md)使用 OpenCode V2。可用 npm 安装，或选用 [OpenCode 官方安装方式](https://opencode.ai/docs/)：

```bash
npm install -g @opencode/cli@2.0.30
opencode --version
```

打开 OpenCode，通过 [`/connect` 和 `/models`](https://opencode.ai/docs/cli/providers) 连接服务并选择可用模型。启动 UCAgent 时须能从 `PATH` 找到 `opencode`。

UCAgent 当前内置的命令行后端包括 `claude`、`opencode`、`copilot`、`qwen`、`kilo` 和 `codex`。安装客户端后，通过 `--backend=<name>` 选择；客户端的登录、模型和版本要求以其官方文档为准。
