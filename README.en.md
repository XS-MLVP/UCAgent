
# UCAgent (UnityChip Verification Agent)

An AI agent for automated UT verification, powered by large language models.

[中文](https://github.com/XS-MLVP/UCAgent/blob/main/README.zh.md) | [UCAgent Online Documentation](https://ucagent.open-verify.cc/en/)

[![PyPI](https://img.shields.io/pypi/v/ucagent?style=flat-square&logo=pypi&logoColor=white)](https://pypi.org/project/ucagent/)

## Introduction

UCAgent focuses on unit testing for chip designs. Given RTL and a specification, it writes tests, runs simulations, and puts together a delivery report, using stage checks along the way to keep the docs, code, and test results aligned.

Highlights:

- Automated hardware verification workflows with functional and code coverage analysis
- Stage-by-stage checks across specs, test code, and reports
- MCP integration with external coding agents such as OpenCode and Claude Code
- Terminal UI (TUI), multi-agent collaboration, and a Web dashboard for managing tasks

> [!TIP]
> Slides, code, and the environment for the RISC-V Summit Europe 2026 UCAgent workshop are in [tutorial-records](https://github.com/XS-MLVP/tutorial-records).

## System requirements

- Linux / macOS, Python 3.11+, and Git
- At least 4GB RAM suggested; actual requirements depend on the DUT size
- OpenCode for the examples below, installed with authentication and a model configured. See [MCP integration](https://ucagent.open-verify.cc/en/content/01_start/03_mcp_mode/) for other Code Agents.
- Building Adder requires Picker, Verilator (including `verilator_coverage`), CMake, Make, a C++ compiler, and Python development headers. After activating the virtual environment below, run `python -m pip install uc-picker` in it and check the toolchain using the [installation guide](https://ucagent.open-verify.cc/en/content/01_start/00_installation/).

Run these commands in Bash (run `bash` first if using another shell), with `python3` version 3.11 or newer. Set up the Code Agent and required tools above before starting verification.

To use a free OpenCode model, list the models available locally, then configure one in the same terminal that will launch UCAgent:

```bash
opencode models | grep free  # Filter model IDs containing free to see the available free-model options
export UC_ENV_CMD_BACKEND_EX_ARGS="-m opencode/deepseek-v4.1-flash-free"  # Use this free model; if absent from the list, replace it with another available model ID
```

Set this before launching UCAgent, and repeat it in a new terminal.

**Pick either pip or a source install below.** Use pip if you want a released build for your own DUT; install from source if you plan to run the repository examples or edit the code.

## Install and use with pip

### 1. Install

```bash
python3 -m venv ~/.venvs/ucagent  # Create a separate Python virtual environment
source ~/.venvs/ucagent/bin/activate  # Activate it for the installation and commands below
python -m pip install UCAgent  # Install UCAgent and its Python dependencies from PyPI
ucagent --version  # Print the version to check that the command is installed
```

Run `source ~/.venvs/ucagent/bin/activate` in each new terminal. Upgrade with `python -m pip install --upgrade UCAgent`.

**Optional desktop workbench (Linux x64)**  The default installation excludes Electron. With a matching `UCAgent[desktop]` build, run `ucagent desktop` in a project to start and connect to Global using the current Python environment. The standalone `uc-desktop` client defaults to its paired backend and can connect to an existing server. See the [installation guide](docs/content/01_start/00_installation.en.md) for this branch's install commands.

### 2. Prepare the DUT

Place RTL and design requirements in your project directory, for example:

```text
my-project/
└── Adder/
    ├── Adder.v
    └── README.md
```

Describe interfaces, expected behavior, and verification requirements in `README.md`. If you do not have a DUT yet, use the [Adder tutorial example](https://ucagent.open-verify.cc/en/content/01_start/02_normal_mode/).

### 3. Start verification

Run this from the project directory containing `Adder/`:

```bash
ucagent global --backend opencode --ui tui --log  # Open the Global TUI with OpenCode and logging enabled
```

In the Global conversation, enter:

> Perform ToffeeUT verification on Adder.

Launching from `my-project/` above automatically creates the `workspace/` project directory. The first task's verification results are in:

```text
my-project/workspace/task-1@Adder@toffee-ut@ut/ut_project/
```

Inside it, `docs/` holds specifications and reports, `tests/` holds tests, and `results/` holds run records and coverage. Use the Super name shown in the Agent tree to locate its directory.

## Install and use from source

### 1. Clone and install dependencies

```bash
git clone https://github.com/XS-MLVP/UCAgent.git  # Clone the source into a UCAgent folder in the current directory
cd UCAgent  # Enter the repository root for the source commands below
python3 -m venv .venv  # Create a separate Python virtual environment in the repository
source .venv/bin/activate  # Activate the repository virtual environment
python -m pip install --upgrade pip  # Update pip in the active virtual environment
python -m pip install -e .  # Install UCAgent and dependencies from this source and register the ucagent command
```

In each new terminal, run `source .venv/bin/activate` from the repository root. With an editable install, both `ucagent` and Make targets use the checkout directly. Python edits take effect the next time you run a command.

### 2. Start verification

Both commands below verify the bundled 64-bit **Adder** in [examples/Adder/Adder.v](examples/Adder/Adder.v). Its [requirements](examples/Adder/README.md) are in Chinese and request Chinese verification artifacts. For a self-contained example with English requirements, use the [Adder tutorial](https://ucagent.open-verify.cc/en/content/01_start/02_normal_mode/).

```bash
make global  # Open the Global conversation and wait for a verification request
```

In the Global conversation, enter:

> Perform ToffeeUT verification on examples/Adder.

`make global` creates `workspace/` under the repository root. The first Adder task's results are in `workspace/task-1@Adder@toffee-ut@ut/ut_project/`. While it runs, click the corresponding task (Super) in the Agent tree on the right of the Global terminal interface to view its stage progress, messages, and logs.

You can also run the bundled Adder directly in single-task mode:

```bash
make test_Adder  # Prepare and run a numbered Adder Single task
```

Both entry points use OpenCode by default. `make test_Adder` creates a new task and copies the inputs on every run. To resume, pass the full task path with `CWD`, for example `make continue_Adder CWD='workspace/task-1@Adder@toffee-ut@ut' ARGS='--ui tui --loop'`. Adder has an intentional bit-width defect: check the individual results and CASE reports to distinguish a DUT failure from an installation, build, or simulator setup problem. See `make help` for more Make options.

## Workflow selection

A workflow defines verification stages, artifacts, and acceptance criteria. Start with **ToffeeUT**: it takes RTL and specifications through verification planning, environment and test implementation, simulation, coverage analysis, and report delivery.

The package bundles these common workflows:

| Workflow | Purpose |
| --- | --- |
| `toffee-ut:ut` | Full UT verification for a new DUT |

New single-task runs in the source tree default to `toffee-ut:ut` unless overridden in your config (for pip releases, check `--help`). Global picks a workflow from your prompt—the example prompt above asks for ToffeeUT explicitly.

With pip, run `ucagent apps` to see what is installed and select one via `--app application-ID:workflow-name`. With source Make targets, pass `APPLICATION`:

```bash
make test_Adder APPLICATION=toffee-ut:ut  # Run Adder with the ToffeeUT workflow selected explicitly
```

Extensions such as Formal, RTL2Spec, DesignWithPPA, and ACT4 are provided in the source repository, not in the framework wheel. See [Choose an application](https://ucagent.open-verify.cc/en/content/04_case/applications/) for other workflows and their input requirements.

To diagnose build or simulation problems, run the repository's [regression script](https://github.com/XS-MLVP/UCAgent/blob/main/examples/ToffeeUT/README.md) with prewritten tests. See the [simulator guide](https://ucagent.open-verify.cc/en/content/02_usage/15_simulators/) for setup and report locations.

## Inspect results and continue tasks

When using ToffeeUT with its default layout, results are written relative to the directory where you launched UCAgent (adjust accordingly if you pick another workflow or custom paths):

- **Global tasks:** Results are in `workspace/task-*/ut_project/`.
- **`make test_Adder`:** Results are in `workspace/task-N@Adder@toffee-ut@ut/ut_project/`.

Within that directory, `docs/` holds specifications and delivery reports, `tests/` holds tests, and `results/` holds execution records and coverage. See [Results analysis](https://ucagent.open-verify.cc/en/content/01_start/06_summary/).

In Global, enter “Continue task task-1” with the actual task ID to resume a paused task. In a single-task console, use `task_status` for progress and `loop` to continue.

Reusing a workspace resumes its project. To create another project, pip users can run `ucagent global --root workspace_B --backend opencode --ui tui --log`; source users can run `make global WORKSPACE=workspace_B`.

## TUI layout and basic controls

### Global home and task views

`make global` or the pip command above opens **Global home**. Enter verification requests in the conversation; the Agent tree on the right shows tasks and their status. Select a Super (task lead) or Sub (subtask worker) to inspect execution, and press `Esc` to go back. Switching views keeps tasks running.

Single-task and Super/Sub execution views contain:

- **Mission (left):** Stage progress, changed files, and tool calls. Super views also list Subs.
- **Messages (right):** The selected Agent's model responses, tool calls, and results.
- **Console (bottom):** Runtime logs, command output, and a command input field.

Stage colors: the default text color means pending, 🔴 red marks the current stage, 🟢 green marks earlier stages that were not skipped (check `task_status` for completion and `evidence_status` for acceptance), and 🟡 yellow means skipped. A `*` marks an extra check: 🔵 blue for LLM suggestions after failures, 🟢 green for LLM review after passing, and 🔴 red for human review.

### Common shortcuts

- `Ctrl+Left/Right`: Resize the left and right panels; you can also drag the divider.
- `Ctrl+Up/Down`: Resize the Console in execution views.
- `Tab`: Complete Console commands; `Up/Down`: Browse command history.
- `PageUp / PageDown`: Browse Console output. Page down to the end to resume following it. Press `Esc` to dismiss help, completion or paging. On a child page, press it again to go back.
- `F1` / `Ctrl+T`: Show shortcuts / choose a theme in execution views.
- `Ctrl+C`: Cancel this session's latest foreground operation. To pause the task, enter `pause` in the Single or Super view.
- Press `Ctrl+Q` to go up one page or return from the root TUI to Console.

### Common interactive commands

In the **Global conversation**, describe tasks directly, or enter `/agents` for Agent status and `/help` for commands. Enter `/quit` to return to Console, then `q` to close this Global controller. Submitted tasks continue running.

In a **single-task or Super Console**, use `task_status` for stage progress, `status` for run statistics, `tool_list` to list tools, `loop` to continue, and `help` for commands. At the task root, enter `q` to return to Console, then `q` again to disconnect. Reconnect with `ucagent attach --path <task-directory>`. Use `stop` to end the execution.

See the [TUI guide](https://ucagent.open-verify.cc/en/content/02_usage/04_tui/) and [Global Agent guide](https://ucagent.open-verify.cc/en/content/02_usage/13_global_agent/) for more controls.

## Manage tasks through the Web interface

After pip installation, run:

```bash
ucagent master  # Start Web management with persistent storage in ./workspace
```

From the source repository, run:

```bash
make as_master  # Start the same Web management service from source
```

Visit `http://localhost:8800` to open the dashboard.

### Basic operations

1. Open **Launch**, choose an application workflow and select **Single** or **Multi**.
2. Select the inputs and check the DUT and backend. Expand **Launch preview** to review the command. Click **Launch Task**, then **Open Task** when the receipt arrives. CLI tasks in the same workspace appear in the task list automatically.
3. Use **Tasks** to inspect execution status, preparation logs, and runtime logs. To interrupt a task, toggle **Show delete** to reveal **Stop** when needed.
4. In the dashboard's Agent list, click **Open** to open the Agent control page and inspect stages and artifacts. Click **Web Terminal** for an online terminal. If the button is unavailable, run `terminal_api_start` in that Agent's command input to enable the terminal service.
5. Restart Master with the same workspace. In **Tasks**, open the task details to inspect history or follow **Resume task in Launch** to confirm under **Resume Task**.

### Upload files and review results

- **Launch** lets you select or upload RTL and requirements, choose a workflow, preview the command and submit a task.
- **Agent:** Inspect stage artifacts and file diffs. Configure human review (HM), skipping (Skip), and LLM checks (LFail/LPass), individually or in bulk.

See the [Web Master guide](https://ucagent.open-verify.cc/en/content/02_usage/07_web_master/) for container deployment, connecting existing Agents, and complete instructions.

## Common questions

**Cannot find the `ucagent` command?**

Pip users should activate the installation's virtual environment. Source users should activate the virtual environment containing the installed dependencies, then run Make commands from the repository root.

**Missing `examples/Adder` or Make targets?**

These resources come with the source repository. Pip users can use their own DUT or the tutorial example.

**Model connection or RTL build failure?**

Confirm a conversation works in OpenCode, and run `picker --check` as described in the installation guide to check the build environment. See [Runtime troubleshooting](https://ucagent.open-verify.cc/en/content/02_usage/14_troubleshooting/) for diagnostics.

**How can I improve verification quality?**

Add [LLM stage review](https://ucagent.open-verify.cc/en/content/02_usage/06_llm_check/) or [human review](https://ucagent.open-verify.cc/en/content/02_usage/02_assit/). Before delivery, review actual test results, coverage goals, and unverified areas.

See the [FAQ](https://ucagent.open-verify.cc/en/content/02_usage/05_faq/) for more questions.

## More help

- [Discover UCAgent](https://ucagent.open-verify.cc/en/content/01_start/05_architecture/)
- [User Guide](https://ucagent.open-verify.cc/en/content/user/)
- [Developer Guide](https://ucagent.open-verify.cc/en/content/03_develop/00_index/)
- [Global Agent quickstart](https://ucagent.open-verify.cc/en/content/02_usage/13_global_agent/)
- [TUI guide](https://ucagent.open-verify.cc/en/content/02_usage/04_tui/)
- [CLI options](https://ucagent.open-verify.cc/en/content/02_usage/03_option/)
- [GitHub Issues](https://github.com/XS-MLVP/UCAgent/issues)

## Contributing

Issues and Pull Requests are welcome!

<div align="center">
<img src="https://raw.githubusercontent.com/XS-MLVP/UCAgent/main/.github/group.png"/>
</div>
