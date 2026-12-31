
# Command line

Use `ucagent --help` to list commands and `ucagent COMMAND --help` for the relevant options. For application help use `ucagent run --app ID --help`. Source and installed commands both read `config.yaml` from the invocation directory.

## Choose a command

| Command | Purpose |
| --- | --- |
| `run SOURCE` / `plan SOURCE` | Run a workflow or preview it as JSON without allocating a task. A directory supplies the DUT name by default. The packaged default workflow is `toffee-ut:ut`. |
| `run ARCHIVE --dut NAME` | Extract a local or HTTP(S) `.tar.gz` archive. Omit `--root`. |
| `global` / `master [ROOT]` | Open a [Global session](13_global_agent.md) or [Web Master](07_web_master.md). |
| `desktop [ARGS...]` | Start Global for the current project using this interpreter and UCAgent. Select a directory with `--project DIR` or attach to a running instance with `--connect HOST[:PORT]`. Use `--help` for client options. |
| `tasks` / `attach TASK` / `attach --path PATH` | List task IDs, connect to an execution or browse saved state. |
| `pause TASK` / `continue TASK` | Pause or continue a live execution. |
| `cancel TASK` / `stop TASK` / `resume TASK` | Cancel pending work, stop an execution or restart an exited task. See [task lifecycle](00_lifecycle.md) for role restrictions. |
| `delete TASK` / `clean-workspace PATH` | Permanently delete a managed task or clean a workspace. |
| `config init [FILE]` | Create an example configuration without overwriting a file. |
| `config show [PATH]` / `config explain [PATH]` | Print public values or include their sources. PATH is a dotted field name. |
| `config validate [FILE]` / `config test FILE` | Validate without launching or exercise configuration in a temporary workspace. |
| `apps` / `plugins` / `plugin show ID` / `plugin validate ID` | Discover applications and plugins, inspect help or validate dependencies. |
| `doctor` / `upgrade` / `hook message KEY` | Check the installation, upgrade from main or print a workspace hook message. |

## Examples

Run each command independently. Substitute an existing task ID for `task-1`.

```bash
ucagent plan Adder --app toffee-ut
ucagent run Adder --app toffee-ut:ut --ui tui --mcp full
ucagent run Adder --app toffee-ut --multi --no-skills --loop
ucagent run ./Example --root ./work --config job.yaml
ucagent global --start Adder --single
ucagent global --message "List tasks" --once
ucagent master
ucagent tasks
ucagent attach task-1
ucagent resume task-1 --preview
ucagent config explain skill.enabled --role single
```

`config validate FILE` only validates configuration. Run `config test FILE` on trusted configurations to exercise each enabled stage once in a temporary directory. Entry commands and checkers can have external effects. The walkthrough calls `Check` once per initialized stage. If an entry command fails, it reports `BLOCKED` and continues to the next stage. It skips `Complete`, service listeners and model conversations. Blocked stages, missing inputs, missing outputs and unfinished batches produce a nonzero exit. A passing walkthrough does not certify task completion.

A settings file may omit `stage`. A YAML workflow needs at least one stage outside ignored subtrees. For local checkers, use `ucagent config test task.yaml --append-py-path ./checkers`. Relative import directories resolve from the launch directory before the temporary workspace becomes active.

Use `resume TASK --preview` to inspect a restart by ID. Only the ID form supports `--preview` and `--reload-config`. For a task directory, use `plan --path TASK_DIR` to preview and `resume --path TASK_DIR` to restart with applicable workflow options. Omit SOURCE and `--root`.

## How settings take effect

In help and the tables below, `--[no-]skills` means choose `--skills` to enable skills or `--no-skills` to disable them. Omit both to inherit the setting. Workflow skills default to enabled. The same syntax applies to other paired flags. In Global, Single-specific options apply only to the initial task with `--start SOURCE --single`. One-time actions such as `--once` run only when requested.

