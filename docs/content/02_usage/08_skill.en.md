
# Write a skill for a workflow

Skills bundle reusable task methods, scripts, and reference materials into a single directory. The Agent first lists available skills and then reads `SKILL.md` on demand, avoiding loading all instructions into the context at once. Skills are used to accelerate and guide tasks; when skills are disabled, the workflow must still provide complete task instructions, tool paths, and the same Checker acceptance criteria.

## Enabling and Configuration

Workflow tasks enable Skills by default. Global itself has no Skills. With `global --start SOURCE`, the Skill flags apply only to the initial task. Append `--skills` or `--no-skills` to the launch command to override `skill.enabled`. To disable skills in YAML:

```yaml
skill:
  enabled: false
```

`--skill-path <path>` adds an existing directory. If the configuration disables Skills, also supply `--skills`. It cannot be combined with `--no-skills`. At initialization, workflow skills are copied to `.ucagent/skills/ext/<application-id>/` and the contents of the extra collection to `.ucagent/skills/ext/`. Tools use these workspace copies; restart UCAgent after editing the source so it recopies the files.

## Stage Skills and General Skills

This example adds a skill for organizing project information. Save the [sample skill](#skill-directory-and-metadata) as `skills/analysis/SKILL.md`, place a project description in `workspace/Calculator/README.md`, and save the workflow below as `analysis.yaml`:

```yaml
applications: []
stage:
  - name: analyze_project
    desc: "Summarize project instructions"
    task:
      - "Read {DUT}/README.md with ReadTextFile, extract the purpose and usage steps and flag missing information for confirmation"
      - "Use EditTextFile to write findings and supporting excerpts to {OUT}/notes.md"
      - "Run Check, record skill usage when required, write the stage journal and call Complete"
    reference_files:
      - "{DUT}/README.md"
    output_files:
      - "{OUT}/notes.md"
    skill_list:
      - ext/analysis
    force_use_skill: true
```

Connect a model and start in the directory containing `skills/` and `workspace/`:

```bash
ucagent run ./workspace/Calculator --root ./workspace --config ./analysis.yaml --skills --skill-path ./skills --ui tui --loop
```

The first `ListSkill` call should show `ext/analysis`. After completion, open `output/notes.md` in the numbered task directory printed at launch. Add the skill to `skill.general_skill_list` to make it available on demand to other stages. When editing an existing workflow, add the skill fields to the original stage instead of [replacing the entire list](../03_develop/03_workflow.md#3-configuration-loading-and-template-variables) with a single stage.

| Configuration | Usage Requirement |
| --- | --- |
| Skills enabled and stage `skill_list` is non-empty | Forced by default; usage evidence must be satisfied before `Complete` |
| Stage sets `force_use_skill: false` | Stage-specific skills are optional |
| `skill_list` is unconfigured or empty | `SetSkillUsage` is not required; stage skill gate is not enforced |
| `skill.general_skill_list` | General skills are always optional |
| Skills globally disabled | All stage skill gates are disabled; other acceptance requirements are executed as usual |

The skill gate applies to `Complete` and does not block intermediate `Check` calls. Disabling skills should not block tasks due to the absence of `.ucagent/skills/`.

## Usage Flow and Evidence

Mandatory stage skills are used in the following order:

1. Call `ListSkill` to list currently available skills.
2. Use UCAgent's `ReadTextFile` to read the returned workspace `SKILL.md` path.
3. Execute the task according to the skill method; if scripts are needed, execute them via `RunSkillScript`.
4. Call `Check` to verify the current artifact.
5. After the current `Check` passes, submit evidence for all mandatory skills in that stage in one `SetSkillUsage` call.
6. Use `SetCurrentStageJournal` to record the stage work, then call `Complete`.

`ListSkill` and `ReadTextFile` record real list and read events automatically, while `RunSkillScript` records script usage only when every script in the call succeeds. `SetSkillUsage` does not fabricate those events on the model's behalf—it confirms and records text-based skill usage once both real list/read events and a passing `Check` exist.

When a method has been applied, the tool parameters for `SetSkillUsage` are as follows:

```json
{
  "skill_usage": {
    "ext/analysis": {
      "list": true,
      "read": true,
      "use": true
    }
  }
}
```

If the current stage has nothing for a skill to process, still call `ListSkill`, read `SKILL.md`, run the skill's no-applicable-target branch, and pass `Check` first; then submit `use: false` with a non-empty `reason` explaining why. Do not invent artificial bugs or artifacts to satisfy the skill gate, and do not overwrite an already recorded `use: true` with `false`. Leave `reason` unset when `use: true`.

## Related Tools

| Tool | Purpose |
| --- | --- |
| `ListSkill` | Returns names, descriptions, `SKILL.md` paths, and script paths for current stage-specific skills and available general skills |
| `ReadTextFile` | Reads skill content and registers reading evidence |
| `RunSkillScript` | Finds scripts in skills discoverable in the workspace, runs them in order and records usage only if all succeed |
| `SetSkillUsage` | Validates and saves evidence for current stage-specific skills |

`ListSkill` lists available stage skills first, then adds available skills from `skill.general_skill_list`. The total limit `skill.max_skill_list_count` (default: `15`; `0` means unlimited) only limits the general skills added. Identifiers are relative to `.ucagent/skills/`, for example `ext/toffee-ut/requirements-boundary`. If you load `<path>/analysis/SKILL.md` with `--skill-path <path>`, add `ext/analysis` to the appropriate `skill_list` or `skill.general_skill_list` to include it in `ListSkill`.

The stage's `skill_list` identifies skills whose usage is checked. It does not limit which skills the script tool can discover. When reusing a workspace, use `ListSkill` to check the scripts present and verify their versions and paths. Scripts must also enforce their own input and output boundaries.

`RunSkillScript.commands` is a nonempty array of three-string arrays: `[skill_name, script_filename, args]`. Use a filename without a directory or runner, and an empty string for `args` if there are no arguments. If `ext/analysis` above lists `analyze.py`, use:

```json
{
  "commands": [
    ["ext/analysis", "analyze.py", "--input 'input.md'"]
  ]
}
```

Prefer passing nested JSON arrays. Scripts are executed in order; if any fails, execution stops. File modifications already executed are not automatically rolled back, and a failed entire call does not register script usage for that attempt.

## Skill Directory and Metadata

```text
analysis/
├── SKILL.md
├── scripts/                  # Optional
│   ├── analyze.py
│   ├── __init__.py           # Optional stage hook
│   └── script_runner.json    # Optional runner mapping
└── references/               # Optional auxiliary materials
```

The first line of `SKILL.md` must be `---` directly, and the frontmatter must include at least `name` and `description`:

```markdown
---
name: analysis
description: Extract purpose and usage steps from a project README and verify them against the source
metadata:
  category: analysis
---

# Analyze Input Materials

## Objectives and Inputs

When summarizing project instructions, use ReadTextFile to read the README named by the stage.

## Execution Steps

Identify the project purpose, then extract installation and usage steps in order. Quote a supporting passage next to each finding. Mark missing steps as needing confirmation.

## Output and Acceptance

Write to the file specified by the stage. Check each finding against its quotation, remove unsupported inferences, then call Check.
```

- `name`: Match the skill's directory name, up to 64 characters. Use lowercase letters and digits, with single hyphens between segments.
- `description`: Describes applicable tasks in up to 1024 characters. Plugin validation rejects longer descriptions; direct runtime directory scans truncate them. The description helps the Agent select skills but does not automatically trigger scripts.
- `metadata`: Optional string key-value mapping; keys and values are converted to strings at runtime.

The body must provide executable steps and real script parameters. Mandatory format and evidence rules must also be available in stage tasks, guide_doc, and templates to avoid losing acceptance criteria when skills are disabled.

## Script Execution Environment

Script processes use the task workspace as the current directory. `RunSkillScript` uses `shlex` to split arguments, then launches the process with the runner and argv, with `shell=False`; do not rely on pipes, redirection, or shell variable expansion.

- `.py` files use the Python interpreter running UCAgent; `.sh` and `.bash` files use Bash.
- Other scripts specify a single executable program in `scripts/script_runner.json` as `{"filename": "executable"}`; runner arguments are not allowed.
- Environment variables `DUT` and `OUT` come from the resolved configuration in `.ucagent/runtime_config.json`.
- `RunSkillScript` starts the subprocess `PYTHONPATH` with the snapshot's `ucagent_python_path`, followed by `plugin_python_paths` when present and the remaining nonduplicate import paths.

Python skill scripts that import `ucagent` must run via `RunSkillScript` and read configuration through `load_runtime_config(workspace)` rather than re-parsing raw environment variables or guessing the UCAgent source path from the copied script location. If import paths in the snapshot are missing, relative, or stale, restart UCAgent to regenerate it.

When called from a bound Agent, `RunSkillScript` also sets `UCAGENT_SKILL_CONTEXT` to a JSON payload containing the caller's `write_dirs`, `un_write_dirs`, and available `tools`. Batch-writing scripts should enforce that caller-specific permission set rather than assuming broader access from the shared snapshot; unbound calls do not inherit this variable from the host environment. Keep in mind that this variable enables explicit checks inside your scripts—it is not a process-level filesystem sandbox.

## Stage Hook (Advanced)

Skills can provide `setup_vstage(stage)` in a non-empty `scripts/__init__.py`, wrapping existing methods of the current stage via `stage.add_hook(method_name, hook_func)`. Skills in both stage-specific `skill_list` and `skill.general_skill_list` participate in hook loading and are deduplicated.

Hooks affect only the current stage instance. Keep hook registration idempotent with no side effects on import, and ensure tasks can still finish when skills are disabled rather than placing required behavior solely inside hooks.

When developing and testing skills, verify at least three scenarios: enabled, disabled, and missing skill directory. See [Workflow Configuration](../03_develop/03_workflow.md) for configuration methods in workflows, and [Custom Tools](../03_develop/05_customize.md) for tool and path policies.
