
# Start the run build workflow

This section prepares a DOCX case input from scratch and runs the Workflow Builder in supervised mode. The following commands assume the UCAgent repository is located at `~/work/UCAgent` and the business root directory is `~/work/ucagent_tasks/docx`.

## 1. Prepare Business Requirements

First, create the business input directory:

```bash
mkdir -p ~/work/ucagent_tasks/docx/input/test_input/assets
```

Create `~/work/ucagent_tasks/docx/input/guide.md`, clearly defining the goal, input, output, tools, Checker, documentation, and acceptance criteria. You may use the following minimal example and continue to supplement business details:

```markdown

# DOCX Documentation Workflow Requirements

## Goal

Generate a workflow that reads Markdown content, images, and document requirements from a target directory, and outputs deliverable DOCX, processing reports, and structured validation results.

## Inputs

- `input/<TARGET>/content.md`: Body text and heading hierarchy.
- `input/<TARGET>/document_requirements.md`: Paper size, margins, fonts, headers/footers, table of contents, and image requirements.
- `input/<TARGET>/assets/`: Local images referenced in the body text.

## Outputs

- `output/<TARGET>/document.docx`
- `output/<TARGET>/generation_report.json`
- `output/<TARGET>/validation_report.json`

## Tools and Checkers

Tools are responsible for parsing requirements, planning document structure, generating DOCX, and reading the generated results. The Checker validates input completeness, DOCX openability, required sections, images, styles, and report fields. If tools fail, they must return a structured error; pseudo-success files must not be left behind.

## Documentation and Environment

Provide complete user and developer documentation, `requirements.txt`, `setup.py`, a `Makefile`, sample inputs, and the `make check`, `make check_example`, and `make run` entry points.
```

This version is only for explaining the minimum structure. Formal requirements should specify tool inputs/outputs, exception handling, Checker evidence, and business acceptance criteria item by item; otherwise, the Agent will need to make numerous design decisions during the initial phase.

## 2. Prepare Sample Inputs

Place a smaller but complete case in `~/work/ucagent_tasks/docx/input/test_input/`:

```text
test_input/
├── content.md
├── document_requirements.md
└── assets/
    └── architecture.png
```

Include at least one level-two heading, paragraphs, a list, a table, and an image reference. The requirements should specify Chinese font fallback, page size, behavior when images are missing, and the output filename. The generator uses these details to design unit tests and fixtures for the tools and Checkers.

When using the sample body text below, you can copy the document screenshot as `assets/architecture.png`:

```bash
cp ~/work/UCAgent/docs/content/04_case/03_workflow_builder/resource/workflow_builder_running.png \
  ~/work/ucagent_tasks/docx/input/test_input/assets/architecture.png
```

## 3. Check Environment

