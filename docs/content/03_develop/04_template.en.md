
# Template Files and Generated Artifacts

Use `guide_doc` to **explain the work** to an agent, a workspace template (`template`) to **create initial files**, and a [checker](07_checkers.md) to **enforce requirements** on the output. You can configure them separately.

## Relevant Directories in the Workspace

The [two-stage documentation workflow](08_mini_example.md) takes project materials and writing instructions as inputs. The second stage reads the analysis from the first. Here are the main files in the workspace after a run:

```text
output/
├── Calculator/README.md                # Project materials
├── guide_doc/
│   ├── project_analysis_guide.md       # Analysis instructions
│   └── documentation_template.md       # Document format for the agent to read
└── documents/
    ├── Calculator_analysis.md          # Written in stage one
    └── Calculator_documentation.md     # Written in stage two
```

The agent reads `documentation_template.md` as a reference. It does not cause the framework to pre-create any output. The workflow sets `output: documents`; override it at launch with `--output`.

## Differences Between guide_doc and Templates

### guide_doc

Files in `guide_doc/` are runtime references contributed by active applications and plugins or supplied through `--guide-doc-path`. The last directory argument supplies the base document set, and file arguments join it by filename. Plugin documents are merged according to the [document copy policies](09_plugins.md#guide-doc-copy-policies). A stage uses `reference_files` to declare files to read through `ReadTextFile`.

`guide_doc` should clearly specify:

- The objective of the current stage, available inputs, and allowed write paths;
- The complete format, field order, tags, and evidence requirements of the artifacts;
- A complete reference example from title to end;
- How to check inputs, fix artifacts, and re-call `Check` upon failure.

Runtime paths are relative to the workspace. When referencing a file in a prompt, use a workspace path such as `guide_doc/project_analysis_guide.md`.

### Generation Templates

When a workflow declares a workspace template, UCAgent uses Jinja2 to render filenames and text at startup. To try it, add `template: report` at the top level of the next section's `config.yaml`. Create `templates/report/{{ DUT }}.md` containing `Project: {{ DUT }}`. Add `--template-dir ./templates` to the launch command. For the target `Calculator`, this creates `report/Calculator.md` containing `Project: Calculator` in the workspace.

Use double braces `{{ DUT }}` in template files and single braces `{DUT}` in stage YAML. Here the template directory `report/` is separate from `output/`, where the agent writes the analysis. If an application workflow declares its own template directory, `--template-dir` cannot redirect it to a different one.

Rendering is skipped by default when the destination directory already exists. Managed workflows preserve existing content. Standalone runs can use `--overwrite-template` to render again. With `template_target`, only files supplied by the template are overwritten. Without a target, the renderer uses the template directory's name and replaces the entire destination directory. Pass a YAML mapping to `--template-values <yaml-file>` to override values for file rendering. Stage configuration and Checker rules are unaffected.

Applications can also create files with dedicated tools. For instance, `toffee-ut:ut` declares `template: null` and uses `UTProject(action="scaffold")` to initialize a [unit testing project](../04_case/toffee_ut/project.md#workspace).

## How to Add a Custom guide_doc

Create files in the workflow directory, for example:

```text
MyWorkflow/
├── guide_doc/
│   └── project_analysis_guide.md
└── config.yaml
```

This framework-only example defines the stage directly in `config.yaml`:

```yaml
applications: []
stage:
  - name: analyze_project
    desc: "Analyze project"
    reference_files:
      - "{DUT}/README.md"
      - "guide_doc/project_analysis_guide.md"
    output_files:
      - "{OUT}/{DUT}_analysis.md"
    task:
      - "Use ReadTextFile to read {DUT}/README.md and guide_doc/project_analysis_guide.md"
      - "Use EditTextFile to write the analysis to {OUT}/{DUT}_analysis.md following the guide"
      - "Run Check, fix any issues, record progress with SetCurrentStageJournal and call Complete"
```

Prepare `MyWorkflow/workspace/Calculator/README.md` and the guide above. You can use the files of the same name from the [Mini example](08_mini_example.md). Connect a model and run this from `MyWorkflow/`:

```bash
ucagent run --standalone ./workspace --dut Calculator --config ./config.yaml --guide-doc-path ./guide_doc --ui tui --loop
```

Open `workspace/guide_doc/project_analysis_guide.md` to confirm the model will read the intended version. In this example, `--guide-doc-path` does not overwrite a file already at that path. After editing the source guide, prepare the inputs in a fresh workspace and test again.

When the task finishes, compare `workspace/output/Calculator_analysis.md` with the guide. This example only checks recorded reads of matched files and the output path. An unmatched `reference_files` pattern does not fail the check. Add a [checker](07_checkers.md) to require inputs to exist or validate document content.

## Tips for Writing Templates

1. Define the structure the machine needs to check first, then add explanatory text. Field names, heading levels, and tags must be unique and stable.
2. Show the true end state in a complete example; do not provide only fragments and let the Agent infer missing sections.
3. Specify when optional sections appear. For example, if there are no action items, say whether to omit that section or write “None”.
4. Keep templates aligned with the active format. When formats change, update `guide_doc`, task prompts, `Checker`, skill assets, and tests together.
5. Do not place API keys, access tokens, or other secrets in templates; runtime snapshots should only store non-sensitive configurations.

## MiniWorkflow Example

The minimal runnable example is located in the repository's [`examples/MiniWorkflow`](https://github.com/XS-MLVP/UCAgent/tree/main/examples/MiniWorkflow). It includes:

- `guide_doc/`: stage reference documents;
- `mini.yaml`: definition of two stages, tools, and `Checker`;
- `my_tools.py` and `my_checkers.py`: extended implementations;
- `Makefile`: prepares `output/` and launches UCAgent.

Read [Custom Development Quick Start](01_quick_start.md) first, then run the [Mini Example](08_mini_example.md). For modifying tools or `Checker`, refer to [Customizing Tools](05_customize.md) and [Checkers](07_checkers.md) respectively.
