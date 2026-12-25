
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
      - "Use CountWords, call Check and resolve any errors. Once it passes, record a journal with SetCurrentStageJournal and call Complete"
    reference_files: &analysis_inputs
      - "{PROJECT}/README.md"
      - "guide_doc/project_analysis_guide.md"
    output_files:
      - "{OUT}/{PROJECT}_analysis.md"
    checker:
      - name: analysis_inputs_check
        clss: "my_checkers.RequiredInputsChecker"
        args:
          files: *analysis_inputs
      - name: word_count_check
        clss: "my_checkers.WordCountChecker"
        args:
          file_path: "{OUT}/{PROJECT}_analysis.md"
          word_min: 500
          word_max: 2000
      - name: required_sections_check
        clss: "my_checkers.RequiredSectionsChecker"
        args:
          file_path: "{OUT}/{PROJECT}_analysis.md"
          required_sections: [项目基本信息, 功能概述, 技术特性, 使用场景, 分析总结]
      - name: markdown_format_check
        clss: "my_checkers.MarkdownFormatChecker"
        args:
          file_path: "{OUT}/{PROJECT}_analysis.md"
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

The example writes in Chinese to match `guide_doc/project_analysis_guide.md`. The guide tells the model what to write. Four Checkers enforce these rules:

| Checker | Acceptance condition |
| --- | --- |
| `RequiredInputsChecker` | Both required files exist, are readable, and are non-empty. `*analysis_inputs` reuses the `reference_files` list. |
| `WordCountChecker` | Chinese characters and English words total 500–2,000 units. |
| `RequiredSectionsChecker` | Each of the five specified level-two headings appears once, in order. Omitting `技术特性` (technical features) gives `REQUIRED_SECTIONS_INVALID` even at the correct length. |
| `MarkdownFormatChecker` | Rejects literal `\n` sequences on any line, including examples in code blocks. |

These checks do not verify the main title or factual accuracy. Compare the technical descriptions with the original README.

Custom Checkers must validate real artifacts and report where the problem is, what was expected, and how to fix it. See [Custom Checkers](07_checkers.md) for a working file existence check. A placeholder that always returns `True` cannot validate a stage.

## 5. Writing guide_doc and Skills

Document the stage's required artifact format and include a complete example. Refer to guides by their runtime-relative paths, such as `guide_doc/project_analysis_guide.md`. If you use skills:

- The first line of `SKILL.md` must be `---`, and the frontmatter must contain at least `name` and `description`;
- Scripts are placed in `scripts/` and executed via `RunSkillScript`;
- `RunSkillScript` configures Python imports to use the same UCAgent package as the running task. Scripts can read the resolved runtime configuration with `load_runtime_config(workspace)`;
- With skills enabled, the stage checks for each directory and `SKILL.md` in `skill_list` at startup. By default, any missing skill blocks startup, and `Complete` checks for skill usage evidence;
- For optional guidance, set `force_use_skill: false` so missing skills are skipped. When skills are disabled, the stage falls back to standard tools and Checkers. See [Skill configuration and validation](../02_usage/08_skill.md).

## 6. Run the Workflow

[Install from source](../01_start/00_installation.md#path-b-source-installation) and [connect a model](../01_start/00_installation.md#3-configure-the-model-backend). After saving `quickstart.yaml`, run these commands from the repository root. Start with an empty workspace; choose a new name if the directory already exists.

```bash
cd examples/MiniWorkflow
mkdir quickstart_workspace
cp -r Calculator quickstart_workspace/
cd quickstart_workspace
PYTHONPATH=.. python3 ../../../ucagent.py run --standalone . --dut Calculator \
  --config ../quickstart.yaml \
  --guide-doc-path ../guide_doc/ \
  --backend opencode --ui tui
```

`PYTHONPATH=..` lets Python import `my_tools` and `my_checkers` from the parent directory. `--guide-doc-path` brings the guides into the workspace. The command omits `--loop` so you can check the new configuration first. Enter these commands at the bottom of the TUI:

1. `task_status`: check for one stage, `analyze_project`. If there are two stages, check `--config`. The repository's `make test` checks the bundled `mini.yaml`.
2. `list_checkers`: verify that the four Checkers from section 4 belong to this stage. Use `tool_list CountWords` to check the custom tool.
3. `loop`: let the model read the inputs, write the analysis and call `Check`. After it passes, the agent records the stage journal and calls `Complete`.

When `task_status` shows the stage is complete, open `documents/Calculator_analysis.md` relative to your current directory. Compare the five sections with the README. To reuse the analysis in a second stage, see the [Mini Example](08_mini_example.md).