On first use, follow [Environment Configuration](00_overview.md#environment-configuration) to save the Builder's checkout, virtual environment, and workspace paths in `.workflow_builder/local.mk`. In a new terminal, the commands below preserve existing path settings. If you use custom paths, replace the defaults with the paths you configured:

```bash
export UCAGENT_HOME="${UCAGENT_HOME:-$HOME/work/UCAgent}"
export UCAGENT_VENV="${UCAGENT_VENV:-$UCAGENT_HOME/.venv}"
cd "$UCAGENT_HOME/examples/workflow_builder" || exit 1
source "$UCAGENT_VENV/bin/activate" || exit 1
make configure-check
test -f ~/work/ucagent_tasks/docx/input/guide.md
test -d ~/work/ucagent_tasks/docx/input/test_input
```

Start once the checks pass. Whether you need a network proxy depends on the model service. Keep tokens out of `guide.md` and local path settings.

## 4. Start Supervised Mode

Launch the TUI directly:

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" run
```

The `run` target defaults to `--loop`, so the Agent works through tasks automatically. To watch from another terminal, run the same command in tmux as shown below. Let the Agent generate the business files. If it fails repeatedly, inspect the Builder's workflow contract, guide, and Checker.

![Workflow Builder Runtime Interface](../resource/workflow_builder_running.png)

## 5. Observe Progress

The first stage writes `requirements_manifest.yaml`, `input_example_manifest.yaml`, and `workflow_implementation_plan.md` under `workspace/wfgen/`. The second stage produces `workflow_build.yaml`. The Builder then creates a scaffold at `workspace/workflow/` and fills it out. Each stage appends its own plan record and preserves earlier records.

Check periodically:

```bash
find ~/work/ucagent_tasks/docx/workspace/wfgen -maxdepth 1 -type f -print
find ~/work/ucagent_tasks/docx/workspace/workflow -maxdepth 2 -type f | head
```

Do not terminate immediately due to a single long model call. Continuous failures, repeated checks with unchanged timestamps, continuous context compression, or explicit exception stacks are signals requiring diagnosis.

## 6. Post-Build Verification

The generated workflow has its own `.workflow/local/environment.yaml`. The `setup.py` command below also updates the configuration blocks in `Makefile` and `ucagent_setup.sh`. Run it once per machine and skip it on subsequent checks.

```bash
export UCAGENT_HOME="${UCAGENT_HOME:-$HOME/work/UCAgent}"
export UCAGENT_VENV="${UCAGENT_VENV:-$UCAGENT_HOME/.venv}"
source "$UCAGENT_VENV/bin/activate" || exit 1
cd ~/work/ucagent_tasks/docx/workspace/workflow || exit 1
python3 setup.py --non-interactive --set ucagent_home="$UCAGENT_HOME" \
  --set ucagent_venv="$VIRTUAL_ENV" --set python="$VIRTUAL_ENV/bin/python"
make configure-check
make check
make check_example
```

`make configure-check` runs the generated workflow's `python3 setup.py --check`. `make check` runs static checks and unit tests; `make check_example` checks the bundled input. The build also validates tool calls through local MCP. To run the entire business workflow, choose [runtime evaluation](02_evaluate_workflow.md#running-evaluation) or run `make run TARGET=example` in the generated workflow. If a check fails, keep the exit code and logs.

## Common Failures

- `missing guide file`: `WS` should point to the `workspace/` directory under the business root, not the business root itself.
- TUI did not start automatically: Confirm you used the Builder's `run` target and did not clear `RUN_LOOP_ARGS`.
- Restoring old stages: This is historical `.ucagent` behavior; whether to clear history depends on whether the current run requires resuming.
- Referenced file missing: Check if the workflow build spec incorrectly references future files as current references.
- Repeated stage failures: First examine the Checker's accurate description in the TUI, then check the "Issues and Fixes" section of `workflow_implementation_plan.md`.

## Ready-to-Use Sample Body Text

`input/test_input/content.md` may include:

```markdown

# Workflow Builder User Guide

## Goal

This document explains the workspace, generation, evaluation, and incremental repair processes for engineers using UCAgent for the first time.

## Steps

1. Prepare requirements and sample inputs.
2. Start the build workflow and observe stages.
3. Run static evaluation and approve issues.

## Result Table

| Action | Primary Result |
| --- | --- |
| Build | workflow/ |
| Evaluate | eval/*.json |

![Workflow Architecture](assets/architecture.png)
```

`document_requirements.md` should specify A4 paper size, margins, heading hierarchy, Chinese font fallback, page numbers, table of contents, table styles, maximum image width, behavior when images are missing, and output filename. Images can be copied from a smaller screenshot in the document's `resource/` folder as a sample, but image-only provision without alternative text is not acceptable.

## tmux Startup and Viewing

Start the build in tmux, then attach from another terminal in read-only mode:

```bash
tmux new-session -s ucagent_workflow_builder -c "$HOME/work/UCAgent/examples/workflow_builder"
# In tmux:
make WS="$HOME/work/ucagent_tasks/docx/workspace" run
# In another terminal:
tmux attach -t ucagent_workflow_builder -r
```

Read-only attach does not pass keystrokes to TUI. To stop, enter the writable session, run `shutdown` in UCAgent, and wait for actual process exit. `Ctrl+C` only cancels foreground work, and TUI `q` only detaches the view. Do not delete the tmux session directly and leave child processes or permission daemons running.

## Stage Observation Table

| Observation Result | Judgment | Next Step |
| --- | --- | --- |
| Tool calls continue to change, files increase | Normal execution | Continue supervision |
| Same Checker fails 1–2 times with content changes | Agent is fixing | Do not intervene |
| Same error repeats multiple times, no file changes | Likely contract or guide issue | Check Stage GuideDoc and Checker |
| Automatic retry after model stream anomaly | External call interruption | Observe if retry recovers |
| Full re-read immediately after compression | Context strategy issue | Limit reads and revise parent guide |

## Artifact Inspection Order

After build completion, first verify that `workflow_implementation_plan.md` covers all stages and issue records. Then check whether tools and Checkers in `workflow_build.yaml` are more specific than the original user requirements. Subsequently verify public files in `workflow/`, config registration, developer documentation source analysis, and environment entry points. Only then run Make acceptance. This order avoids repeatedly running expensive checks when obvious design gaps exist.
