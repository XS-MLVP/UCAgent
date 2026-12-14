
# Parameter Description

## Parameters and Options

The usage of UCAgent is:

```bash
ucagent [application] <workspace> <dut_name> [options]
ucagent [workspace] --agent-mode multi [options]
ucagent [workspace] --as-master [options]
ucagent attach <session_dir> --agent <agent_id>
ucagent clean-project [--workspace <project-dir>]
ucagent prepare-workspace --application <app[:workflow]> --source <dir> --workspace <dir> --dut <name>
```

New direct tasks use `toffee-ut:ut` unless configured otherwise. Use `ucagent toffee-ut <workspace> <dut>` to select the application's default workflow, or `--application toffee-ut:ut` to select the exact workflow. Run `ucagent --list-apps` to see available applications. If a workspace shares its name with an application or subcommand, use a path beginning with `./`.

Use an application ID from `--list-apps` as the prefix. An unknown prefix occupies the workspace position and may cause an extra-argument error. UnitTest is retired; prepare a new workspace using the [migration guide (Chinese)](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UnitTest/README.md).

`prepare-workspace` requires a preparation hook on the selected workflow. It accepts `--options '<JSON object>'` (omit it or pass `{}` for `toffee-ut:ut`) and `--timeout <seconds>` (default: 900). The tables below show the defaults under the built-in configuration; use `--help` for the full command syntax.

