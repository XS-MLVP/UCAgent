
# Prerequisite Installation

> Note: All example output directories in this document use `output` as the example. Users can modify the custom workspace directory as needed.

## 1.1 System Requirements

- Python: 3.11+
- Operating System: Linux / macOS
- API Requirements: When selecting the LangChain or command-line backend, an accessible model service is required; see [Direct Usage](../02_usage/01_direct.md) for specific environment variables
- Memory: 4GB+ recommended
- Git: used for workspace history

## 1.2 Installing the UCAgent Main Package

### Install a release from PyPI

UCAgent 2.0 is available on PyPI as [`UCAgent`](https://pypi.org/project/ucagent/). Installing it provides the `ucagent` command.

```bash
python3 -m venv ~/.venvs/ucagent
source ~/.venvs/ucagent/bin/activate
python -m pip install --upgrade pip
python -m pip install UCAgent
```

The package bundles [ToffeeUT](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/README.md) and installs `uc-toffee[runner]>=2.4,<3` with its `uc-xcomm` and pytest runtime dependencies.

Use `python -m pip install --upgrade UCAgent` to upgrade, or `python -m pip install "UCAgent==2.0.0"` to pin a version. On `2.0.0`, use `ucagent toffee-ut <workspace> <DUT>` for a direct launch, or name ToffeeUT in your Global request as shown in the quickstart.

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

When upgrading from Toffee 1, use a fresh virtual environment. The `pytoffee` and `uc-toffee` distributions share the `toffee` import name.

## RTL Builds and Simulation

Compiling RTL requires Picker, Verilator (including `verilator_coverage`), CMake, Make, a C++ compiler, and development headers for your Python version. The example uses prebuilt Linux x86-64 packages; the corresponding `uc-xcomm 2.0.2` wheels support CPython 3.11 and 3.12. Install Picker in the same virtual environment as UCAgent:

```bash
python -m pip install "uc-picker==3.0.2"
```

`uc-picker` installs SWIG. The remaining build tools come from your system. For other platforms, tool versions, and Python bindings, see the [Picker installation guide](https://github.com/XS-MLVP/picker/blob/master/doc/en/guides/installation.md). A prebuilt DUT package must match the current Python and xcomm ABI. The documentation-only [Mini Example](../03_develop/08_mini_example.md) does not require native build tools.

## Installation Test

In the activated virtual environment, check the Python dependencies and entry points:

```bash
python -m pip check
ucagent --version
ucagent toffee-ut --help
```

Before verifying RTL, check the build tools as well:

```bash
picker --check
verilator --version
verilator_coverage --version
cmake --version
```

With `picker --check`, the templates and Python/C++ resources must pass; other languages are optional. Reactivate the same virtual environment each time you open a new terminal.

Example interface of `ucagent --help`:

![ucagent --help](ucagent_help.png)

See [Option Description](../02_usage/03_option.md) for grouped descriptions, default values, and complete examples of each parameter.

## 1.3 Installing Code Agent (Optional)

The [Global quickstart](../02_usage/13_global_agent.md) uses OpenCode V2. Install it with npm or choose another [official installation method](https://opencode.ai/docs/):

```bash
npm install -g @opencode/cli@2.0.30
opencode --version
```

In OpenCode, use [`/connect` and `/models`](https://opencode.ai/docs/cli/providers) to connect a provider and choose a model. Keep `opencode` on `PATH` when launching UCAgent.

The command-line backends currently built into UCAgent include `claude`, `opencode`, `copilot`, `qwen`, `kilo`, and `codex`. After installing the client, select it via `--backend=<name>`; refer to the official documentation for client login, model, and version requirements.