| Setting | Web Launch | Global | Task TUI |
| --- | --- | --- | --- |
| Skills and execution preferences | Untouched fields inherit. Preview shows sources for supported switches. | Use `--start SOURCE` for initial task Skills. `--backend` controls Global. | `config_explain skill.enabled` reads the current session. |
| Inspection | Preview the launch before submitting. | `--once` exits after one turn or submission. | `attach` opens live or saved state. |
| Restart | Use Resume Task. | `/resume TASK` accepts explicit changes. | Run `ucagent resume TASK --preview` from a shell. |

Use [configuration precedence](../03_develop/03_workflow.md) to trace overrides. For example, the following checks an external client's shared arguments without printing their contents.

```bash
export UC_ENV_CMD_BACKEND_EX_ARGS="-m deepseek-flash"
ucagent config explain common.agent.cli_backend.extra_args --role single
```

`environment` records whether each variable was set at load time. `overridden` indicates a later or backend-specific declaration. `cleared` indicates an empty effective argument string.

## Options by command

Read the command column before combining options. The management root defaults to `./workspace`. Credential files contain one nonempty line.

### Workflow and inputs

| Option | Commands | Purpose |
| --- | --- | --- |
| `--root DIR` | run, plan, global, resume, attach, tasks, pause, continue, stop, cancel, delete, config | Management root, default ./workspace |
| `--dut NAME` | run, plan, global | DUT name, defaults to the input directory name |
| `--app ID[:FLOW]` | run, plan, global, config | Select ID or ID:FLOW, repeatable |
| `--plugin ID` | run, plan, global | Load an extension, repeatable |
| `--name NAME` | run, plan, global | Name the task |
| `--prepare JSON` | run, plan, global | Workflow preparation JSON object |
| `--output DIR` | run, plan, global | Select output directory, inherits workflow default |
| `--extract-dir DIR` | run | Archive extraction directory |
| `--single` | run, plan, global | Run a Single agent |
| `--multi` | run, plan, global | Run a Super with Subs |

### Configuration and diagnostics

| Option | Commands | Purpose |
| --- | --- | --- |
| `--config FILE` | run, plan, global, master, resume, config, apps, plugins, plugin | Replace the caller’s `config.yaml` or select an overlay for a restart |
| `--override PATH=VALUE` | run, plan, global, master, resume, config, config test, apps, plugins, plugin | Set a dotted field (repeatable). Conflicting scalar values fail |
| `--role {single,global,super,sub}` | config | Inspect settings for this role |
| `--version` | ucagent | Print the version and exit |
| `--pip-args ARGS` | upgrade | Pass additional arguments to pip install |

### Sessions and execution

| Option | Commands | Purpose |
| --- | --- | --- |
| `--start SOURCE` | global | Submit an initial workflow (default Multi) |
| `--once` | global | Exit after one turn or submission with `--message` or `--start` |
| `--message TEXT` | global, resume | Global message, initial task instruction or one-time restart guidance |
| `--loop-msg TEXT` | run, plan | Initial loop instruction |
| `--backend NAME` | run, plan, global, resume | Select the current role’s backend |
| `--model NAME` | run, plan, global, resume | Set the current role’s connection model without changing external client arguments |
| `--[no-]skills` | run, plan, global | Enable or disable workflow skills |
| `--skill-path DIR` | run, plan, global | Add a Skill directory when enabled |
| `--[no-]loop` | run, plan, global, resume | Enable or disable automatic execution |
| `--[no-]exit-on-completion` | run, plan, global, resume | Enable or disable automatic exit on completion |
| `--max-subs N` | run, plan, global, resume | Limit concurrent Subs to 1–128 (Multi only) |
| `--embed-tools {auto,on,off}` | run, plan, global, resume | Select embedding tools automatically, enable or disable them |
| `--interaction-mode {standard,enhanced,advanced}` | run, plan, global | Set Single interaction mode |
| `--[no-]force-todo` | run, plan, global | Require or stop requiring a TODO list for Single |
| `--[no-]todo-tools` | run, plan, global | Enable or disable Single TODO tools |
| `--[no-]context-tools` | run, plan, global | Enable or disable context tools (`tools.context_management`) |
| `--seed N` | run, plan, global | Random seed |
| `--sys-tips TEXT` | run, plan | Set the Single or Super task prompt |

