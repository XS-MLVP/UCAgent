
# Workflow Configuration

Stage configuration on this page applies to the shared acceptance engine; examples where the model directly calls `Check` / `Complete` assume single mode. For multi callers and submission boundaries, see the [role tool matrix](../02_usage/11_multi_agent.md#role-tool-matrix).

A workflow consists of a set of stages executed in sequence. Each stage describes tasks, reference files, expected outputs, and a Checker; the Agent can call `Check` to view feedback, then use `Complete` to perform final acceptance and proceed. If a stage fails, it should first be fixed according to the Checker's diagnosis before retrying.

Before completing a stage, use `SetCurrentStageJournal` to record the work summary, artifacts, check results, and unresolved issues. A successful `Check` prompts for a missing journal; `Complete` returns immediately without running Checkers when the journal is missing. Record it and call `Complete` again to run final validation and applicable gates.

## 1. Unit Testing Workflow Example

For example, start a unit testing task in a prepared workspace with `ucagent toffee-ut ./workspace Adder`, which selects the default workflow `toffee-ut:ut`. The table lists its 21 top-level stages in YAML order. At runtime, child stages come before any parent that has its own gates. A parent used only for grouping has no runtime index. Use the indices from the active run's `task_status` command or `Status` tool with `--skip`, `hmcheck_set`, and `GoToStage`.

| Top Index | Stage | Default Status |
| ---: | --- | --- |
| 0 | `requirement_analysis_and_planning` | Executing |
| 1 | `dut_function_understanding` | Executing |
| 2 | `functional_specification_analysis`: behavior groups, requirements, checkpoints, line mapping | Line mapping skipped when no input documents exist |
| 3 | `functional_specification_refine` | Executing |
| 4 | `static_bug_analysis` | Executing |
| 5 | `dut_wrapper_implementation`: DUT creation, pytest fixture | Executing |
| 6 | `coverage_model_implementation`: coverage groups, coverage points, batch implementation | Executing |
| 7 | `test_environment_implementation`: env, Bundle, Mock, and fixture | Human review and Mock substages are skipped by default |
| 8 | `basic_api_implementation` | Executing |
| 9 | `reference_model_implementation` | Enabled by `runtime_options.ut_reference_model=true` |
| 10 | `reference_model_fixture_imp` | Enabled by `runtime_options.ut_reference_model=true` |
| 11 | `basic_api_functional_test` | Executing |
| 12 | `create_test_case_templates` | Executing |
| 13 | `comprehensive_verification_and_bug_analysis`: batch implementation of test cases | Executing |
| 14 | `refine_test_cases_based_on_functional_points` | Executing |
| 15 | `static_bug_validation` | Executing |
| 16 | `generate_random_test_cases` | Executing |
| 17 | `line_coverage_analysis_and_improvement` | `runtime_options.ut_line_coverage` defaults to `null`, which enables this stage only for Verilator and VCS |
| 18 | `verification_review_and_summary` | Executing |
| 19 | `record_and_report_bugs` | Executing |
| 20 | `follow_up_failed_cases` | Runs when `runtime_options.ut_case_followup` is `reproduce` or `fix` |

Human environment-spec review, human environment-implementation review, and Mock stages are controlled by `runtime_options.ut_human_env_spec_review`, `runtime_options.ut_human_env_review`, and `runtime_options.ut_mock_components`; all default to false. Without documents, derived requirements remain inferred/open; a stage's presence or skipped status is not proof of verification. Independent applications such as Formal use their own stage acceptance rules.

## 2. Stage Fields

This example uses the references and Checker from the [Mini Example](08_mini_example.md). Set `PYTHONPATH` and `--guide-doc-path` as shown there.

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
- `skip`: Skips the stage and its children by default, keeping their runtime entries. `ignore: true` omits the entire subtree.
- `need_human_check`: Wait for human review after passing the Checker.
- `skill_list`: Specialized skills for the current stage. When skill support is enabled and the list is nonempty, `Complete` requires validated usage evidence by default. List and read each skill, then record its use or give a reason why it did not apply after a passing `Check` in the current stage. `force_use_skill: false` makes these skills optional.

### Files and Links in Stage History

Stage history stores regular output files and symbolic links themselves. Directory links are not traversed; file, dangling, absolute, and external links retain their original target strings, which are also used for history comparisons and content views. Targets inside the output tree are archived at their real paths. External targets are not included automatically, so storing a link does not establish target availability or successful execution. Sync roots and their ancestors must be real directories, and source and destination must not overlap. Avoid concurrent modifications to the output tree during archiving.

## 3. Configuration Loading and Template Variables {#3-configuration-loading-and-template-variables}

Configuration is loaded in the following order, with later layers overriding earlier ones:

1. `ucagent/setting.yaml`
2. `~/.ucagent/setting.yaml`
3. `ucagent/core/locales/<lang>.yaml`
4. Task workflow baseline, selected from `applications` or supplied through `workflow_config_file`. This layer appends `mission.prompt.system`, `mission.prompt.tips.always`, and `mission.prompt.tips.random`.
5. Workspace `./.ucagent/setting.yaml`
6. File specified by `--config` (defaults to `config.yaml` if omitted)
7. CLI arguments and `--override`

When selecting an application workflow, its configuration baseline is inserted after the language default configuration and before the workspace configuration; see [Plugin Development and Release](09_plugins.md). User configuration is searched in the startup directory, `~/.ucagent/`, and the packaged `ucagent/launcher/presets/<lang>/`, in that order. Relative `--config` paths are not workspace-relative. When `--config` is omitted and no `config.yaml` exists, the other configuration layers are sufficient. An explicitly requested file must exist. Source and installed runtimes use these same rules without searching the package parent; pass an explicit path to configuration stored elsewhere.

Later configuration layers replace each list as a whole, including `stage`, `checker`, and `reference_files`. Use `ref` and `expand` below to build a complete list from reusable stages.

`applications` selects applications at startup; see [Application selection and composition](09_plugins.md#application-selection). The language layer defaults to `[toffee-ut]`. For framework-only execution, omit the application prefix and `--application`, then set `applications: []` in the workspace settings or `--config` file, or pass `--override 'applications=[]'`. An explicit CLI application list replaces the configured list.

`workflow_config_file` is a configuration key or API argument for selecting a file baseline. Prefer an absolute path and avoid selecting a conflicting application workflow. The task launcher and `resolve_task_configuration` search for relative paths under `ucagent/core/locales/` and then the parent of the `ucagent` package. They also support the cross-application references below. Direct calls to `get_config(workflow_config_file=...)` resolve relative paths against the current working directory.

The project root is resolved before workspace configuration discovery; its default is `<launch cwd>/workspace`. Explicit `--config` paths retain the search rules above. `{WORKSPACE}` in an executing workflow remains its actual execution directory: the project root for single and the Super workspace for multi. Changing the project root does not rename `{OUT}`. See [Project Workspaces](../02_usage/15_workspaces.md).

Common template variables:

| Variable | Meaning |
| --- | --- |
| `{DUT}` | DUT subdirectory name |
| `{OUT}` | Output directory under the workspace; ToffeeUT defaults to `ut_project` |
| `{WORKSPACE}` | Absolute path of the current workspace |
| `{GUIDE_DOC}` | Runtime `guide_doc` path in the workspace |
| `{DOC_GEN_LANG}` | Document language, from template configuration |

`{OUT}` comes from `--output`, the merged configuration's `output` value (normally set by the workflow), or the fallback `output`, in that order. Use `--output` to change the output path for a run.

Environment variables are substituted during YAML loading, as in `$(PROJECT_LABEL: demo)`. Template variables such as `{DUT}` and `{OUT}` are rendered during configuration resolution. Use the resolved values at runtime.

### Docker Sandbox for UCAgent Verification Processes

Verification commands run locally by default. With `sandbox.enabled: true`, `RunBashCommand`, Skill scripts and Bash checkers run through `SandboxExecutor`. Verification processes launched directly by applications still run locally.

Configure the sandbox in `~/.ucagent/setting.yaml`, a trusted startup configuration file outside the task workspace, or startup overrides. The Agent holds the policy in its host process. The workspace runtime snapshot cannot change it.

```yaml
sandbox:
  enabled: true
  backend: docker
  image: "ghcr.nju.edu.cn/xs-mlvp/ucagent:latest"
  network_mode: bridge
```

Each top-level command runs in a disposable container; child processes it starts reuse that container instead of nesting Docker. The task workspace is mounted read/write; UCAgent and selected plugin Python source roots outside that workspace are mounted read-only. The container root filesystem is read-only, `/tmp` uses tmpfs, and Linux capabilities are dropped. `bridge` allows outbound network access; set `network_mode` to `none` to disable networking or `host` to share the host network. `extra_mounts` explicitly adds host paths and defaults to read-only.

Build or pull the image locally before enabling the sandbox; it must include dependencies matching the current UCAgent build, pytest, and any required compiler or simulator. `container_path` can add tool directories inside the image. Host environment variables are not forwarded by default; add only required values, such as license variables, to `environment_allowlist`. Plugins can register alternate backends through the public `register_sandbox_backend` API. Current host-side boundaries include Code Agent backend processes, the UCAgent process launched by `act4-run`, plugin discovery/version probes, application-internal Git operations for repository snapshots and index management, and the ToffeeUT USDB waveform-reader CLI. Commands issued through `RunBashCommand` still go through the sandbox. The sandbox does not call executables installed only on the host. If Docker or the configured image is unavailable, the command fails with an error instead of running locally.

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
      desc: "Review the {DUT} clock and reset"
      task:
        - "Record the clock and reset signals with label {LABEL}"
    - name: "summarize_{DUT}"
      desc: "Summarize the review"
      task:
        - "Write the results to {OUT}/{DUT}_review.md"
```

Compose one stage and a group of stages in the workflow. The resulting `stage` contains `inspect_Adder`, `review_Mux`, and `summarize_Mux` in that order.

```yaml
stage:
  - '$(ref: ./shared_stages.yaml::stages.inspect, DUT=Adder)'
  - '$(expand: ./shared_stages.yaml::stages.review, DUT=Mux, LABEL="fast,debug")'
```

- `$(ref: file.yaml::key.path)` preserves the target's YAML type. Use it as a mapping value or a list item. A list target occupies one position as a single value.
- `$(expand: file.yaml::key.path)` splices the target list's items into the enclosing list in order, one level deep. An empty list removes the placeholder item.
- Separate mapping keys with dots and use zero-based list indexes, as in `stages.review[0].name`. Write each directive as a complete YAML scalar. Quote the scalar and use the other quote style for parameter strings inside it.
- `./` and `../` resolve from the declaring file's directory. Other relative paths try that directory first, then the startup directory, `~/.ucagent/`, and the launch presets for the current language. Absolute paths are also supported.
- `$(expand: app1:workflows/shared.yaml::stages.review)` reads from the `Plugin.root` of application `app1`. Application IDs use the selected applications and the existing discovery rules for installed entry points and `plugin.search_paths`. Files and symlinks must stay inside the application root. A reference reads configuration data. The caller selects which workflows, tools, and runtime hooks to activate. Include shared YAML files as package data when publishing an application.
- Append `NAME=value` parameters to override template values for the reference. Values use YAML types. For example, `CC=123` is an integer, `CC="123"` is a string, and `PORTS=[clk, rst]` is a list. Each right-hand side uses the caller's context, so `SOURCE={DUT}, DUT=Mux` keeps the original DUT in `SOURCE`. The resulting context applies to the filename, key path, target content, and nested references. `DUT=Mux` changes only that reference's rendering.
- The loader substitutes environment variables, renders templates, then selects and combines the fragments. Workspace, `--config`, and CLI overrides retain their usual precedence. An indexed override such as `stage[1]` sees the expanded list.

Supply startup settings such as the workflow selector, application search directories, and Agent role directly. A workflow template factory can supply variables for references. Its inputs must be available before it generates those variables. An `output` reference can select a path independent of `{OUT}` and factory variables. Missing files, keys or indexes, non-list `expand` targets, and cycles report the declaring file and configuration location at startup.

## 4. Skipping, Switching Stages, and Human Review

Skip or restore a stage at startup. These examples use `Adder` in `./workspace`. Replace `2` with the target runtime stage index and choose the command you need:

```bash
ucagent toffee-ut ./workspace Adder --skip 2
ucagent toffee-ut ./workspace Adder --unskip 2
```

Examples for the running console:

```text
skip_stage 2
unskip_stage 2
tool_invoke GoToStage '{"index":2}'
hmcheck_set 2 true
```

Replace `2` with the target index from the active run. `skip_stage` and `unskip_stage` change only future stages. `GoToStage` can switch to an already reached, unskipped stage; it does not roll back artifacts or revalidate them. `hmcheck_set` sets the review requirement; use `hmcheck_pass` or `hmcheck_fail` to record a decision on the current stage. Skip only stages that do not apply, because later Checkers may need their outputs.

## 5. Checker Configuration

Checker classes are specified via `clss`. Short names first resolve through the loaded plugins' Checker registry, then fall back to `ucagent.core.checkers`; full paths can point to custom modules. Load the providing plugin before using its short names:

```yaml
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

Stages for feature coverage, test templates, test cases, and line mapping use `BatchTask` to manage progress. When configuring batch tasks:

- Set `batch_size` before constructing `BatchTask`;
- Use the current source document and test files as the source of truth; checkpoints are only for recovery;
- Resynchronize source/generated tasks after source file changes, delete or mark expired tasks;
- Use `Check` to finish the current batch and expose the next one; in single the Agent calls `Complete`, while multi completes authorized substages and submits for framework finalization, without creating a new Sub for each batch;
- Failure diagnosis returns only a bounded missing range and the next step; do not dump the entire source or logs into the prompt.

ToffeeUT checks source-line mappings against the registered input documents. See the runtime `guide_doc/ut_stages.md` for line mappings and `guide_doc/ut_contracts.md` for design requirements and verification scenarios.

## 7. Custom Workflows

Copy the entire `stage` list into project configuration when changing it, or use `--override` for a targeted temporary change. This example uses a local `config.yaml` and enables the reference model for `Adder` in `./workspace`:

```bash
ucagent toffee-ut ./workspace Adder \
  --config ./config.yaml \
  --override 'runtime_options.ut_reference_model=True'
```

When adding a new stage, provide the task, reference document, output, and Checker simultaneously; if the stage requires skills, ensure that the same goal can still be achieved using standard tools and Checker when skills are disabled. Stage-specific skills, guide_doc, templates, and scripts collectively form the runtime contract, and any change at any layer should be tested synchronously.

## 8. Runtime Snapshot

After configuration resolution, UCAgent writes `.ucagent/runtime_config.json` to the workspace with resolved, non-sensitive fields such as `DUT`, `OUT`, `runtime_options`, and `ucagent_python_path`. Skill scripts read the snapshot through `load_runtime_config(workspace)`. `ucagent_python_path` is the absolute import root containing the running package's `ucagent/__init__.py`. The snapshot can also include `plugin_python_paths` for plugins loaded from local source.

The workspace `.ucagent/` directory and all its contents are read-only to the Agent/LLM. The shared system prompt prohibits creating, editing, deleting, moving, or changing permissions on these files through file tools, backend-native tools, shell commands, or scripts. Custom system prompts retain this rule. Built-in file tools reject writes, and the generated opencode configuration also denies native edits to this directory; reads remain available. UCAgent and public workflow tools can still maintain snapshots, progress, and evidence. When the runtime environment blocks work, the model should report the diagnostic and required operator action. The operator repairs configuration or the environment and restarts UCAgent; the model must not edit runtime state or framework/plugin source to repair the environment. Running processes do not automatically reload configuration, system prompts, or backend permissions.

## 9. Loop Stall Protection {#9-loop-stall-protection}

`single.direct.max_stalled_rounds` accepts a nonnegative integer and defaults to `0`, which disables the Checker-based pause threshold. In a single-mode `--loop`, the runtime checks the latest validation after each completed model round and counts repeated explicit failures in the same stage. Rounds without new validation do not count. File changes alone do not reset the counter.

In rounds with new validation, a stage transition, a passing check, batch progress, or the absence of an explicit diagnostic resets the counter. Failure identity is based on the stage, gate index, `error_code`, and `error`. When present, `failure_key` replaces `error` in that comparison. A changed identity starts the count at `1`.

The ordinary loop pauses at the threshold and preserves the task and artifacts. Address the failure, then enter `loop` in the console to continue. With `single.direct.autonomous_stage_work` enabled, the work list can first direct the agent to other independent work or schedule one recovery attempt. A blocked backend call remains subject to backend timeout and interruption controls.

Next: Run the [Mini Example](08_mini_example.md) first, then learn [Custom Tools](05_customize.md), [Template Files](04_template.md), and [Plugins](09_plugins.md) as needed.
