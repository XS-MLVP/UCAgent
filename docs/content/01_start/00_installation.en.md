
# Installation and First Run

Choose either the pip release or source installation. Both share the model and RTL tool setup steps; pip users do not need a repository clone or Make commands.

## 1. System and input requirements

- Python 3.11+, Linux / macOS; commands below use Bash/Zsh.
- Git for workspace history.
- At least 4GB RAM is suggested; RTL compilation and simulation requirements depend on the DUT.
- An accessible model service through OpenCode or a direct API connection; choose one method below.
- RTL and independent requirements: include at least the top module, interfaces, timing, expected behavior, and verification scope. Try the [normal-mode Adder](02_normal_mode.md#21-prepare-the-dut) if you do not have an example.

Being able to install the Python package does not guarantee native simulation dependencies support the same platform and Python version. For the prebuilt Linux x86-64 tool combination below, prefer a Python 3.11/3.12 environment; follow Picker's installation instructions for other environments.

## 2. Install UCAgent: choose one path

### Path A: pip release

Use this to verify your own DUT. Installation provides the `ucagent` command; no UCAgent source directory is required.

```bash
python3 -m venv ~/.venvs/ucagent
source ~/.venvs/ucagent/bin/activate
python -m pip install UCAgent
ucagent --version
ucagent --list-apps
```

To choose a Python version, replace `python3` with an installed `python3.11` or `python3.12`. Upgrade with `python -m pip install --upgrade UCAgent`. Run `source ~/.venvs/ucagent/bin/activate` again in each new terminal.

### Path B: source installation

Use this for repository examples, source edits, or repository extension applications. The repository provides `examples/` and Makefile; pip does not copy them into the current directory.

```bash
git clone https://github.com/XS-MLVP/UCAgent.git
cd UCAgent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install .
```

This path installs UCAgent, its dependencies, and the `ucagent` command from the current source. Make commands still run the source in the repository. In a new terminal, enter the repository and run `source .venv/bin/activate`. After changing source files, rerun `python -m pip install .` to update the installed command.

### Packages and workflows

The framework wheel bundles ToffeeUT and UnitTest, and installs `uc-toffee[runner]>=2.4,<3` with its `uc-xcomm` and pytest runtime dependencies. Formal, RTL2Spec, DesignWithPPA, and ACT4 are not distributed in the framework wheel; repository extensions also have their own dependencies.

`python -m ucagent --list-apps` lists applications discovered in your environment; `python -m ucagent toffee-ut --help` shows application help. The current source defaults new single tasks to `toffee-ut:ut`, unless user configuration overrides it; consult the installed release’s help when using pip and select ToffeeUT explicitly for the first run. See [Tasks, workspaces, and workflows](05_architecture.md) for explicit selection and the input requirements of other workflows.

## 3. Configure the model backend

The first run below uses OpenCode, so install and configure it first. If you choose [direct API access with LangChain](../02_usage/01_direct.md), no external Code Agent is needed.

The [Global quickstart](../02_usage/13_global_agent.md) uses OpenCode V2. Install it with npm or choose another [official installation method](https://opencode.ai/docs/):

```bash
npm install -g @opencode/cli@2.0.30
opencode --version
```

In OpenCode, use [`/connect` and `/models`](https://opencode.ai/docs/cli/providers) to connect a provider and choose a model. Keep `opencode` on `PATH` when launching UCAgent.

The command-line backends currently built into UCAgent include `claude`, `opencode`, `copilot`, `qwen`, `kilo`, and `codex`. After installing the client, select it via `--backend=<name>`; refer to the official documentation for client login, model, and version requirements.

## 4. RTL builds and simulation

Compiling RTL requires Picker, Verilator (including `verilator_coverage`), CMake, Make, a C++ compiler, and development headers for your Python version. The example uses prebuilt Linux x86-64 packages; the corresponding `uc-xcomm 2.0.2` wheels support CPython 3.11 and 3.12. Install Picker in the same virtual environment as UCAgent:

```bash
python -m pip install "uc-picker==3.0.2"
```

`uc-picker` installs SWIG. The remaining build tools come from your system. For other platforms, tool versions, and Python bindings, see the [Picker installation guide](https://github.com/XS-MLVP/picker/blob/master/doc/en/guides/installation.md). A prebuilt DUT package must match the current Python and xcomm ABI. The documentation-only [Mini Example](../03_develop/08_mini_example.md) does not require native build tools.

## 5. Preflight checks

Run these in the corresponding virtual environment; source users should run them from the repository root:

```bash
python -m pip check
python -m ucagent --version
python -m ucagent --list-apps
opencode --version
picker --check
verilator --version
verilator_coverage --version
cmake --version
```

For `picker --check`, templates and Python/C++ resources must pass; other languages are optional. Open OpenCode separately and confirm the selected model can hold a conversation. Version checks do not replace an actual build or a model connection check.

- Missing `ucagent`: pip users should reactivate the environment; source users can use Make or `python -m ucagent` from the repository root.
- Model connection failure: check OpenCode authentication or the API URL, model, and credentials actually in use.
- Compilation failure: inspect build tools and Python headers according to the log; reinstalling UCAgent does not install missing system tools.

## 6. First run

### Pip users: use your own DUT

Create `Adder/Adder.v` and `Adder/README.md` from the [complete normal-mode example](02_normal_mode.md#21-prepare-the-dut), or substitute your own DUT. In the project directory containing `Adder/`, run:

```bash
ucagent --agent-mode multi --backend opencode --tui --log
```

In the Global conversation, enter:

> Perform ToffeeUT verification on Adder.

### Source users: use the repository Adder

From the repository root, run:

```bash
make multi
```

In the Global conversation, enter:

> Perform ToffeeUT verification on examples/Adder.

Alternatively, `make test_Adder` prepares and starts a single verification task directly, with artifacts in `workspace/Adder/ut_project/`.

### Inspect results and continue

Global initially waits for input; submitting a request starts preparation and execution. The project defaults to `./workspace`, with task results in `workspace/output/task-*/workspace/ut_project/`. Select tasks in the sidebar to inspect progress. The Adder intentionally contains a bit-width defect: inspect the evidence when tests fail rather than treating it as an installation failure.

After reopening the same project, enter “Continue task task-000001” in Global using the actual task ID to resume a paused task. For an independent project, pip users can run `ucagent workspace_B --agent-mode multi --backend opencode --tui --log`; source users can run `make multi MULTI_WORKSPACE=workspace_B`.

To run a fixed DUT directly, use the preparation and startup commands in [Normal mode](02_normal_mode.md). See [Global Agent](../02_usage/13_global_agent.md), [Results analysis](06_summary.md), and [Runtime troubleshooting](../02_usage/14_troubleshooting.md) for further steps.

### Where is the project directory?

Relative paths resolve from the directory where you launch UCAgent, not its virtual environment or package directory. The pip-installed command creates `<launch-directory>/workspace/` during startup preparation; source `make multi` creates `workspace/` under the repository root. Neither waits for an Adder request to create the project directory.

Global sessions are stored in `workspace/output/default/`. ToffeeUT task results are in `workspace/output/task-000001/workspace/ut_project/`; use the actual task ID.

Run these commands from the same directory where you launched UCAgent:

```bash
pwd  # Print the absolute launch directory
ls workspace/output  # List the Global session and created task directories
```

Resolve initialization errors first; the directory may not exist if startup stopped before workspace preparation.

Example interface of `ucagent --help`:

![ucagent --help](ucagent_help.png)

See [CLI options](../02_usage/03_option.md) for parameter descriptions.