### Stages, templates and tools

| Option | Commands | Purpose |
| --- | --- | --- |
| `--from-stage N` | run, plan, resume | Start at a zero-based stage |
| `--skip N` | run, plan | Skip a zero-based stage index. Do not use `--unskip` for the same index |
| `--unskip N` | run, plan | Unskip a stage |
| `--ref [N:]FILES` | run, plan | Add comma-separated references (repeatable). Default stage 0, `--ref=-1:FILE` for all stages |
| `--protect PATH` | run, plan, global | Protect a workspace path from writes, once per path |
| `--template-dir DIR` | run, plan | Standalone template directory |
| `--template-values FILE` | run, plan | Supply template values from a file |
| `--gen-instruct-file FILE` | run, plan, global | Generate instructions at a workspace-relative path |
| `--ex-tools TOOLS` | run, plan | Load extra tools |
| `--append-py-path DIR` | run, plan, global, config test | Add a Python import directory |
| `--guide-doc-path PATH` | run, plan, global | Append guidance documents |
| `--icmd COMMAND` | run, plan, global | Run a startup command in order |

### Interfaces, logs and services

| Option | Commands | Purpose |
| --- | --- | --- |
| `--ui {none,console,tui,web}` | run, plan, global, master | none skips local input, console opens the prompt, and tui opens a screen that returns to Console. Only run and plan accept web for a browser terminal |
| `--[no-]stream` | run, plan, global | Enable or disable streaming output |
| `--[no-]log` | run, plan, global, master, resume | Enable or disable logging. `--no-log` clears inherited log paths and cannot be combined with `--log-file`/`--msg-file`; when omitted, explicit paths enable logging |
| `--log-file FILE` | run, plan, global, master | System log file |
| `--msg-file FILE` | run, plan, global, master | Message log file |
| `--[no-]cmd-api` | run, plan, global, master | Enable or disable the command API |
| `--cmd-listen HOST:PORT` | run, plan, global, master | Command service HOST:PORT |
| `--cmd-password-file FILE` | run, plan, global, master | Read the command service password from a file |
| `--[no-]web-terminal` | run, plan, master | Enable or disable the Web Terminal |
| `--no-web-terminal` | global | Disable an inherited Web Terminal |
| `--terminal-listen HOST:PORT` | run, plan, master | Web Terminal HOST:PORT |
| `--terminal-password-file FILE` | run, plan, master | Read the terminal password from a file |
| `--web-listen HOST:PORT` | run, plan | Web UI HOST:PORT |
| `--web-password-file FILE` | run, plan | Read the Web UI password from a file |
| `--mcp {full,restricted,off}` | run, plan, global | Use full, restricted without file tools, or off |
| `--mcp-host HOST` | run, plan, global | MCP bind host |
| `--mcp-port PORT` | run, plan, global | MCP port, -1 for automatic assignment |

### Management and registration

| Option | Commands | Purpose |
| --- | --- | --- |
| `--listen HOST:PORT` | master | Bind Master (default `127.0.0.1:8800`, port 0 for automatic allocation) |
| `--key-file FILE` | master | Read the registration key from a file |
| `--password-file FILE` | master | Read the dashboard password from a file |
| `--default-backend NAME` | master | Default backend for managed tasks |
| `--connect-master HOST[:PORT]` | run, plan, global | Register with a Master (repeatable) |
| `--connect-key-file FILE` | run, plan, global | If supplied, pair one file with each `--connect-master` in order |
| `--client-id ID` | run, plan, global | Client registration ID |

### Inspection, restart and deletion

