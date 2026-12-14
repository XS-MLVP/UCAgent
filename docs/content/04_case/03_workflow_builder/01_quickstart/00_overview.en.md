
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

The DOCX business workflow may ultimately use `python-docx`, Pillow, LibreOffice, or font packages, but these are business dependencies of the generation workflow and should be declared in the generated product's `requirements.txt`, `setup.py`, and documentation. Workflow Builder does not require all future business dependencies to be pre-installed before startup.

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

`guide.md` describes the workflow to be generated; `test_input/` contains sample data for the build process to understand input contracts and create example targets, not the final output directory of the business workflow. Sample materials should be as small as possible, publicly available, and reusable, without containing real secrets or large production files.

## Four-Step Reading Order

1. [Start the build workflow](01_build_workflow.md): Prepare DOCX requirements and generate `workspace/workflow/`.
2. [Start the evaluation workflow](02_evaluate_workflow.md): Review tools, Checker, process, and environment separately.
3. [Start the incremental workflow](03_incremental_workflow.md): Handle only approved issues and user suggestions.
4. [Use the build and evaluation console](04_console.md): Read reports, batch approvals, view build designs, and versions.

## Environment Configuration

The following assumes the source code is located at `~/work/UCAgent`, and the case business root directory is `~/work/ucagent_tasks/docx`. Replace paths if different and confirm Python and workspace during configuration.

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

For model setup, see [Direct Usage](../../../02_usage/01_direct.md#1-configure-the-model). The Builder's `setup.py` saves machine-local settings in `.workflow_builder/local.mk` and does not modify `~/.bashrc`. A `WS=...` assignment on the Make command line overrides the saved workspace.

## Criteria for Successful Completion

After completing this set of documents, you should be able to confirm the following facts:

- `~/work/ucagent_tasks/docx/workspace/workflow/` exists, containing configuration, tools, Checker, GuideDoc, user documents, and environment facilities.
- The build process is not "faked" by manually writing business products; each stage is completed by the actual Agent and verified by the Checker.
- `eval/` contains structured reports saved by evaluation type, with key issues that can be approved in the console.
- The incremental process has an independent run id, candidate directory, and historical versions, with deterministic checks passing after repair.
- Users can distinguish the Makefile of the build workflow from the Makefile of the generated workflow itself.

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

The following paths start from the business root directory `~/work/ucagent_tasks/docx/`. The first layer of input is the build requirement for Workflow Builder, located in `input/`; the second layer is the business target that the generated workflow will process, located in `workspace/workflow/input/<TARGET>/`. Build samples will be converted to the generated workflow's `input/example/`, but users should not manually create the entire `workflow/` before the build.

| Moment | User Preparation | Agent Generation |
| --- | --- | --- |
| Before Build | `input/guide.md`, `input/test_input/` | None |
| During build | Review requirements and observe the TUI | `workspace/wfgen/`, `workspace/workflow/` |
| Before a business run | Configure the generated workflow; use `example` or create `workspace/workflow/input/<TARGET>/` | None |
| After a business run | Review results | `workspace/workflow/output/<TARGET>/` (default output root) |

## Suggested Retained Run Records

When running a new business for the first time, record the build start time, workspace, tmux session, UCAgent version, current stage, number of stage failures, and final return code. If a stage exceeds ten minutes, also record the most recent tool invocation and target file timestamps. This information helps distinguish between normal long generation, Checker retries, context idle loops, and model connection anomalies.

## Quick Start Does Not Skip Acceptance

Change to `~/work/ucagent_tasks/docx/workspace/workflow` and run `make configure` on first use. The generated workflow stores `.workflow/local/environment.yaml` separately from the Builder's `.workflow_builder/local.mk`. Follow the [post-build checks](01_build_workflow.md#6-post-build-verification) in order: `make configure-check`, `make check`, then `make check_example`. In a full business run, the Checker must also reopen the DOCX and verify its structure and reports.
