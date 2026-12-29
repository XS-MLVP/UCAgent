
# Quick Start Overview: Using the DOCX Workflow

Start with an empty business directory and generate a UCAgent workflow that produces a DOCX document from text, images, and layout requirements. Then run static evaluations, approve findings, and apply an incremental fix. The console lets you follow the process. The example illustrates how to use Workflow Builder; the DOCX generator can be implemented in different ways.

## Required Dependencies

| Dependency | Purpose | Check Command |
| --- | --- | --- |
| Linux or compatible shell environment | Running Makefile, tmux, and UCAgent commands | `bash --version` |
| GNU Make | Unified startup for build, evaluation, incremental, and console | `make --version` |
| Python 3.11 or later | Running UCAgent, the setup script, and the console | `python3 --version` |
| Installed UCAgent virtual environment | Executing actual Agent processes | `test -x "$UCAGENT_VENV/bin/python"` |
| tmux | Shared terminals, child-workflow supervision during builds, and runtime evaluation | `tmux -V` |
| PyYAML and other UCAgent dependencies | Parsing configuration and structured data | Install via UCAgent's own installation method |

The DOCX workflow may eventually use `python-docx`, Pillow, LibreOffice, or font packages, but those belong to the generated workflow and are declared in its `requirements.txt`, `setup.py`, and docs. You do not need to pre-install them before starting Workflow Builder.

## Files That Should Exist Before Starting

```text
docx/                       # Business root directory for this example
└── input/
    ├── guide.md
    └── test_input/
        ├── content.md
        ├── document_requirements.md
        └── assets/
```

`guide.md` describes the workflow you want to build; `test_input/` provides sample data so the build process can infer the input format and populate an example target (it is not the final output directory). Keep sample files small, public, and reusable, with no real secrets or large production files.

## Four-Step Reading Order

1. [Start the build workflow](01_build_workflow.md): Prepare DOCX requirements and generate `workspace/task-1@workflow@ucagent@yaml/workflow/`.
2. [Start the evaluation workflow](02_evaluate_workflow.md): Review tools, Checkers, pipeline config, and environment separately.
3. [Start the incremental workflow](03_incremental_workflow.md): Handle only approved issues and user suggestions.
4. [Use the build and evaluation console](04_console.md): Read reports, batch-approve findings, and inspect build designs and versions.

## Environment Configuration

The examples below assume the source checkout is at `~/work/UCAgent` and the business root is `~/work/ucagent_tasks/docx`. Adjust the paths if yours differ, and verify the Python and workspace settings during setup.

Execute in the Workflow Builder directory:

```bash
cd ~/work/UCAgent/examples/workflow_builder
export UCAGENT_HOME="$HOME/work/UCAgent"
export UCAGENT_VENV="$UCAGENT_HOME/.venv"
source "$UCAGENT_VENV/bin/activate"
python setup.py --non-interactive --set UCAGENT_HOME="$UCAGENT_HOME" --set UCAGENT_VENV="$UCAGENT_VENV" \
  --set PYTHON="$UCAGENT_VENV/bin/python" --set WS="$HOME/work/ucagent_tasks/docx/workspace"
make configure-check
make configure-show
```

For the default backend, [connect a model in OpenCode](../../../01_start/00_installation.md#3-configure-the-model-backend). For LangChain, [configure the model API](../../../02_usage/01_direct.md#1-configure-the-model), then append `RUN_EXTRA='--backend langchain'` to the Builder's `make run` and evaluation commands. If the incremental command already sets `RUN_EXTRA`, add `--backend langchain` inside the same quotes.

The Builder's `setup.py` saves machine-local settings in `.workflow_builder/local.mk` and does not modify `~/.bashrc`. A `WS=...` assignment on the Make command line overrides the saved workspace.

If your model connection requires a proxy, append `--set WORKFLOW_BUILDER_PROXY_ENABLED=1 --set HTTP_PROXY="$HTTP_PROXY" --set HTTPS_PROXY="$HTTPS_PROXY"` to the `python setup.py` command above and rerun setup and the checks. Set the proxy URLs first, without credentials. `HTTP_PROXY` is required when enabled. The default configuration removes HTTP, HTTPS and ALL_PROXY settings from processes launched by Make, so a connection that works in your shell can still fail under `make run`.

## Criteria for Successful Completion

Once you finish this walkthrough, verify that:

- `~/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml/workflow/` exists and contains the config, tools, Checkers, GuideDoc, user docs, and environment scripts.
- Each stage ran through the actual Agent and passed its Checker rather than using hand-written business files.
- `eval/` stores structured reports by evaluation type, and key issues can be approved in the console.
- The incremental run has its own run id, candidate directory, and version backups, and deterministic checks pass after the fix.
- You can tell the Builder's Makefile apart from the generated workflow's Makefile.

![Common Build Workspace Structure](../resource/build_workspace_structure.png)

## Recommended Installation Order

Workflow Builder requires UCAgent source code and an available Python environment. First complete [Source Installation](../../../01_start/00_installation.md#path-b-source-installation), then configure this directory. When using other virtual environments, change `UCAGENT_VENV` to the actual path of that environment and confirm `PYTHON` during interactive configuration. Basic system tools can be installed according to the distribution, such as Ubuntu/Debian using:

```bash
sudo apt-get update
sudo apt-get install -y make tmux python3 python3-venv
cd ~/work/UCAgent
test -x .venv/bin/python
```

Install business dependencies such as LibreOffice and fonts according to the generated workflow's environment instructions before running it. Its `requirements.txt` lists the Python dependencies.

## Two Layers of Input for This Case

Paths below start from `~/work/ucagent_tasks/docx/`. The first input layer is the build spec for Workflow Builder under `input/`; the second is the runtime target processed by the generated workflow under `workspace/task-1@workflow@ucagent@yaml/workflow/input/<TARGET>/`. The Builder turns your sample into `input/example/` inside the generated workflow—do not create `workflow/` by hand before running the build.

| Moment | User Preparation | Agent Generation |
| --- | --- | --- |
| Before Build | `input/guide.md`, `input/test_input/` | None |
| During build | Review requirements and observe the TUI | `workspace/task-1@workflow@ucagent@yaml/wfgen/`, `workspace/task-1@workflow@ucagent@yaml/workflow/` |
| Before a business run | Configure the generated workflow; use `example` or create `workspace/task-1@workflow@ucagent@yaml/workflow/input/<TARGET>/` | None |
| After a business run | Review results | `workspace/task-1@workflow@ucagent@yaml/workflow/task-N@<TARGET>@ucagent@yaml/output/<TARGET>/` (default output root) |

## Suggested Retained Run Records

On your first run with a new task, jot down the build start time, workspace, tmux session, UCAgent version, active stage, stage failure count, and final exit code. If a stage runs past ten minutes, also note the latest tool call and target file timestamps. These notes help tell a normal long generation apart from Checker retries, context loops, or model connection drops.

## Quick Start Does Not Skip Acceptance

Change to `~/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml/workflow` and run `make configure` on first use. The generated workflow saves `.workflow/local/environment.yaml` separately from the Builder's `.workflow_builder/local.mk`. Run the [post-build checks](01_build_workflow.md#6-post-build-verification) in order: `make configure-check`, `make check`, then `make check_example`. During a full business run, the Checker also reopens the generated DOCX to verify its structure and reports.