| Option | Commands | Purpose |
| --- | --- | --- |
| `--path PATH` | attach, plan, resume | Select a numbered task for attach, preview or restart. Only attach also accepts a Global root. Omit TASK and `--root`. |
| `--sub ID` | attach | Select a Sub under the Super |
| `--execution ID` | attach | Select a saved execution by client ID |
| `--attempt N` | attach | Select a Sub attempt from 1 with both `--sub` and `--execution` |
| `--preview` | resume | Validate and preview restart settings without starting |
| `--reload-config` | resume | Reload the last selected file, mutually exclusive with `--config` |
| `--sub-backend NAME` | resume | Select the Sub backend |
| `--sub-model NAME` | resume | Select the Sub model |
| `--yes` | delete | Skip the confirmation for permanent deletion |

## Environment Variable Description

UCAgent reads the environment placeholders in configuration files. If you use a signed-in OpenCode client, its model settings usually suffice. A literal value in a later configuration layer replaces the resolved value from an earlier layer.

### Model Configuration

| Environment Variable Name | Description | Default Value |
| :-------- | :--- | :----- |
| `OPENAI_MODEL` | OpenAI chat model name | None (must be configured) |
| `OPENAI_API_KEY` | OpenAI API key | None (must be configured) |
| `OPENAI_API_BASE` | OpenAI API base URL | None (must be configured) |
| `OPENAI_CONTEXT_SIZE` | Context window size in tokens for CLI clients that support it. Also the default LangChain summary threshold | CLI client default, `204800` for LangChain |
| `OPENAI_OUTPUT_SIZE` | Maximum model output per response, in tokens | Not set |
| `OPENAI_API_MODE` | OpenAI API mode used by the LangChain backend: `auto`, `responses`, or `chat_completions` | `auto` |
| `OPENAI_RESPONSES_PROBE_TIMEOUT` | Timeout in seconds for probing Responses API support before the first model call (must be positive) | `10` |
| `OPENAI_REASONING_EFFORT` | Reasoning effort passed verbatim to the OpenAI-compatible endpoint by the LangChain backend; use a value supported by your model | `xhigh` |
| `OPENAI_TEMPERATURE` | Sampling temperature for the OpenAI model | Not set |
| `OPENAI_TOP_P` | Nucleus sampling (`top_p`) parameter for the OpenAI model | Not set |
| `UC_MODEL_TYPE` | LangChain model provider | `openai` |
| `ANTHROPIC_BASE_URL` | Anthropic endpoint | Configure for your service |
| `ANTHROPIC_MODEL` | Anthropic Claude model name | `claude-3-7-sonnet-20250219` |
| `ANTHROPIC_AUTH_TOKEN` | Anthropic API key | None (must be configured) |
| `GOOGLE_GENAI_MODEL` | Google Gemini model name | `gemini-2.5-pro` |
| `GOOGLE_GENAI_API_KEY` | Google Generative AI API key | None (must be configured) |

To override model connections per role, set role-scoped variables (`SINGLE_`, `GLOBAL_`, `SUPER_`, `SUB_` with `MODEL_NAME` / `API_BASE` / `API_KEY`, such as `SUPER_MODEL_NAME` or `SUB_API_KEY`); see the [Multi-Agent Guide](11_multi_agent.md).

### Embedding Model Configuration

| Environment Variable Name | Description | Default Value |
| :-------- | :--- | :----- |
| `EMBED_MODEL` | Vector embedding model name | None (must be configured) |
| `EMBED_OPENAI_API_KEY` | OpenAI API key for the embedding model | None (must be configured) |
| `EMBED_OPENAI_API_BASE` | OpenAI API base URL for the embedding model | None (must be configured) |

### Langfuse Monitoring Configuration

| Environment Variable Name | Description | Default Value |
| :-------- | :--- | :----- |
| `ENABLE_LANGFUSE` | Whether to enable Langfuse tracing monitoring | `false` |
| `LANGFUSE_PUBLIC_KEY` | Langfuse public key | None (must be configured) |
| `LANGFUSE_SECRET_KEY` | Langfuse secret key | None (must be configured) |
| `LANGFUSE_URL` | Langfuse service address | `http://localhost:3000` |

### Conversation Summary Configuration

