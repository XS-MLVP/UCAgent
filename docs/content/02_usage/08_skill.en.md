
# Skill SKILL

Skills bundle reusable task methods, scripts, and reference materials into a single directory. The Agent first lists available skills and then reads `SKILL.md` on demand, avoiding loading all instructions into the context at once. Skills are used to accelerate and guide tasks; when skills are disabled, the workflow must still provide complete task instructions, tool paths, and the same Checker acceptance criteria.

## Enabling and Configuration

Built-in configuration enables skills by default; if no CLI switch is passed, the `skill.use_skill` value in the hierarchical configuration takes precedence. You can explicitly override this:

```bash
ucagent <workspace> <DUT> --use-skill
ucagent <workspace> <DUT> --no-use-skill
```

You can disable it in the configuration file:

```yaml
skill:
  use_skill: false
```

`--extra-skill-path <path>` adds a custom skill collection and enables skill support. It cannot be combined with `--no-use-skill`. At initialization, workflow skills are copied to `.ucagent/skills/ext/<application-id>/` and the contents of the extra collection to `.ucagent/skills/ext/`. Tools use these workspace copies; restart UCAgent after editing the source so it recopies the files.

## Stage Skills and General Skills

For example, a custom stage can use the requirements skill provided by `toffee-ut:ut`:

```yaml
stage:
  - name: extract_requirements
    desc: "Extract verifiable requirements"
    task:
      - "Read the input specification and register independent requirements using guide_doc/ut_contracts.md"
    reference_files:
      - guide_doc/ut_contracts.md
    skill_list:
      - ext/toffee-ut/requirements-boundary
    force_use_skill: true
```

This example shows one stage definition. Replacing a workflow's `stage` list with a partial list does not patch individual stages; see [Workflow Configuration](../03_develop/03_workflow.md) to adjust an existing stage. The stages built into `toffee-ut:ut` use optional skills and validate requirements against the same `guide_doc/ut_contracts.md`.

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

`ListSkill` and `ReadTextFile` generate real list/read records respectively; `RunSkillScript` registers script usage only after the entire call succeeds. `SetSkillUsage` cannot fabricate these records via model declaration. It can confirm executed text methods only after both list/read records and a currently passing `Check` are present.

When a method has been applied, the tool parameters for `SetSkillUsage` are as follows:

```json
{
  "skill_usage": {
    "ext/toffee-ut/requirements-boundary": {
      "list": true,
      "read": true,
      "use": true
    }
  }
}
```

If the current stage has no objects for skills to process, after executing its no-applicable-objects branch and passing `Check`, submit `use: false` and a non-empty `reason` explaining the specific cause. This reason cannot replace list/read, skip the current check, or override an observed `use: true`; nor can it be used to fabricate bugs or artifacts to satisfy the skill gate. Do not fill in `reason` when `use: true`.

## Related Tools

| Tool | Purpose |
| --- | --- |
| `ListSkill` | Returns names, descriptions, `SKILL.md` paths, and script paths for current stage-specific skills and available general skills |
| `ReadTextFile` | Reads skill content and registers reading evidence |
| `RunSkillScript` | Executes listed skill scripts sequentially; registers usage only if all succeed |
| `SetSkillUsage` | Validates and saves evidence for current stage-specific skills |

`ListSkill` lists available stage skills first, then adds available skills from `skill.general_skill_list`. The total limit `skill.max_skill_list_count` (default: `15`; `0` means unlimited) only limits the general skills added. Identifiers are relative to `.ucagent/skills/`, for example `ext/toffee-ut/requirements-boundary`. If you load `<path>/analysis/SKILL.md` with `--extra-skill-path <path>`, add `ext/analysis` to the appropriate `skill_list` or `skill.general_skill_list` to include it in `ListSkill`.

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
description: Analyze input materials, generate and check results according to project conventions
metadata:
  category: analysis
---

# Analyze Input Materials

## Objectives and Inputs

List applicable tasks, input files, and prerequisites.

## Execution Steps

Describe which materials to read, how to analyze, when to call scripts, and how to verify.

## Output and Acceptance

Describe allowed write paths, complete artifact formats, and remediation steps after failure.
```

- `name`: Match the skill's directory name, up to 64 characters. Use lowercase letters and digits, with single hyphens between segments.
- `description`: Describes applicable tasks in up to 1024 characters. Plugin validation rejects longer descriptions; direct runtime directory scans truncate them. The description helps the Agent select skills but does not automatically trigger scripts.
- `metadata`: Optional string key-value mapping; keys and values are converted to strings at runtime.

The body must provide executable steps and real script parameters. Mandatory format and evidence rules must also be available in stage tasks, guide_doc, and templates to avoid losing acceptance criteria when skills are disabled.

## Script Execution Environment

Script processes use the DUT workspace as the current directory. `RunSkillScript` uses `shlex` to split arguments, then launches the process with the runner and argv, with `shell=False`; do not rely on pipes, redirection, or shell variable expansion.

- `.py` files use the Python interpreter running UCAgent; `.sh` and `.bash` files use Bash.
- Other scripts specify a single executable program in `scripts/script_runner.json` as `{"filename": "executable"}`; runner arguments are not allowed.
- Environment variables `DUT` and `OUT` come from the resolved configuration in `.ucagent/runtime_config.json`.
- `RunSkillScript` starts the subprocess `PYTHONPATH` with the snapshot's `ucagent_python_path`, followed by `plugin_python_paths` when present and the remaining nonduplicate import paths.

Python skill scripts that need to import `ucagent` must be executed via `RunSkillScript`. Scripts should use `load_runtime_config(workspace)` to read runtime configuration; do not re-interpret original functional environment variables or guess the UCAgent source directory from the copied script location. If import paths in the snapshot are missing, non-absolute, or invalid, restart UCAgent to regenerate the snapshot.

When bound to an Agent, `RunSkillScript` also sets `UCAGENT_SKILL_CONTEXT` to JSON containing the caller’s `write_dirs`, `un_write_dirs`, and available `tools`. Batch-writing scripts should enforce this caller-specific authority instead of inferring broader permissions from the shared snapshot. Without a bound Agent, the variable is not inherited from the host environment. This context supports explicit script checks; it is not a process-level filesystem sandbox.

## Stage Hook (Advanced)

Skills can provide `setup_vstage(stage)` in a non-empty `scripts/__init__.py`, wrapping existing methods of the current stage via `stage.add_hook(method_name, hook_func)`. Skills in both stage-specific `skill_list` and `skill.general_skill_list` participate in hook loading and are deduplicated.

Hooks only affect the current stage instance. Registration must remain idempotent to avoid hidden operations during import; also, do not place mandatory behavior only in hooks, which would prevent task completion if skills are disabled.

When developing and testing skills, verify at least three scenarios: enabled, disabled, and missing skill directory. See [Workflow Configuration](../03_develop/03_workflow.md) for configuration methods in workflows, and [Custom Tools](../03_develop/05_customize.md) for tool and path policies.
