
# Getting Started with Custom Development

Start with one stage: have the Agent read Calculator's README, write an analysis, and validate it with a Checker. Workflows commonly use four kinds of resources:

- **Workflow configuration:** Defines stages, tasks, reference files, outputs, and Checkers.
- **Tools:** Let the Agent read files, compute results, run tests, or call domain services.
- **Guide documents and templates:** Specify output structure, tags, and evidence formats.
- **Checkers:** Validate stage artifacts using deterministic rules.

The single-stage configuration below uses the inputs, tools, and guide from the [Mini Example](08_mini_example.md).

## 1. Minimum Directory Structure

```text
examples/MiniWorkflow/
├── Calculator/README.md
├── guide_doc/project_analysis_guide.md
├── my_tools.py
├── my_checkers.py
└── quickstart.yaml          # Create this file using the configuration below
```

Create `quickstart.yaml`. The tools, Checker, and input files are already in the repository.

## 2. Workflow Configuration

Save this configuration as `examples/MiniWorkflow/quickstart.yaml`:

```yaml
applications: []
output: documents

ex_tools:
  - "my_tools.CountWords"

template_overwrite:
  PROJECT: "Calculator"
  DOC_GEN_LANG: "中文"

mission:
  name: "{PROJECT} Document Generation"
  prompt:
    system: "You are a technical documentation engineer."

stage:
  - name: analyze_project
    desc: "Analyze project"
    task:
      - "Use ReadTextFile to read {PROJECT}/README.md and guide_doc/project_analysis_guide.md"
      - "Use EditTextFile to write the analysis in {DOC_GEN_LANG} to {OUT}/{PROJECT}_analysis.md"
      - "Use CountWords to verify the length, then record a journal with SetCurrentStageJournal and call Complete"
    reference_files:
      - "{PROJECT}/README.md"
      - "guide_doc/project_analysis_guide.md"
    output_files:
      - "{OUT}/{PROJECT}_analysis.md"
    checker:
      - name: word_count_check
        clss: "my_checkers.WordCountChecker"
        args:
          file_path: "{OUT}/{PROJECT}_analysis.md"
          word_min: 500
          word_max: 2000
```

Field descriptions:

- `applications: []` uses the framework without loading the default ToffeeUT application.
- `ex_tools` lists the full import paths of external tool classes.
- `template_overwrite` supplies custom values such as `{PROJECT}`. `output` sets the workspace-relative artifact directory represented by `{OUT}`; `--output` overrides it.
- `mission.prompt.system` provides a system prompt for the whole task.
- `stage` lists stages in execution order. A stage can contain its own nested `stage` list.
- `reference_files` and `output_files` use paths relative to the workspace. Use `ReadTextFile` to register reads of required references.
- `checker[].args` supplies arguments to the Checker constructor. The framework also passes the resolved configuration as `cfg`. `extra_args` adds new attributes after construction and cannot overwrite existing ones.

Configuration loading and list replacement rules are documented in [Workflow Configuration](03_workflow.md).

## 3. Providing Tools

The example's `my_tools.CountWords` can be imported and instantiated without arguments. To write a tool, extend `UCTool`, define arguments with a Pydantic `BaseModel`, and implement the tool's behavior in `_run`.

Use [Custom Tools](05_customize.md) to verify local calls and MCP schema conversion before registering the tool in `ex_tools`. If you only need to change tasks and document formats, reuse the existing tools.

## 4. Define Validation Rules

The example writes the analysis in Chinese, as requested by the configuration and the accompanying guide. `WordCountChecker` accepts 500–2,000 counted units, adding Chinese characters and English words. Add other Checkers for required headings or domain rules, such as Mini's `RequiredSectionsChecker`.

Custom Checkers must validate real artifacts and report where the problem is, what was expected, and how to fix it. See [Custom Checkers](07_checkers.md) for a working file existence check. A placeholder that always returns `True` cannot validate a stage.

## 5. Writing guide_doc and Skills

Document the stage's required artifact format and include a complete example. Refer to guides by their runtime-relative paths, such as `guide_doc/project_analysis_guide.md`. If you use skills:

- The first line of `SKILL.md` must be `---`, and the frontmatter must contain at least `name` and `description`;
- Scripts are placed in `scripts/` and executed via `RunSkillScript`;
- `RunSkillScript` configures Python imports to use the same UCAgent package as the running task. Scripts can read the resolved runtime configuration with `load_runtime_config(workspace)`;
- If skills are enabled and the stage has a nonempty `skill_list`, `Complete` requires Skill usage evidence by default. Set `force_use_skill: false` to make the skills optional. The stage must still be completable with ordinary tools and Checkers when skills are disabled or their directory is missing.

## 6. Run the Workflow

[Install from source](../01_start/00_installation.md#path-b-source-installation) and [configure a model](../02_usage/01_direct.md#1-configure-the-model) for LangChain. After saving `quickstart.yaml`, run this from the repository root:

```bash
cd examples/MiniWorkflow
make test
mkdir -p quickstart_workspace
cp -r Calculator quickstart_workspace/
cd quickstart_workspace
PYTHONPATH=.. python3 ../../../ucagent.py . Calculator \
  --config ../quickstart.yaml \
  --guide-doc-path ../guide_doc/ \
  --backend langchain --tui --loop
```

In the repository, `make test` assembles the bundled `mini.yaml` to check the example tools, Checkers, and Markdown format gate. The subsequent `ucagent` command loads your new `quickstart.yaml`. `PYTHONPATH=..` makes `my_tools` and `my_checkers` importable from outside the workspace, and `--guide-doc-path` brings the guide files into the workspace. The analysis is written to `quickstart_workspace/documents/Calculator_analysis.md`.

After launch, use `task_status`, `current_tips`, and `tool_list` to inspect progress and tools. Use `Check` to validate work in progress. After recording the stage journal, call `Complete` for final validation. For the two-stage configuration and external Code Agent setup, see the [Mini Example](08_mini_example.md).
