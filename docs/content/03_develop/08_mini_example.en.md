
# Two stages for project documentation

`examples/MiniWorkflow/` demonstrates a custom workflow in two stages. The first reads Calculator's README and produces an analysis. The second uses that analysis to write a user guide. The example works with Markdown and requires no RTL compilation or simulation.

## 1. Directory and Inputs

```text
examples/MiniWorkflow/
├── Calculator/README.md
├── guide_doc/
│   ├── project_analysis_guide.md
│   └── documentation_template.md
├── mini.yaml
├── my_tools.py
├── my_checkers.py
└── Makefile
```

In `mini.yaml`, `applications: []` uses the framework on its own, and `output: documents` sets the artifact directory. The Makefile uses `output/` as the management root. On the first run, artifacts go to `examples/MiniWorkflow/output/task-1@Calculator@ucagent@yaml/documents/` by default. Add `--output <name>` to `ARGS` to change the artifact directory.

## 2. Running

Complete the [source installation](../01_start/00_installation.md#path-b-source-installation), activate the virtual environment and reuse the OpenCode setup from the [developer quick start](01_quick_start.md). Run the commands below from the repository root. `make test` uses pytest to check stage assembly and Markdown formatting. `make run` creates a numbered task. Use `ucagent resume task-1 --root output` to resume it.

```bash
python -m pip install pytest
cd examples/MiniWorkflow
make test
make run ARGS="--backend opencode --loop"
```

For [direct API access with LangChain](../02_usage/01_direct.md#1-configure-the-model), replace `--backend opencode` with `--backend langchain`. The Makefile copies the Calculator materials, sets the Python import path and starts UCAgent. To do the same manually instead of `make run`, start with an empty workspace in `examples/MiniWorkflow/`:

```bash
PYTHONPATH=. python3 ../../ucagent.py run ./Calculator --root ./output \
  --config ./mini.yaml \
  --guide-doc-path ./guide_doc/ \
  --stream --ui tui --backend opencode --loop
```

Omit `--loop` if you want to enter `loop` manually in the TUI. `PYTHONPATH=.` makes `my_tools` and `my_checkers` importable from the current directory; the Makefile adds this path automatically.

To connect Codex manually from a separate terminal, use:

```bash
make run ARGS="--mcp full --backend=codex"
```

This starts UCAgent and waits for a client. In another terminal, change into the numbered task directory printed at startup and follow the [manual MCP instructions](../01_start/03_mcp_mode.md#33-manual-dual-terminal-integration-using-codex-as-an-example) to configure and start Codex. The example uses `EditTextFile`, so it enables the full MCP file tool group.

You can also copy the whole `MiniWorkflow/` directory. If the Makefile cannot find the repository's `ucagent.py`, `make run` uses the installed `ucagent` and `make test` only checks a subset of tool and Checker imports. Even if the copy can still find the repository, pytest exercises the original directory. To verify your changes, run `make run` in the copy and check both stages and their outputs below.

## 3. What the Workflow Does

Stage `analyze_project`:

1. Read `Calculator/README.md` and `guide_doc/project_analysis_guide.md`.
2. Write `documents/Calculator_analysis.md` relative to the workspace.
3. Use `CountWords` to see the document's length.
4. `WordCountChecker` enforces 500–2,000 counted units. `MarkdownFormatChecker` flags literal `\n` sequences even in code blocks. For `MARKDOWN_ESCAPED_NEWLINE`, inspect the file and line reported. If examples must show escape sequences, adjust the Checker and add a test for that case.

Stage `generate_documentation`:

1. Read the analysis and `guide_doc/documentation_template.md`.
2. Write `documents/Calculator_documentation.md` relative to the workspace.
3. Use `ExtractSections` to inspect the headings.
4. `WordCountChecker` enforces 800–3,000 counted units. `RequiredSectionsChecker` requires each of these exact level-two headings once, in order: 项目概述, 功能说明, 技术架构, and 使用方法. `MarkdownFormatChecker` checks for escaped line breaks.

Read references with `ReadTextFile` and write artifacts with `EditTextFile`. Tool paths are relative to the task workspace. `reference_files` checks that each matching file was read. `RequiredInputsChecker` also verifies that each required file exists, is readable, and is nonempty. Fix any issues reported by `Check`. In each stage, record the journal with `SetCurrentStageJournal`, then call `Complete` to validate the stage and advance.

## 4. Viewing Results

```bash
cat output/task-1@Calculator@ucagent@yaml/documents/Calculator_analysis.md
cat output/task-1@Calculator@ucagent@yaml/documents/Calculator_documentation.md
```

The example counts Chinese characters and English words together. Checker arguments in `mini.yaml` set the valid range for each stage.

## 5. Modifying the Example

### Adding a Stage

For example, append a stage to the `stage` list in `mini.yaml` that uses the previous stage's output:

```yaml
- name: summarize_documentation
  desc: "Summarize the project documentation"
  task:
    - "Use ReadTextFile to read {OUT}/{PROJECT}_documentation.md"
    - "Use EditTextFile to write {OUT}/{PROJECT}_summary.md"
    - "Use SetCurrentStageJournal to record the stage journal, then call Complete"
  reference_files:
    - "{OUT}/{PROJECT}_documentation.md"
  output_files:
    - "{OUT}/{PROJECT}_summary.md"
```

This stage validates the reading record and output path. Add a Checker if you also need to validate the summary's length or contents.

### Adding a Tool

In `my_tools.py`, extend `UCTool` and use a Pydantic model as `args_schema`. Register the full import path in `ex_tools` in `mini.yaml`. For new file tools, follow the workspace path and read/write policy in [Custom Tools](05_customize.md#file-paths-and-permissions).

### Adding a Checker

In `my_checkers.py`, extend `Checker`. Call `super().__init__()` first. The constructor must accept the framework-provided `cfg`, for example using `**kwargs`. Return `(bool, result)` from `do_check`; for failures, return a stable `error_code`, a specific `error`, and a `next_action`. Register the class import path and arguments in the stage's `checker` list.

Failures from the example Checkers include a stable error code, specific artifact, and next action. Keep this structure in new failure branches, then use a failing input to verify that `Check` returns an actionable `failure_summary`.

## 6. Further Learning

- [Custom Development Intro](01_quick_start.md): Build configuration, tools, and Checkers from scratch.
- [Workflow Configuration](03_workflow.md): Stages, template variables, batching, and stage indexing.
- [Custom Tools](05_customize.md): Local tools and MCP schema.
- [Checkers](07_checkers.md): Lifecycle, diagnostics, and batching conventions.
- [Plugin Development and Release](09_plugins.md): Package workflow resources as installable plugins.
