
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
ucagent --agent-mode multi --backend opencode --tui --log  # Open the Global TUI with OpenCode and logging enabled
```

In the Global conversation, enter:

> Perform ToffeeUT verification on Adder.

Launching from `my-project/` above automatically creates the `workspace/` project directory. The first task's verification results are in:

```text
my-project/workspace/output/task-000001/workspace/ut_project/
```

Inside it, `docs/` holds specifications and reports, `tests/` holds tests, and `results/` holds run records and coverage. Replace `task-000001` with the actual task ID.

## Install and use from source

### 1. Clone and install dependencies

```bash
git clone https://github.com/XS-MLVP/UCAgent.git  # Clone the source into a UCAgent folder in the current directory
cd UCAgent  # Enter the repository root for the source commands below
python3 -m venv .venv  # Create a separate Python virtual environment in the repository
source .venv/bin/activate  # Activate the repository virtual environment
python -m pip install --upgrade pip  # Update pip in the active virtual environment
python -m pip install .  # Install UCAgent and dependencies from this source and register the ucagent command
```

Run all Make commands below from the repository root, and remember to activate `.venv` in each new terminal. Make targets run directly against your local checkout; if you edit the source and want the `ucagent` CLI command updated too, rerun `python -m pip install .`.

### 2. Start verification

Both commands below verify the bundled 64-bit **Adder** in [examples/Adder/Adder.v](examples/Adder/Adder.v). Its [requirements](examples/Adder/README.md) are in Chinese and request Chinese verification artifacts. For a self-contained example with English requirements, use the [Adder tutorial](https://ucagent.open-verify.cc/en/content/01_start/02_normal_mode/).

```bash
make multi  # Open the Global conversation and wait for a verification request
```

In the Global conversation, enter:

> Perform ToffeeUT verification on examples/Adder.

`make multi` creates `workspace/` under the repository root, and your first task's outputs land in `workspace/output/task-000001/workspace/ut_project/` (swap in your actual task ID). While it runs, click the task (Super) in the Agent tree on the right of the Global TUI to inspect its stage progress, messages, and logs.

You can also run the bundled Adder directly in single-task mode:

```bash
make test_Adder  # Prepare workspace/Adder and start single-task Adder verification
```

Both entry points default to OpenCode. Note that `make test_Adder` refreshes the input files without resetting stage progress—use an empty workspace for a clean run, or run `make continue_Adder ARGS='--tui --loop'` to pick up where you left off. Because the example Adder has a deliberate bit-width bug, check individual test outcomes and CASE reports to tell a real DUT defect apart from a build or simulator issue. Run `make help` to see other Make variables.

## Workflow selection

A workflow defines verification stages, artifacts, and acceptance criteria. Start with **ToffeeUT**: it takes RTL and specifications through verification planning, environment and test implementation, simulation, coverage analysis, and report delivery.

The package bundles these common workflows:

| Workflow | Purpose |
| --- | --- |
| `toffee-ut:ut` | Full UT verification for a new DUT |

New single-task runs in the source tree default to `toffee-ut:ut` unless overridden in your config (for pip releases, check `--help`). Global picks a workflow from your prompt—the example prompt above asks for ToffeeUT explicitly.

With pip, run `ucagent --list-apps` to see what is installed and select one via `--application application-ID:workflow-name`. With source Make targets, pass `APPLICATION`:

```bash
make test_Adder APPLICATION=toffee-ut:ut  # Run Adder with the ToffeeUT workflow selected explicitly
```

Extensions such as Formal, RTL2Spec, DesignWithPPA, and ACT4 are provided in the source repository, not in the framework wheel. See [Choose an application](https://ucagent.open-verify.cc/en/content/04_case/applications/) for other workflows and their input requirements.

To diagnose build or simulation problems, run the repository's [regression script](https://github.com/XS-MLVP/UCAgent/blob/main/examples/ToffeeUT/README.md) with prewritten tests. See the [simulator guide](https://ucagent.open-verify.cc/en/content/02_usage/15_simulators/) for setup and report locations.

## Inspect results and continue tasks

When using ToffeeUT with its default layout, results are written relative to the directory where you launched UCAgent (adjust accordingly if you pick another workflow or custom paths):

- **Global tasks:** Results are in `workspace/output/task-*/workspace/ut_project/`.
- **`make test_Adder`:** Results are in `workspace/Adder/ut_project/`.

Within that directory, `docs/` holds specifications and delivery reports, `tests/` holds tests, and `results/` holds execution records and coverage. See [Results analysis](https://ucagent.open-verify.cc/en/content/01_start/06_summary/).

In Global, enter “Continue task task-000001” with the actual task ID to resume a paused task. In a single-task console, use `task_status` for progress and `loop` to continue.

Pointing at the same workspace resumes that project. To start a separate one, pass a new directory—`ucagent workspace_B --agent-mode multi --backend opencode --tui --log` for pip, or `make multi MULTI_WORKSPACE=workspace_B` from source.

## TUI layout and basic controls

### Global home and task views

`make multi` or the pip command above opens **Global home**. Enter verification requests in the conversation; the Agent tree on the right shows tasks and their status. Select a Super (task lead) or Sub (subtask worker) to inspect execution, and press `Esc` to go back. Switching views keeps tasks running.

Single-task and Super/Sub execution views contain:

- **Mission (left):** Stage progress, changed files, and tool calls. Super views also list Subs.
- **Messages (right):** The selected Agent's model responses, tool calls, and results.
- **Console (bottom):** Runtime logs, command output, and a command input field.

Stage colors: the default text color means pending, 🔴 red marks the current stage, 🟢 green means completed, and 🟡 yellow means skipped. A `*` marks an extra check: 🔵 blue for LLM suggestions after failures, 🟢 green for LLM review after passing, and 🔴 red for human review.

### Common shortcuts

- `Ctrl+Left/Right`: Resize the left and right panels; you can also drag the divider.
- `Ctrl+Up/Down`: Resize the Console in execution views.
- `Tab`: Complete Console commands; `Up/Down`: Browse command history.
- `PageUp / PageDown`: Browse Console output. Page down to the end to resume following it. In single-task mode, `Esc` closes help first; with the input focused and help closed, it clears the draft.
- `F1` / `Ctrl+T`: Show shortcuts / choose a theme in execution views.
- `Ctrl+C`: Cancel the active request on Global home, request foreground cancellation in a single task, or request a pause on a Super page. From a Sub, return to its parent Super first.
- `Ctrl+Q`: Return from Global home or a single-task TUI to Console while tasks keep running; in Super/Sub views, go back.

### Common interactive commands

In the **Global conversation**, describe tasks directly, or enter `/agents` for Agent status and `/help` for commands. `/quit` exits Global and stops its child processes.

In a **single-task or Super Console**, use `task_status` for stage progress, `status` for run statistics, `tool_list` to list tools, `loop` to continue, and `help` for commands. In a single-task TUI, `q` returns to the ordinary Console, and `tui` reopens the interface. Use `shutdown` to stop the entire single-task instance.

See the [TUI guide](https://ucagent.open-verify.cc/en/content/02_usage/04_tui/) and [Global Agent guide](https://ucagent.open-verify.cc/en/content/02_usage/13_global_agent/) for more controls.

## Manage tasks through the Web interface

After pip installation, run:

```bash
ucagent --as-master-persist --as-master  # Start Web management with persistent storage in ./workspace
```

From the source repository, run:

```bash
make as_master_persist  # Start the same Web management service from source
```

Visit `http://localhost:8800` to open the dashboard.

### Basic operations

1. Open **Projects** and enter the project workspace. For a new project, select `multi`, set Backend to `opencode`, and click **Create / open project**. For an existing CLI project, enter its workspace path and use **Read existing project**.
2. Click **Start / resume**, then **Open console** to enter Global and describe your verification task.
3. Use **Task** to inspect execution status, preparation logs, and runtime logs. Use the stop action to interrupt a task when needed.
4. In the dashboard's Agent list, click **Open** to open the Agent control page and inspect stages and artifacts. Click **Web Terminal** for an online terminal. If the button is unavailable, run `terminal_api_start` in that Agent's command input to enable the terminal service.
5. On your next visit, open the same workspace in **Projects** and click **Start / resume** to continue the project.

### Upload files and review results

- **Launch:** Create a workspace, upload RTL and specifications, parse modules, compile, and preview the launch command in the browser.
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