| Environment Variable Name | Description | Default Value |
| :-------- | :--- | :----- |
| `SUMMARY_MAX_CTX_TOKEN` | Estimated context token limit that triggers compression; `0` disables this trigger condition | `204800` |
| `SUMMARY_MAX_SUM_TOKEN` | Output token limit for each summary generation, must be greater than `0` | `8192` |
| `SUMMARY_MAX_KEEP_MSG` | Context message count limit that independently triggers compression; `0` disables this trigger condition | `100` |
| `SUMMARY_TAIL_KEEP_MSG` | Number of recent messages retained for the LLM | `1` |

`SUMMARY_MAX_CTX_TOKEN` and `SUMMARY_MAX_KEEP_MSG` are independent triggers—exceeding either threshold triggers compression. Context tokens are estimated before each model call; whenever the provider returns usage data during execution, the LangChain backend calibrates subsequent estimates against the latest actual input token count.

In `status`, `ProviderTokens` shows cumulative server-side tokens as `input/output/total`, `Context` shows the current estimate against the threshold, and `Compression` shows the reason and before/after sizes for the latest compression.

### LLM Rate Limiting Configuration

| Environment Variable Name | Description | Default Value |
| :-------- | :--- | :----- |
| `ENABLE_LLM_RATE_LIMIT` | Whether to enable LLM request rate limiting | `false` |
| `LLM_MAX_RPS` | Maximum requests per second for LLM | `10` |

### LLM Auxiliary Suggestion Configuration

| Environment Variable Name | Description | Default Value |
| :-------- | :--- | :----- |
| `ENABLE_LLM_FAIL_SUGGESTION` | Whether to enable intelligent suggestions for stage failures | `false` |
| `FAIL_SUGGESTION_MODEL` | Model name used for failure suggestions | None (must be configured) |
| `FAIL_SUGGESTION_API_KEY` | API key for failure suggestions | None (must be configured) |
| `FAIL_SUGGESTION_API_BASE` | API base URL for failure suggestions | None (must be configured) |
| `FAIL_SUGGESTION_MFCOUNT` | Minimum number of failures to trigger failure suggestions | `3` |
| `FAIL_SUGGESTION_TEMPERATURE` | Temperature parameter for the failure suggestion model | Not set |
| `FAIL_SUGGESTION_TOP_P` | Top_p parameter for the failure suggestion model | Not set |
| `ENABLE_LLM_PASS_SUGGESTION` | Whether to enable intelligent review for stage passes | `false` |
| `PASS_SUGGESTION_MODEL` | Model name used for pass review | None (must be configured) |
| `PASS_SUGGESTION_API_KEY` | API key for pass review | None (must be configured) |
| `PASS_SUGGESTION_API_BASE` | API base URL for pass review | None (must be configured) |
| `PASS_SUGGESTION_TEMPERATURE` | Temperature parameter for the pass review model | Not set |
| `PASS_SUGGESTION_TOP_P` | Top_p parameter for the pass review model | Not set |

### Process Control Configuration

| Environment Variable Name | Description | Default Value |
| :-------- | :--- | :----- |
| `HUMAN_CHECK_CK` | Enables manual checkpoint review in the `formal:formal` workflow | `false` |
| `UC_ENV_CMD_BACKEND_EX_ARGS` | Extra CLI backend arguments shared by new and resumed sessions | None |
| `UC_ENV_CMD_BACKEND_EX_ARGS_N` | Additional arguments only for new sessions | None |
| `UC_ENV_CMD_BACKEND_EX_ARGS_C` | Additional arguments only when resuming a session | None |

`single.direct.max_stalled_rounds` defaults to `0` (disabled). Set a positive value with `--override single.direct.max_stalled_rounds=VALUE` to limit consecutive stalled rounds in `--loop`. See [Loop Stall Protection](../03_develop/03_workflow.md#9-loop-stall-protection) for counting and recovery rules.

### Application settings

Each [application](../04_case/applications.md) defines its own workflow settings. For example, see [ToffeeUT settings](../04_case/toffee_ut/options.md) for test seeds, worker counts, timeouts and simulators.
