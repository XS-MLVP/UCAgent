
# Installation and Preflight

Install UCAgent, connect a large language model that supports tool calls and prepare any extra tools your workflow needs. This guide uses OpenCode to connect to the model.

- **Following the quick start?** Complete all steps in order. The built-in ToffeeUT application uses a simulator to run the circuit. The tutorial provides [all the inputs](first_verification.md#adder-input).
- **Running another workflow?** Complete steps 1–3 and the general checks in step 5, then consult the [application requirements](../04_case/applications.md). For example, the [developer quick start](../03_develop/01_quick_start.md) works with documents and skips step 4.

## 1. System and input requirements

We recommend Linux x86-64, Bash or Zsh and at least 4 GB of RAM. Have a model provider account or your team's access instructions ready.

Check `python3 --version` for Python 3.11 or newer. On Linux x86-64, prefer CPython 3.11 or 3.12. If the default is older, use an installed version such as `python3.12` instead of `python3` when creating your virtual environment.

On Ubuntu 24.04 with system Python, install Git, curl and virtual environment support:

```bash
sudo apt update
sudo apt install git curl python3-venv
```

On macOS, install the command line tools with `xcode-select --install`. If you need Python, run `brew install python3` with Homebrew.

## 2. Install UCAgent: choose one path

### Path A: pip release

**Choose this for a released version or the quick start.** Use `ucagent` without cloning the repository. Choose path B to change the source or run the repository's examples.

```bash
python3 -m venv ~/.venvs/ucagent
source ~/.venvs/ucagent/bin/activate
python -m pip install UCAgent
ucagent --version
ucagent apps
```

Upgrade with `python -m pip install --upgrade UCAgent`. Run `source ~/.venvs/ucagent/bin/activate` again in each new terminal.

After installation, [connect a model](#3-configure-the-model-backend). For the quick start, confirm `ucagent apps` includes `toffee-ut`. If it is missing, install from source in a separate environment.

### Path B: source installation

Use this for repository examples, source edits, or repository extension applications. The repository provides `examples/` and Makefile; pip does not copy them into the current directory.

```bash
git clone https://github.com/XS-MLVP/UCAgent.git
cd UCAgent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e .
```

In each new terminal, run `source .venv/bin/activate` from the repository root. With an editable install, both `ucagent` and Make targets use the checkout directly. Python edits take effect the next time you run a command.

### Optional desktop workbench (Linux x64) {#desktop}

The default installation excludes Electron. Install `UCAgent[desktop]` where the matching client wheel is available. For local UC-Desktop builds, use the generated requirements file to select the matching framework and client. Set `WHEELS` to the actual directory.

```bash
WHEELS=/path/to/UC-Desktop/release/wheels
python -m pip install --find-links "$WHEELS" -r "$WHEELS/desktop-extra.txt"
cd /path/to/project
ucagent desktop
```

For an editable checkout, run `python -m pip install --find-links "$WHEELS" -e '.[desktop]'` at the repository root instead. The command looks for `uc-desktop` in the interpreter's scripts directory first, then on PATH. The calling Python and imported UCAgent package determine the runtime. The default starts Global in the current project. Use `ucagent desktop --connect server-01` to attach to an existing server without starting a local Global. The graphical session needs a working Chromium sandbox.

### Packages and workflows

The framework wheel built from the current source bundles ToffeeUT. Pip also installs `uc-toffee[runner]>=2.5.0,<3`, which both the workflow and the test runner require. If you reuse an environment, check the installed version with `python -m pip show uc-toffee`.

Formal, RTL2Spec, DesignWithPPA, and ACT4 are not distributed in the framework wheel; repository extensions also have their own dependencies.

`python -m ucagent apps` lists discovered applications; `python -m ucagent run --app toffee-ut --help` shows launch options. The screenshot shows a source checkout. With a pip install, finding `toffee-ut` is sufficient for the tutorial. For other inputs, see [Choose an application](../04_case/applications.md).

![Application discovery in the checkout, with toffee-ut on the last line](available-apps.png)

### Install independent applications from the same checkout {#local-wheels}

The standard independent packages require `UCAgent>=2.6.0,<4.0.0`. To test a development checkout outside the repository, build the framework and applications together in a fresh virtual environment. From the Git repository root, choose a new output directory for each build.

```bash
python -m pip install build 'setuptools>=80' 'setuptools-scm>=8' wheel 'tomlkit>=0.13,<1' packaging
python make/build_local.py dist/local
python -m pip install dist/local/*.whl
python -m pip check
ucagent apps
```

The command includes uncommitted source changes and new files visible to Git. It produces six wheels in a temporary build tree. Install just the framework and the applications you need, such as `dist/local/ucagent-*.whl dist/local/ucagent_formal-*.whl`. All wheels share a `+src.<id>` suffix. Each application requires the exact framework build at installation and startup. Rebuild and reinstall the set after edits. Avoid adding the same installed applications to `plugin.search_paths`. These wheels are for local use only.

## 3. Configure the model backend {#3-configure-the-model-backend}

The following steps use OpenCode V2. For direct model API access, follow [LangChain configuration](../02_usage/01_direct.md#1-configure-the-model) instead. If you need the OpenCode command-line client, use the [official installer](https://opencode.ai/docs/):

```bash
curl -fsSL https://opencode.ai/v2/install | bash
```

Follow the installer's instructions to make `opencode` available in your terminal. If you open a new terminal, reactivate your virtual environment. Check the version and start OpenCode:

```bash
opencode --version
opencode
```

In the **OpenCode input box**:

1. Enter `/connect`, choose your provider and follow the [sign-in instructions](https://opencode.ai/docs/cli/providers).
2. Enter `/models` and select an authorized model that supports tool calls.
3. Send “Reply with OK only.” After receiving a response, exit OpenCode and return to the shell. Resolve any authentication or quota error first. `opencode --version` only checks that the client is installed.

This `/models` selection tests connectivity. UCAgent starts a new OpenCode session, so do not rely on it inheriting your interactive selection. Launch with `--backend opencode`. To pin a model, run `opencode models` in the same terminal first and [set the provider and model ID](03_mcp_mode.md#32-using-the-command-line-backend) with `UC_ENV_CMD_BACKEND_EX_ARGS`. For other options, see [backend selection](01_modes_overview.md).

## 4. ToffeeUT tutorial: build and simulation tools {#4-rtl-builds-and-simulation}

The tutorial uses Picker to build circuit code (RTL) into a module that Python can call and Verilator to simulate the circuit. You need CMake, Make, a C++ compiler and development headers for your Python version.

On Ubuntu 24.04 with system Python, run:

```bash
sudo apt install python3-dev build-essential cmake zlib1g-dev verilator
```

On Linux platforms with prebuilt wheels, run this in the same virtual environment as UCAgent:

```bash
python -m pip install uc-picker
```

`uc-picker` installs SWIG and xcomm. If no compatible package is available, check the operating system, CPU architecture and Python minor version. On macOS, run `brew install cmake pkgconf swig verilator zlib lz4`, then [build Picker and its Python bindings from source](https://github.com/XS-MLVP/picker/blob/master/doc/en/guides/installation.md).

## 5. Preflight checks

**General checks:** Run these in the corresponding virtual environment. Source users should run them from the repository root:

```bash
python -m pip check
python -m ucagent --version
python -m ucagent apps
```

Confirm that `pip check` reports `No broken requirements found` and that the version prints correctly. If using an application, check that it is listed. If using OpenCode, confirm the model replied in step 3. If your uv environment omits pip, run `uv pip check` to verify dependencies.

**ToffeeUT tutorial checks:** Look for `toffee-ut` in the list, then check the simulation tools:

```bash
picker --check
verilator --version
verilator_coverage --version
cmake --version
make --version
c++ --version
```

All version commands should work. In `picker --check`, the three lines containing `Template path`, `Cpp` and `Python` should each show `OK`. An `Err` for Go, Java, Lua or Scala is fine for this example.

The tutorial Adder was built and simulated on Linux x86-64 using Python 3.12, UCAgent 2.4.5, Picker 3.1.1 and Verilator 5.020. For other designs, check the [Picker compatibility guide](https://github.com/XS-MLVP/picker/blob/master/doc/en/reference/compatibility.md).

- Missing `ucagent`: pip users should reactivate the environment; source users can use Make or `python -m ucagent` from the repository root.
- Model connection failure: check OpenCode authentication or the API URL, model, and credentials actually in use.
- Compilation failure: inspect build tools and Python headers according to the log; reinstalling UCAgent does not install missing system tools.

## 6. First run

Keep the virtual environment active. For the quick start, [submit your first verification task with Global](first_verification.md). For an existing project, [choose a run mode](01_modes_overview.md).
