
# Workflow Configuration

Start with your inputs and final deliverables. Decide which intermediate results need separate checks and turn them into stages in the YAML `stage` list, in execution order. Each stage specifies what the agent should do, which files to read, what to produce and how to check it.

## 1. Choose a configuration approach

- **Start from scratch:** Set `applications: []` in project configuration to disable the default application. Define `stage` and the tools you need. The [developer quick start](01_quick_start.md) uses a single stage.
- **Adjust an existing workflow:** Select the application and workflow, then use `--config` to override settings. If you redefine `stage` in the file, supply the entire list. See [configuration loading](#3-configuration-loading-and-template-variables).
- **Distribute to other projects:** Package the workflow, tools, checkers and instructions as an [application](09_plugins.md).

The workflow defines its own stage names and count. For example, [documentation generation](08_mini_example.md) has two stages, while the [main ToffeeUT workflow](../04_case/toffee_ut/options.md#ut-stages) has 21 top-level stages. Substages run before a parent with its own checks. A grouping-only parent has no runtime index.

In single mode, the agent calls `Check` for feedback, fixes issues and uses `SetCurrentStageJournal` to record the work, artifacts, check results and open issues. `Complete` requires a journal, runs the final checks and waits for any required approval before advancing. For multi mode, see the [role tool matrix](../02_usage/11_multi_agent.md#role-tool-matrix).

## 2. Stage Fields

This stage fragment uses references and a checker from the [Mini example](08_mini_example.md). Here `{DUT}` names the project to analyze and `{OUT}` is the output directory. Set `PYTHONPATH` and `--guide-doc-path` as shown in that example.

```yaml
stage:
  - name: analyze_project
    desc: "Analyze project and generate report"
    task:
      - "Use ReadTextFile to read {DUT}/README.md and guide_doc/project_analysis_guide.md"
      - "Write results to {OUT}/{DUT}_analysis.md"
    reference_files:
      - "{DUT}/README.md"
      - "guide_doc/project_analysis_guide.md"
    output_files:
      - "{OUT}/{DUT}_analysis.md"
    checker:
      - name: word_count
        clss: "my_checkers.WordCountChecker"
        args:
          file_path: "{OUT}/{DUT}_analysis.md"
          word_min: 200
    skill_list: []
    force_use_skill: false
    skip: false
```

- `name`: Stable stage identifier used to filter LLM suggestions and identify stages in history and logs.
- `desc`: Stage title; may contain template variables provided by the Checker.
- `task`: Task list for the Agent. Clearly specify input, actions, output format, and completion criteria.
- `reference_files`: Workspace-relative paths or file patterns. Both `Check` and `Complete` require a recorded `ReadTextFile` call for each matching file in the current stage. Reads through backend-native tools do not count. Use a Checker for inputs that must exist, because a pattern that matches no files creates no reading obligation.
- `output_files`: Workspace-relative paths or file patterns. Both `Check` and `Complete` require at least one match for each pattern after the Checkers pass.
- `checker`: Verification gates run in order, stopping at the first Checker that does not pass. `Complete` advances after all applicable gates pass.
- `stage`: List of child stages. A parent with Checkers, reference files, or output files is validated after its children; otherwise it only groups them.
- `skip`: Defaults to `false`. Set it to `true` to skip the stage and its children while keeping their runtime entries. `ignore: true` omits the entire subtree.
- `need_human_check`: Wait for human review after passing the Checker.
- `skill_list`: Stage-specific skills. When enabled and the list is nonempty, use `ListSkill`, read `SKILL.md` with `ReadTextFile` and perform the applicable steps. Pass the current stage's `Check` before using `SetSkillUsage` to record either actual use or a reason the skill did not apply. Then call `Complete`. `force_use_skill: false` makes these skills optional.

### Files and Links in Stage History

Stage history preserves regular output files and symbolic links themselves:

- Directory symlinks are not traversed; file, dangling, absolute, and external links keep their original target strings, which are also shown in history diffs and file views.
- When a link target lies inside the output tree, the underlying file is archived normally. External targets are not copied into snapshots automatically, so a saved symlink does not guarantee the target is available or that a run succeeded.
- Sync roots and their parent directories must be real directories, and source and destination must not overlap. Avoid modifying the output tree concurrently while archiving.

## 3. Configuration Loading and Template Variables {#3-configuration-loading-and-template-variables}

Configuration is loaded in the following order, with later layers overriding earlier ones:

1. `ucagent/setting.yaml`
2. `~/.ucagent/setting.yaml`
3. `ucagent/core/locales/<lang>.yaml`
4. Task workflow baseline, selected from `applications` or supplied through `workflow_config_file`. This layer appends `mission.prompt.system`, `mission.prompt.tips.always`, and `mission.prompt.tips.random`.
5. Workspace `./.ucagent/setting.yaml`
6. File specified by `--config` (defaults to `config.yaml` if omitted)
7. CLI arguments and `--override`

When selecting an application workflow, its configuration baseline is inserted after the language default configuration and before the workspace configuration; see [Plugin Development and Release](09_plugins.md). User configuration is searched in the startup directory, `~/.ucagent/`, and the packaged `ucagent/launcher/presets/<lang>/`, in that order (relative `--config` paths resolve from the startup directory, not the workspace). When `--config` is omitted and no `config.yaml` exists, that layer is skipped; an explicitly specified file must exist. Both source checkouts and installed packages follow these same rules without searching the package's parent directory—pass an explicit path to load a configuration stored elsewhere.

Later configuration layers replace each list as a whole, including `stage`, `checker`, and `reference_files`. Use `ref` and `expand` below to build a complete list from reusable stages.

`applications` selects applications at startup; see [Application selection and composition](09_plugins.md#application-selection). The language layer defaults to `[toffee-ut]`. For framework-only execution, omit the application prefix and `--application`, then set `applications: []` in the workspace settings or `--config` file, or pass `--override 'applications=[]'`. An explicit CLI application list replaces the configured list.

`workflow_config_file` is a configuration key or API argument for selecting a file baseline. Prefer an absolute path and avoid selecting a conflicting application workflow. The task launcher and `resolve_task_configuration` search for relative paths under `ucagent/core/locales/` and then the parent of the `ucagent` package. They also support the cross-application references below. Direct calls to `get_config(workflow_config_file=...)` resolve relative paths against the current working directory.

The management root defaults to `<launch-directory>/workspace`. Explicit `--config` paths follow the search rules above. In a numbered Single or Super workflow, `{WORKSPACE}` is the task directory. Changing the management root does not rename `{OUT}`. See [Task Workspaces](../02_usage/15_workspaces.md).

Common template variables:

| Variable | Meaning |
| --- | --- |
| `{DUT}` | Launch target name, such as a project or a circuit module |
| `{OUT}` | Output directory under the workspace, e.g. `documents` for the documentation workflow |
| `{WORKSPACE}` | Absolute path of the current workspace |
| `{GUIDE_DOC}` | Runtime `guide_doc` path in the workspace |
| `{DOC_GEN_LANG}` | Document language, from template configuration |

`{OUT}` comes from `--output`, the merged configuration's `output` value (normally set by the workflow), or the fallback `output`, in that order. Use `--output` to change the output path for a run.

Environment variables are substituted during YAML loading, as in `$(PROJECT_LABEL: demo)`. Template variables such as `{DUT}` and `{OUT}` are rendered during configuration resolution. Use the resolved values at runtime.

### Compose YAML Fragments { #yaml-fragments }

Place reusable stages in `shared_stages.yaml` alongside the declaring workflow. The target file has a YAML mapping at its root. A reference can select a mapping, list, or scalar.

```yaml
stages:
  inspect:
    name: "inspect_{DUT}"
    desc: "Inspect the {DUT} interface"
    task:
      - "Read {DUT}/README.md"
  review:
    - name: "review_{DUT}"
      desc: "Review usage instructions for {DUT}"
      task:
        - "Read {DUT}/README.md and list missing steps with label {LABEL}"
    - name: "summarize_{DUT}"
      desc: "Summarize the review"
      task:
        - "Write the results to {OUT}/{DUT}_review.md"
```

Import one stage and a group of stages from the same file for two different projects. The expanded `stage` list contains `inspect_Client`, `review_Server` and `summarize_Server` in that order.

```yaml
stage:
  - '$(ref: ./shared_stages.yaml::stages.inspect, DUT=Client)'
  - '$(expand: ./shared_stages.yaml::stages.review, DUT=Server, LABEL="fast,debug")'
```

- `$(ref: file.yaml::key.path)` preserves the target's YAML type. Use it as a mapping value or a list item. A list target occupies one position as a single value.
- `$(expand: file.yaml::key.path)` splices the target list's items into the enclosing list in order, one level deep. An empty list removes the placeholder item.
- Separate mapping keys with dots and use zero-based list indexes, as in `stages.review[0].name`. Write each directive as a complete YAML scalar. Quote the scalar and use the other quote style for parameter strings inside it.
- `./` and `../` resolve from the declaring file's directory. Other relative paths try that directory first, then the startup directory, `~/.ucagent/`, and the launch presets for the current language. Absolute paths are also supported.
- `$(expand: app1:workflows/shared.yaml::stages.review)` reads from the `Plugin.root` of application `app1`. Application IDs use the selected applications and the existing discovery rules for installed entry points and `plugin.search_paths`. Files and symlinks must stay inside the application root. A reference reads configuration data. The caller selects which workflows, tools, and runtime hooks to activate. Include shared YAML files as package data when publishing an application.
- Append `NAME=value` parameters to override template values for the reference. Values use YAML types. For example, `CC=123` is an integer, `CC="123"` is a string, and `FILES=[a.md, b.md]` is a list. Each right-hand side uses the caller's context, so `SOURCE={DUT}, DUT=Server` keeps the original target name in `SOURCE`. The resulting context applies to the filename, key path, target content, and nested references. `DUT=Server` changes only that reference's rendering.
- The loader substitutes environment variables, renders templates, then selects and combines the fragments. Workspace, `--config`, and CLI overrides retain their usual precedence. An indexed override such as `stage[1]` sees the expanded list.

Supply startup settings such as the workflow selector, application search directories, and Agent role directly. A workflow template factory can supply variables for references. Its inputs must be available before it generates those variables. An `output` reference can select a path independent of `{OUT}` and factory variables. Missing files, keys or indexes, non-list `expand` targets, and cycles report the declaring file and configuration location at startup.

## 4. Skipping, Switching Stages, and Human Review

Check stage indices with `task_status` in the single-mode Console. Expanding substages can change the indices from the top-level YAML order. To skip or restore a stage at startup, append `--skip 2` or `--unskip 2` to the original command, replacing `2` with the actual index. At runtime, choose the appropriate command:

```text
skip_stage 2
unskip_stage 2
tool_invoke GoToStage '{"index":2}'
hmcheck_set 2 true
```

Replace `2` with the target index from the active run. `skip_stage` and `unskip_stage` change only future stages. `GoToStage` can switch to an already reached, unskipped stage; it does not roll back artifacts or revalidate them. `hmcheck_set` sets the review requirement; use `hmcheck_pass` or `hmcheck_fail` to record a decision on the current stage. Skip only stages that do not apply, because later Checkers may need their outputs.

## 5. Checker Configuration

Checker classes are specified via `clss`. Short names first resolve through the loaded plugins' Checker registry, then fall back to `ucagent.core.checkers`; full paths can point to custom modules. Load the providing plugin before using its short names.

This example uses `my_checkers` from MiniWorkflow. Nest `checker` inside the stage alongside `task`. To try this configuration on its own, use a fresh workspace and the import path from section 2.

```yaml
applications: []
stage:
  - name: document_project
    desc: "Document the project"
    task:
      - "Read {DUT}/README.md. Write {OUT}/{DUT}_documentation.md with level-two headings Project Overview and Function Description in order, each with body text."
    reference_files: ["{DUT}/README.md"]
    output_files: ["{OUT}/{DUT}_documentation.md"]
    checker:
      - name: required_sections
        clss: "my_checkers.RequiredSectionsChecker"
        args:
          file_path: "{OUT}/{DUT}_documentation.md"
          required_sections: ["Project Overview", "Function Description"]
          need_human_check: false
```

The framework passes `args` and the current `cfg` to the constructor. Accept `cfg` explicitly or through `**kwargs`. After instantiation, `set_extra` sets new attributes from `extra_args`; it cannot override existing attributes or replace constructor arguments or dedicated setters. The example's `RequiredSectionsChecker` handles `args.need_human_check`. You can also set `need_human_check: true` directly on the stage.

See [Custom Checker](07_checkers.md) for full implementation, lifecycle, and structured diagnosis of custom Checkers.

## 6. Batch Stages

Use `BatchTask` to track progress when a stage processes a collection of files or items in batches. When configuring batch tasks:

- Set `batch_size` before constructing `BatchTask`;
- Use the current inputs and actual outputs as the source of truth; checkpoints are only for recovery;
- Resynchronize source/generated tasks after source file changes, delete or mark expired tasks;
- Use `Check` to finish the current batch and expose the next one; in single the Agent calls `Complete`, while multi completes authorized substages and submits for framework finalization, without creating a new Sub for each batch;
- Failure diagnosis returns only a bounded missing range and the next step; do not dump the entire source or logs into the prompt.

## 7. Override parameters and add stages

For a temporary change, pass a configuration path to `--override`. This example requires approval of the first stage in the [two-stage example](08_mini_example.md). Prepare `output/Calculator/README.md` and run this in `examples/MiniWorkflow/`:

```bash
PYTHONPATH=. python3 ../../ucagent.py ./output Calculator \
  --config ./mini.yaml --guide-doc-path ./guide_doc \
  --override 'stage[0].need_human_check=True' --tui --loop
```

`stage[0]` selects the first item in the configuration list after reference expansion. Once checks pass, [review the analysis](../02_usage/02_assit.md#4-forced-human-review) in Console to advance. For a permanent new stage, such as a final summary, follow the [example of adding a stage](08_mini_example.md#adding-a-stage). Use the previous output as input and define your checks in YAML.

## 8. Runtime Snapshot

After configuration resolution, UCAgent writes `.ucagent/runtime_config.json` to the workspace with resolved, non-sensitive fields such as `DUT`, `OUT`, `runtime_options`, and `ucagent_python_path`. Skill scripts read the snapshot through `load_runtime_config(workspace)`. `ucagent_python_path` is the absolute import root containing the running package's `ucagent/__init__.py`. The snapshot can also include `plugin_python_paths` for plugins loaded from local source.

UCAgent and workflow tools maintain `.ucagent/`. Treat it as read-only for the model. The default system prompt includes this boundary. If you replace the prompt with `--sys-tips` or role settings, include it explicitly. Built-in file tools reject direct writes and the generated OpenCode configuration denies native edits to this directory.

For an environment blocker, have the model report the diagnostic and required action. The operator fixes the configuration or environment and restarts UCAgent. Running processes do not automatically reload configuration, system prompts or backend permissions.

## 9. Loop Stall Protection {#9-loop-stall-protection}

`single.direct.max_stalled_rounds` accepts a non-negative integer and defaults to `0`, disabling the Checker-based pause threshold. In a single-mode `--loop`, the runtime inspects the latest validation after each completed model round and increments the counter when the same explicit failure diagnostic repeats within the same stage. Rounds without a new validation do not count, and file changes alone do not reset the counter.

In rounds with new validation, a stage transition, a passing check, batch progress, or the absence of an explicit diagnostic resets the counter. Failure identity is based on the stage, gate index, `error_code`, and `error`. When present, `failure_key` replaces `error` in that comparison. A changed identity starts the count at `1`.

The ordinary loop pauses at the threshold and preserves the task and artifacts. Address the failure, then enter `loop` in the console to continue. With `single.direct.autonomous_stage_work` enabled, the work list can first direct the agent to other independent work or schedule one recovery attempt. A blocked backend call remains subject to backend timeout and interruption controls.

## 10. Turn Tool Ledger

`tool_ledger` configures observation-only per-turn tool telemetry (both options default to `true`):

```yaml
tool_ledger:
  enable: true
  record_args_sha: true
```

- Each `AgentSession.run_turn()` and its top-level tool invocations are appended to `.ucagent/telemetry/tool_ledger/<session_id>.jsonl` (read-only to the LLM, created lazily on first write). Nested tool calls are deduplicated, and raw arguments and results are never stored. For managed CLI backends (such as Codex or OpenCode), one `run_turn()` wraps a full subprocess invocation and may include multiple internal LLM requests and tool calls, all grouped under that turn record.
- When `record_args_sha` is `true`, only a truncated SHA-256 of canonicalized arguments is recorded to detect duplicate calls within a turn.
- When enabled, `status` includes a `Tool Ledger` summary line (turn count, last/max calls per turn, and errors). Setting `tool_ledger.enable: false` creates no files and leaves runtime behavior unchanged.

## 11. Categorized Tool Soft Budgets

`tool_budget` configures optional, opt-in per-turn and per-stage categorized tool budgets (disabled by default):

```yaml
tool_budget:
  enable: false
  default_hard_overrun: 3
  tool_categories: {}
  turn: {}
  stage: {}
```

- Each tool declares its own `budget_category` (core defaults cover only generic built-in tools and never hardcode application-specific tool names), overridable per tool via `tool_categories`. The `control` category is always exempt and cannot be constrained.
- `turn` budgets are scoped to one `AgentSession.run_turn()`. For managed CLI backends (such as Codex or OpenCode), a single `run_turn()` may include multiple internal LLM requests and tool calls; turn-scoped budgets accumulate across all calls inside that `run_turn()` and reset on the next `run_turn()` or forward stage/batch progress.
- Rules under `turn` and `stage` accept `max_effective` (effective calls), `max_trial_error` (trial-and-error/failure calls), and `hard_overrun` (soft blocks tolerated before aborting; `0` stays soft indefinitely). Individual stages may override global `stage` rules via `stage[].tool_budget`. Forward stage transitions or batch advancement reset the active budget window (including `complete(stage_args={"full_output": true})` batch advancement; backtracking to an earlier stage does not reset turn counts, and each stage retains its own usage bucket).
- Reading an unread active-stage file from `reference_files` via `ReadTextFile` receives one serialized exempt slot keyed by `(stage_index, canonical_path)` so budgets do not deadlock stage completion gates; failed reads release the slot and count as `trial_error`, and re-reads after marking the file read obey normal budgets.
- When a rule is reached, calls receive a `TOOL_BUDGET_CONVERGE_REQUIRED` soft convergence diagnostic without executing the tool or incrementing `call_count`. Exceeding `hard_overrun` raises `ToolBudgetExceeded` (surfaced over MCP as a `ToolError` containing the structured diagnostic JSON instead of an opaque unexpected error). When `tool_ledger` is enabled, these events are recorded as `budget_soft_blocked` and `budget_hard_blocked`.
- When enabled, `status` includes a `Tool Budget` summary line and `get_statistics()` includes a non-mutating `tool_budget` snapshot. With `tool_budget.enable: false`, runtime behavior is unchanged.

Next: Run the [Mini Example](08_mini_example.md) first, then learn [Custom Tools](05_customize.md), [Template Files](04_template.md), and [Plugins](09_plugins.md) as needed.
