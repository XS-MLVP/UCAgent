
# 前置依赖安装

> 注：本文所有示例输出目录统一以 `output` 为例，用户可自行修改自定义工作目录。

## 1.1 系统要求

- Python：3.11+
- 操作系统：Linux / macOS
- API 需求：选择 LangChain 或命令行后端时，都需要一个可访问的模型服务；具体环境变量见[直接使用](../02_usage/01_direct.md)
- 内存：建议 4GB+
- 依赖：
  - [picker](https://github.com/XS-MLVP/picker)（RTL 验证需要，用于导出 Python DUT 包；安装和仿真器依赖见其项目文档）
  - 外部 Code Agent（仅 MCP/命令行后端需要），例如 [opencode](https://opencode.ai/)

## 1.2 安装 UCAgent 主体

### 从 PyPI 安装发布版

UCAgent 2.0 在 PyPI 上的发行名为 [`UCAgent`](https://pypi.org/project/ucagent/)，安装后可使用 `ucagent` 命令。

```bash
python3 -m venv ~/.venvs/ucagent
source ~/.venvs/ucagent/bin/activate
python -m pip install --upgrade pip
python -m pip install UCAgent
```

安装包内置 [ToffeeUT](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/README.md)，可用 `ucagent toffee-ut` 启动。用 `python -m pip install --upgrade UCAgent` 升级，或用 `python -m pip install "UCAgent==2.0.0"` 固定版本。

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

安装 UCAgent 会同时安装 ToffeeUT 所需的 `uc-toffee[runner]>=2.4,<3`。工程检查、原生工具链和复核环境见应用的[安装边界](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/development.md#安装边界)。

从 Toffee 1 升级时，请使用新建的虚拟环境。旧发行包 `pytoffee` 与 `uc-toffee` 共用 `toffee` 导入名。

## 安装测试

安装后先检查当前环境：

```bash
python --version
ucagent --version
ucagent toffee-ut --help
```

每次打开新终端，都需要重新激活安装时使用的虚拟环境。`ucagent toffee-ut --help` 成功说明 ToffeeUT 命令可用；进行 RTL 验证前，还需按 picker 文档安装仿真器、CMake 和编译工具，并检查：

```bash
picker --check
verilator --version
cmake --version
```

这里使用 picker 默认的 Verilator 后端。纯文档类的 [Mini 示例](../03_develop/08_mini_example.md) 不需要 picker。

`ucagent --help` 的界面示例：

![ucagent --help](ucagent_help.png)

各参数的分组说明、默认值与完整示例见[参数说明](../02_usage/03_option.md)。

## 1.3 安装 Code Agent（可选）

默认后端是 OpenCode。使用命令行后端时需安装对应客户端。下文以 OpenCode 为例，建议固定已验证版本。

```bash
npm install -g @opencode/cli@2.0.30
```

UCAgent 当前内置的命令行后端包括 `claude`、`opencode`、`copilot`、`qwen`、`kilo` 和 `codex`。安装客户端后，通过 `--backend=<name>` 选择；客户端的登录、模型和版本要求以其官方文档为准。