`clean-project` deletes one stopped project in full, defaulting to `workspace/`. See [Project cleanup](15_workspaces.md#cleaning-projects-and-development-caches).

## Input and Output

- workspace: The directory used by the workflow. For example, Adder's unit test inputs can live in `workspace/Adder/`.
  - `workspace/<DUT_DIR>/README.md`: DUT verification requirements and objectives
  - `workspace/<DUT_DIR>/*.md`: Other reference files
  - `workspace/<DUT_DIR>/*.{v,sv}`: RTL sources with their includes and other dependencies
  - Other files related to verification (e.g., provided test instances, requirement specifications, etc.)
- dut_name: The name of the Design Under Test, i.e., <DUT_DIR>, for example: Adder

### Output

- The workflow prepares `guide_doc/` and generates documentation, tests, and run results by stage. `--output` overrides the workflow's output directory. The default unit testing workflow uses `ut_project` and writes run evidence under `ut_project/results/`.

> For a detailed explanation of the output, refer to [Result Analysis and Process Summary](../01_start/06_summary.md#workspace-structure)

### Task and workspace

| Parameter | Required | Description | Example |
| :-------- | :--: | :----------------------------------------------------------- | :------- |
| workspace | Positional; optional for idle multi/Master | Project workspace or local `.tar.gz` / HTTP(S) archive URL; defaults to `workspace/` under the launch directory | ./workspace |
| dut | Required for normal tasks; optional for interactive multi | DUT name; required when multi starts an explicit initial workflow | Adder |

| Option | Short | Value/Type | Default | Description |
| --- | --- | --- | --- | --- |
| --workspace-base | | path | /tmp/ucagent_workspace_base | Base directory for extracting archive workspaces; the effective workspace is `<base>/<archive-name>/workspace` |
| --output | | dir | Workflow `output`, or `output` if undeclared | Output directory name |

### Configuration and workflows

| Option | Short | Value/Type | Default | Description |
| --- | --- | --- | --- | --- |
| --config | | path | Look for `config.yaml`; skip it if absent | Specify a configuration file, e.g., `--config ./config.yaml` |
| --plugin | | id/path (repeatable) | Configuration | Load ordinary plugins without workflows |
| --application | | app[:workflow] (repeatable) | Configuration | Load applications; multiple apps require exactly one explicit workflow |
| --override | | A.B.C=VALUE[,X.Y=VAL2,...] | None | Override configuration using dot-path notation, can be used repeatedly; values are parsed as Python literals, booleans should be written as `True/False`, unparsed values are treated as strings |
| --explain-config | | [current/single/global/super/sub] | Off; bare flag uses `current` | Show effective Agent settings and their sources, with secrets redacted; do not start execution |

### Execution and models

| Option | Short | Value/Type | Default | Description |
| --- | --- | --- | --- | --- |
| --interaction-mode | -im | standard/enhanced/advanced | standard | Interaction mode; enhanced includes planning and memory management, advanced includes adaptive strategies |
| --seed | | int | Random | Random seed (automatically random if not specified) |
| --sys-tips | | str | Empty | Override system prompt |
| --loop / --no-loop | -l | flag | Startup loop off in single | Control whether to submit `loop` during initialization (supports `--loop-msg`); see [Runtime Control](10_runtime_control.md) for other startup behavior |
| --loop-msg | | str | Empty | The first message injected when entering the loop |
| --agent-mode | | single / multi | single | Select single Agent or three-layer Global/Super/Sub execution. See [Multi-Agent](11_multi_agent.md) and [Global Agent](13_global_agent.md) |
| --max-subagents | | int | 5 (multi) | Per-Super limit for concurrently running Subs; multi only (1–128) |
| --backend | | str | `opencode` | Specify backend (overrides configuration file settings) |
| --icmd | | str (repeatable) | [] | Initial commands to execute at startup, can be used multiple times |
| --exit-on-completion / --no-exit-on-completion | -eoc | flag | Off in single | Exit when the current mode's task finalization conditions are met; see [Global Agent](13_global_agent.md) for multi |

### Interface and display

| Option | Short | Value/Type | Default | Description |
| --- | --- | --- | --- | --- |
| --stream-output | -s | flag | Off | Stream output to the console |
| --human | -hm | flag | Off | Start the ordinary interactive Console |
| --tui | | flag | Off | Enable terminal TUI interface |
| --web-console | | [host:port [password]] | Off | Run the terminal in a browser without local interaction. Without an address, port selection starts at `localhost:8000` |
| --web-terminal | | [host[:port] [password]] | Off | Start Web Terminal on the existing instance; it can coexist with a local terminal. The bare flag currently starts port selection at `localhost:8000` |

Check the startup log for the listening address.

Use an explicit `host:port` to fix the binding. To enable HTTP Basic Auth, pass the address and password together as one quoted argument. For example:

```bash
ucagent toffee-ut workspace/Adder Adder --tui --web-console '127.0.0.1:8000 mysecret'
ucagent toffee-ut workspace/Adder Adder --human --web-terminal '127.0.0.1:8818 mysecret'
```

See [Web Master User Guide](07_web_master.md) for the Master's Dashboard, Launch, Task, and Agent pages.

### Stages and history

| Option | Short | Value/Type | Default | Description |
| --- | --- | --- | --- | --- |
| --force-stage-index |      | int             | Unset  | Resumes saved progress by default; explicitly selecting an index (including 0) resets saved data from that stage onward when rewinding |
| --ref | | str (repeatable) | [] | Reference files a stage must read, in the form `[stage_index:]file_path1[,file_path2]`; omit the index for stage 0, or use `-1` for all stages |
| --skip              |      | int (repeatable)   | []     | Skips the specified stage index; can be provided repeatedly                  |
| --unskip            |      | int (repeatable)   | []     | Unskips the specified stage index; can be provided repeatedly              |
| --no-history | | flag | Off | Disable loading history from the working directory |

### Documents, templates and file protection

| Option | Short | Value/Type | Default | Description |
| --- | --- | --- | --- | --- |
| --template-dir | | path | None | Custom template directory |
| --template-overwrite | | flag | No | Allow overwriting existing content when rendering templates to the workspace |
| --template-cfg-override | | path (repeatable) | [] | Override template configuration from YAML files, can be used multiple times |
| --no-write | -nw | path1 path2 ... | None | Protect paths inside the workspace; relative paths start at the launch directory, and non-glob paths must already exist. Quote glob patterns |
| --gen-instruct-file | -gif | file | AGENTS.md | Generate a guidance file for external Agents under the workspace (overwrites if exists) |
| --guide-doc-path | | path (repeatable) | None | Supply a custom `guide_doc` source directory or append files under the selected workflow's copy policy; the last valid directory wins |

### Tools and skills

| Option | Short | Value/Type | Default | Description |
| --- | --- | --- | --- | --- |
| --force-todo / --no-force-todo     | -fp  | flag      | No     | Enables the ToDo tool in standard mode and includes ToDo information in each round's prompt |
| --use-todo-tools / --no-use-todo-tools | -utt | flag      | No     | Enables ToDo-related tools (not limited to standard mode)                       |
| --use-skill / --no-use-skill | | flag | On | Explicitly enable/disable SKILL; uses configuration value if not specified, built-in configuration defaults to on |
| --extra-skill-path | | path | None | Load extra skills and enable skill support; cannot be combined with `--no-use-skill`. See [Skills](08_skill.md) |
| --ex-tools | -et | name1[,name2...] | None | Comma-separated importable tool classes (e.g., `my_tools.MyCustomTool`); repeatable |
| --no-embed-tools | | `true_or_false` (value optional) | Embedding tools disabled in single | A bare flag or `true` disables embedding-based retrieval and memory tools; `false` enables them |
| --append-py-path    | -app | path (repeatable)  | []     | Adds Python paths or files for module loading            |
| --enable-context-manage-tools |      | flag      | Off   | Enables context management tools; applicable to scenarios requiring explicit context management, such as API mode |

The ToDo tool is used to record plans and does not replace stage verification. Step indices start from 1; a new plan requires 2–20 steps. See the [Tool List](../03_develop/06_tool_list.md) for tool purposes.

### MCP and HTTP services

| Option | Short | Value/Type | Default | Description |
| --- | --- | --- | --- | --- |
| --mcp-server | | flag | No | Start MCP with the tools permitted by configuration, including enabled file tools |
| --mcp-server-no-file-tools |      | flag      | No        | Start MCP without the file operation group; [workflow-required tools](../01_start/03_mcp_mode.md) must still be available |
| --mcp-server-host          |      | host      | 127.0.0.1 | Server listening address                   |
| --mcp-server-port | | int | 5000 | Use `-1` to allocate a port automatically; check the actual listening address with `mcp_server_status` |
| --export-cmd-api | | [host[:port] [password]] | Off | Start a CMD API server, default `127.0.0.1:8765`; a password enables HTTP Basic Auth |

### Master management and connections

| Option | Short | Value/Type | Default | Description |
| --- | --- | --- | --- | --- |
| --as-master | | [host[:port]] | Off | Start a Master API server, default `0.0.0.0:8800` |
| --master | | host[:port] [key] | [] | Connect to a Master API server; default port `8800`, optional access key, repeatable |
| --client-id         |      | str           | None     | Client identifier used when connecting to the Master (used with --master)              |
| --as-master-key     |      | str           | None     | Access key required for client registration (used with --as-master)             |
| --as-master-password|      | str           | None     | HTTP Basic Auth password to protect the Master API (used with --as-master)      |
| --as-master-persist |      | [path]         | ./workspace | Select the persistent Master management directory (with --as-master)   |

### Logs and recording

| Option | Short | Value/Type | Default | Description |
| --- | --- | --- | --- | --- |
| --log      |      | flag      | No     | Enables logging                         |
| --log-file |      | path      | Auto   | Log file; relative paths resolve against the project root |
| --msg-file |      | path      | Auto   | Message log file; relative paths resolve against the project root |

### Checks and management

| Option | Short | Value/Type | Default | Description |
| --- | --- | --- | --- | --- |
| --list-apps | | flag | No | List discoverable application IDs, kinds, and brief descriptions, then exit |
| --list-plugins | | flag | No | List discoverable extension IDs, kinds (`application` or `plugin`), and brief descriptions, then exit |
| --plugin-help | | id/path | | Show the application or plugin description and custom help, then exit |
| --validate-plugin | | name/path (repeatable) | [] | Validate plugin manifest, compatibility, dependencies, commands, and resources then exit |
| --emulate-config | | flag | No | Traverse the stages from `--config <path>` and run their Checkers in a temporary workspace |
| --version     |      | flag        |        | Prints the version and exits                                          |
| --upgrade     |      | [pip_args]  | No     | Upgrades UCAgent from the GitHub main branch; optional additional pip arguments can be passed  |
| --check | | flag | No | Check for the default configuration, language resources, launch presets, and backend assets, then exit |
| --hook-message | | str | None | Emit a Code Agent hook prompt |

The value for `--hook-message` has the form `[config_file.yaml::]continue_prompt_key[|stop_prompt_key]`. Quote the entire value if it contains `|`.

### Examples

Run a prepared DUT directly:

```bash
ucagent toffee-ut workspace/Adder Adder --backend langchain --tui --loop
```

Use the command-line backend to invoke verification tools via MCP:

```bash
ucagent toffee-ut workspace/Adder Adder --backend opencode \
  --no-embed-tools --mcp-server --mcp-server-port -1 --tui --loop
```

Temporarily override configuration:

```bash
ucagent toffee-ut workspace/Adder Adder --config config.yaml \
  --override 'runtime_options.ut_reference_model=True' \
  --override 'common.agent.conversation_summary.max_tokens=16384'
```

`--override` is processed after YAML loading and accepts Python literals such as `True` or `['toffee-ut:ut']`. Quote the entire `key=value` argument in the shell; pass separate options for multiple overrides. YAML booleans use `true/false`. See [Workflow Configuration](../03_develop/03_workflow.md#3-configuration-loading-and-template-variables) for configuration priority and list replacement rules.

## Environment Variable Description

Environment variables resolve `$(NAME: default)` placeholders in configuration files. A literal value in a later configuration layer replaces the resolved value from an earlier layer.

### Model Configuration

| Environment Variable Name | Description | Default Value |
| :-------- | :--- | :----- |
| `UC_MODEL_TYPE` | LangChain model provider: `openai`, `anthropic`, or `google_genai` | `openai` |
| `OPENAI_MODEL` | OpenAI chat model name | None (must be configured) |
| `OPENAI_API_KEY` | OpenAI API key | None (must be configured) |
| `OPENAI_API_BASE` | OpenAI API base URL | None (must be configured) |
| `OPENAI_CONTEXT_SIZE` | Context window size for CLI clients that support it; also the LangChain summary threshold when `SUMMARY_MAX_CTX_TOKEN` is unset | CLI client default, `204800` for LangChain |
| `OPENAI_OUTPUT_SIZE` | Maximum model output per response, in tokens | Not set |
| `OPENAI_API_MODE` | OpenAI API mode used by the LangChain backend: `auto`, `responses`, or `chat_completions` | `auto` |
| `OPENAI_RESPONSES_PROBE_TIMEOUT` | Timeout in seconds for the Responses API capability probe before first model work, must be a positive number | `10` |
| `OPENAI_REASONING_EFFORT` | Reasoning effort for the LangChain backend; passed as-is according to the string supported by the current OpenAI or compatible model service | `xhigh` |
| `OPENAI_TEMPERATURE` | OpenAI model temperature parameter | Not set |
| `OPENAI_TOP_P` | OpenAI model top_p parameter | Not set |
| `ANTHROPIC_MODEL` | Anthropic Claude model name | `claude-3-7-sonnet-20250219` |
| `ANTHROPIC_BASE_URL` | Anthropic service URL for LangChain (`common.agent.anthropic.base_url`) | Placeholder; set the actual service URL |
| `ANTHROPIC_AUTH_TOKEN` | Anthropic API key read by UCAgent (`common.agent.anthropic.api_key`) | None (must be configured) |
| `GOOGLE_GENAI_MODEL` | Google Gemini model name | `gemini-2.5-pro` |
| `GOOGLE_GENAI_API_KEY` | Google Generative AI API key | None (must be configured) |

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
| `SUMMARY_MAX_CTX_TOKEN` | Estimated context token limit that triggers compression; `0` disables this trigger condition | `OPENAI_CONTEXT_SIZE` (default `204800`) |
| `SUMMARY_MAX_SUM_TOKEN` | Output token limit for each summary generation, must be greater than `0` | `8192` |
| `SUMMARY_MAX_KEEP_MSG` | Context message count limit that independently triggers compression; `0` disables this trigger condition | `100` |
| `SUMMARY_TAIL_KEEP_MSG` | Number of recent messages retained for the LLM | `1` |

`SUMMARY_MAX_CTX_TOKEN` and `SUMMARY_MAX_KEEP_MSG` are two independent trigger conditions; exceeding either one will trigger compression. Context tokens are estimated values before the model call; if the model service returns usage during execution, the LangChain backend will calibrate subsequent estimates using the most recent actual input tokens. In `status`, `ProviderTokens` displays the server-side cumulative tokens as `input/output/total`, `Context` displays the current estimated value and threshold, and `Compression` displays the reason for the most recent compression and the size before and after.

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
| `HUMAN_CHECK_CK` | Human review of checkpoints in the `formal:formal` workflow | `false` |
| `UC_ENV_CMD_BACKEND_EX_ARGS` | Additional arguments for command-line backend execution | None |

`single.direct.max_stalled_rounds` defaults to `0` (disabled). Use `--override single.direct.max_stalled_rounds=VALUE` with a positive integer to limit consecutive stalled rounds in `--loop`. See [Loop Stall Protection](../03_develop/03_workflow.md#9-loop-stall-protection) for counting and recovery rules.

### Unit Testing Configuration

`toffee-ut:ut` configures unit testing under `runtime_options` in YAML. Examples include `ut_run_seed` (when unset, pass a seed to `RunToffee` or use the task seed), `ut_workers` (default `1`), and `ut_timeout` (default `1200` seconds). See [Unit Testing: Simulators and Run Results](15_simulators.md) for simulator selection, build configuration, and result paths.
