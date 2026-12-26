
# Start the run build workflow

The examples use task-1 for the build and task-2 for incremental work. Substitute the directories printed by Master. Select the stopped build task for evaluation.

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

This minimal example only shows the bare structure. For real requirements, spell out each tool's inputs and outputs, error handling, Checker evidence, and acceptance criteria; otherwise, the Agent has to make too many design calls during the first stage.

## 2. Prepare Sample Inputs

Place a smaller but complete case in `~/work/ucagent_tasks/docx/input/test_input/`:

```text
test_input/
├── content.md
├── document_requirements.md
└── assets/
    └── architecture.png
```

Save the [sample body](#sample-body) as `test_input/content.md`. Create `document_requirements.md` alongside it, for example:

```markdown
Use A4 portrait pages with 2.5 cm margins. Preserve heading levels 1 and 2 and include both in the table of contents.
Use SimSun for body text. If unavailable, use Noto Serif CJK SC. Record the font choice in the generation report.
Bold table headers and center page numbers in the footer. Keep image alt text and proportions; limit width to 15 cm.
If a referenced image is missing, stop and list its path in the validation report. On success, write document.docx.
```

When using the sample body text below, you can copy the document screenshot as `assets/architecture.png`:

```bash
assets=~/work/UCAgent/docs/content/04_case/03_workflow_builder/resource
cp "$assets/workflow_builder_running.png" \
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
inputs="$HOME/work/ucagent_tasks/docx/input"
for file in guide.md test_input/content.md test_input/document_requirements.md test_input/assets/architecture.png; do
  test -s "$inputs/$file" || echo "Missing or empty: $inputs/$file"
done
```

Expect `make configure-check` to pass and the loop to print nothing. Fix each `Missing or empty` file before continuing. If you need a proxy, enable it in [Environment Configuration](00_overview.md#environment-configuration).

## 4. Start Supervised Mode

Launch the TUI directly:

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" run
```

The `run` target defaults to `--loop`, so the Agent picks up and advances tasks on its own. To watch from another terminal, run the same command inside tmux as shown below. Let the Agent write the business files itself; if it fails repeatedly, check the Builder's workflow conventions, guide, and Checkers.

![Workflow Builder Runtime Interface](../resource/workflow_builder_running.png)

## 5. Observe Progress

The first stage writes `requirements_manifest.yaml`, `input_example_manifest.yaml`, and `workflow_implementation_plan.md` under `workspace/task-1@workflow@ucagent@yaml/wfgen/`. The second stage produces `workflow_build.yaml`. The Builder then creates a scaffold at `workspace/task-1@workflow@ucagent@yaml/workflow/` and fills it out. Each stage appends its own plan record and preserves earlier records.

Check periodically:

```bash
find ~/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml/wfgen -maxdepth 1 -type f -print
find ~/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml/workflow -maxdepth 2 -type f | head
```

Do not abort just because a single model call takes a long time. Look for real failure signals instead: consecutive failures, repeated checks with unchanged file timestamps, continuous context compaction, or explicit stack traces.

## 6. Post-Build Verification {#6-post-build-verification}

Switch to the generated project. Check its README for system dependencies, such as Chinese fonts for this example. If the workflow renders pages with LibreOffice, check that it is installed. Install the Python dependencies from the generated `requirements.txt`. On first use, `setup.py` writes a separate `.workflow/local/environment.yaml` and updates configuration blocks in `Makefile` and `ucagent_setup.sh`.

```bash
export UCAGENT_HOME="${UCAGENT_HOME:-$HOME/work/UCAgent}"
export UCAGENT_VENV="${UCAGENT_VENV:-$UCAGENT_HOME/.venv}"
source "$UCAGENT_VENV/bin/activate" || exit 1
cd ~/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml/workflow || exit 1
python -m pip install -r requirements.txt
python3 setup.py --non-interactive --set ucagent_home="$UCAGENT_HOME" \
  --set ucagent_venv="$VIRTUAL_ENV" --set python="$VIRTUAL_ENV/bin/python"
make configure-check
make check
make check_example
```

**If you need a proxy**, the generated project has its own settings and does not read the Builder's `.workflow_builder/local.mk`. Set `HTTP_PROXY` and `HTTPS_PROXY`, append `--set proxy_enabled=true --set http_proxy="$HTTP_PROXY" --set https_proxy="$HTTPS_PROXY"` to the `python3 setup.py` command above, and rerun configuration and checks. The generated startup script clears `ALL_PROXY`.

`make configure-check` validates local settings, `make check` runs static checks and unit tests, and `make check_example` only checks the sample input. Passing all three does not mean a DOCX has been generated.

**To use LangChain**, load the [model API settings](../../../02_usage/01_direct.md#1-configure-the-model) in this terminal. The generated project's `make run` does not use the Builder's `RUN_EXTRA`. Set `key_name` in the generated `config.yaml` as shown. Merge it into the existing `common.agent` mapping, keeping `loop_settings` and the other fields:

```yaml
common:
  agent:
    backend:
      key_name: langchain
```

In the generated project, run `python -m ucagent config explain agent.backend.key_name --role single --config ./config.yaml`. Confirm that `agent.backend.key_name` is `langchain`, then rerun `make check`. Replace `example` below with the actual sample name.

Check the sample name in the generated README. If the directory is `input/example/`, run `make run TARGET=example` here or use [runtime evaluation](02_evaluate_workflow.md#running-evaluation). Run `ucagent tasks --root .` in the generated project to find the task ID. In the corresponding `task-N@example@ucagent@yaml/` directory, open `output/example/document.docx` and compare the table, images and fonts with `generation_report.json` and `validation_report.json`. Keep the exit code and logs on failure.

## Common Failures

- `missing guide file`: `WS` should point to the `workspace/` directory under the business root, not the business root itself.
- TUI did not start automatically: Confirm you used the Builder's `run` target and did not clear `RUN_LOOP_ARGS`.
- `make run` creates a numbered task. From the generated project root, restart a stopped task with `ucagent resume TASK --root .`. Packaging and incremental evaluation exclude numbered task directories.
- Missing referenced file: Check whether the workflow build spec mistakenly points to a future output file as an existing reference.
- Repeated stage failures: First examine the Checker's accurate description in the TUI, then check the "Issues and Fixes" section of `workflow_implementation_plan.md`.

## Ready-to-Use Sample Body Text {#sample-body}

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

## tmux Startup and Viewing

Start the build in tmux, then attach from another terminal in read-only mode:

```bash
tmux new-session -s ucagent_workflow_builder -c "$HOME/work/UCAgent/examples/workflow_builder"
# In tmux:
make WS="$HOME/work/ucagent_tasks/docx/workspace" run
# In another terminal:
tmux attach -t ucagent_workflow_builder -r
```

A read-only attach will not forward keystrokes to the TUI. To stop the run, switch to the writable session, type `stop` in UCAgent, and wait for the process to exit. `Ctrl+C` only cancels foreground work, and `q` in the TUI only detaches the view—don't kill the tmux session directly and leave tasks running in the background.

## Stage Observation Table

| Observation Result | Judgment | Next Step |
| --- | --- | --- |
| Tool calls continue to change, files increase | Normal execution | Continue supervision |
| Same Checker fails 1–2 times with content changes | Agent is fixing | Do not intervene |
| Same error repeats with no file changes | Likely a workflow rule or guide issue | Check the stage GuideDoc and Checker |
| Automatic retry after model stream anomaly | External call interruption | Observe if retry recovers |
| Full re-read immediately after compression | Context strategy issue | Limit reads and revise parent guide |

## Artifact Inspection Order

After the build finishes, check `workflow_implementation_plan.md` first to confirm it covers every stage and issue log, then verify that the tools and Checkers in `workflow_build.yaml` add concrete detail beyond the raw requirements. Next, review the public files in `workflow/`, config registrations, source analysis in the developer docs, and environment entry points before running Make acceptance checks. Checking the design first saves you from running expensive checks repeatedly when obvious gaps remain.
