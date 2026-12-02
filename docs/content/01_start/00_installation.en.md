
# Prerequisite Installation

> Note: All example output directories in this document use `output` as the example. Users can modify the custom workspace directory as needed.

## 1.1 System Requirements

- Python: 3.11+
- Operating System: Linux / macOS
- API Requirements: When selecting the LangChain or command-line backend, an accessible model service is required; see [Direct Usage](../02_usage/01_direct.md) for specific environment variables
- Memory: 4GB+ recommended
- Dependencies:
  - [picker](https://github.com/XS-MLVP/picker) (Required for RTL verification, used to export Python DUT packages; see its project documentation for installation and simulator dependencies)
  - External Code Agent (Required only for MCP/command-line backends), e.g., [opencode](https://opencode.ai/)

## 1.2 Installing the UCAgent Main Package

### Install a release from PyPI

UCAgent 2.0 is available on PyPI as [`UCAgent`](https://pypi.org/project/ucagent/). Installing it provides the `ucagent` command.

```bash
python3 -m venv ~/.venvs/ucagent
source ~/.venvs/ucagent/bin/activate
python -m pip install --upgrade pip
python -m pip install UCAgent
```

[ToffeeUT](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/README.md) is bundled and can be launched with `ucagent toffee-ut`. Use `python -m pip install --upgrade UCAgent` to upgrade, or `python -m pip install "UCAgent==2.0.0"` to pin a version.

### Install from source

Clone the repository to run bundled examples such as Adder or to edit the source. The repository checkout provides the examples and Makefile.

```bash
git clone https://github.com/XS-MLVP/UCAgent.git
cd UCAgent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install .
```

To install just the development CLI from `main` without keeping a checkout, run `python -m pip install git+https://github.com/XS-MLVP/UCAgent@main` in a virtual environment.

Installing UCAgent also installs `uc-toffee[runner]>=2.4,<3` for ToffeeUT. Project checks, native tooling, and the review environment are covered in the application's [installation instructions](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/development.md#安装边界).

When upgrading from Toffee 1, use a fresh virtual environment. The `pytoffee` and `uc-toffee` distributions share the `toffee` import name.

## Installation Test

After installation, first check the current environment:

```bash
python --version
ucagent --version
ucagent toffee-ut --help
```

Reactivate your virtual environment each time you open a new terminal. Running `ucagent toffee-ut --help` confirms that the ToffeeUT command is available. Before performing RTL verification, also install the simulator, CMake, and compilation tools according to the picker documentation and check:

```bash
picker --check
verilator --version
cmake --version
```

This uses the default Verilator backend of picker. The pure documentation-based [Mini Example](../03_develop/08_mini_example.md) does not require picker.

Example interface of `ucagent --help`:

![ucagent --help](ucagent_help.png)

See [Option Description](../02_usage/03_option.md) for grouped descriptions, default values, and complete examples of each parameter.

## 1.3 Installing Code Agent (Optional)

OpenCode is the default backend. Install the corresponding client when using a CLI backend. The following examples use OpenCode. Pin the tested version:

```bash
npm install -g @opencode/cli@2.0.30
```

The command-line backends currently built into UCAgent include `claude`, `opencode`, `copilot`, `qwen`, `kilo`, and `codex`. After installing the client, select it via `--backend=<name>`; refer to the official documentation for client login, model, and version requirements.
