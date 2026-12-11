
# Direct Usage

See [Project Workspaces](15_workspaces.md) for shared CLI, single/multi and Web project rules.

Use `--backend langchain` to connect UCAgent directly to a model in one terminal. This backend binds the verification tools in process.

This guide runs `toffee-ut:ut` for a selected DUT. Its default output is `<workspace>/ut_project/`.

## 1. Configure the Model

Environment variables are recommended:

```bash
export OPENAI_MODEL="<model_name>"
export OPENAI_API_KEY="<api_key>"
export OPENAI_API_BASE="https://<provider>/v1"
```

Optional context and output limits use `OPENAI_CONTEXT_SIZE` and `OPENAI_OUTPUT_SIZE`. Choose values supported by your model; see the [environment variable reference](03_option.md) for their effects. You can save the `export` lines above in a private `~/.ucagent_env` file and load it in each launch terminal:

```bash
source ~/.ucagent_env  # Load your saved model configuration; this does not create the file
```

Do not commit files containing actual credentials.

UCAgent uses the OpenAI-compatible interface. The `OPENAI_API_MODE` for the LangChain backend defaults to `auto`: it probes the Responses API before the first model operation and falls back to Chat Completions only if the server explicitly does not support it. Set it to `responses` or `chat_completions` if you need to fix the protocol. `OPENAI_REASONING_EFFORT` defaults to `xhigh`; the value is passed to the server as-is, so please fill in a value supported by your model.

Configure an embedding model if you need semantic search or memory tools:

```bash
export EMBED_MODEL="<embedding_model>"
export EMBED_OPENAI_API_KEY="$OPENAI_API_KEY"
export EMBED_OPENAI_API_BASE="$OPENAI_API_BASE"
```

Single mode disables embedding tools by default. Configure `single.launch.no_embed_tools`, or explicitly enable them at startup with:

```bash
--no-embed-tools false
```

You can also write the same keys into the project `config.yaml`:

```yaml
common:
  agent:
    openai:
      model_name: "<model_name>"
      openai_api_key: "<api_key>"
      openai_api_base: "https://<provider>/v1"
      api_mode: auto
      reasoning_effort: xhigh
    embed:
      model_name: "<embedding_model>"
      openai_api_key: "<api_key>"
      openai_api_base: "https://<provider>/v1"
      dims: 4096
```

The configuration file supports environment variable placeholders in the form `$(NAME: default)`. For the hierarchical loading order, CLI override methods, and other model providers, see [Parameter Description](./03_option.md).

## 2. Prepare the Workspace

Prepare the RTL, specifications, and `workspace/Adder/` workspace as shown in [Normal Mode](../01_start/02_normal_mode.md). ToffeeUT creates the native DUT package during the workflow's build stage.

## 3. Using the CLI Directly

Start the prepared workspace with the LangChain backend:

```bash
ucagent toffee-ut workspace/Adder Adder --agent-mode single \
  --backend langchain --tui --loop
```

If you omit `--loop`, enter `loop` in the TUI to start.

Common parameters:

- `--config <path>`: Specifies the project configuration; if not specified, the hierarchical default configuration is used.
- `--output <name>`: Changes the output directory under the workspace. ToffeeUT defaults to `ut_project`.
- `--human` / `-hm`: Starts human-intervention mode.
- `--tui`: Opens the TUI; if not using the TUI, you can use `--web-console` or `--web-terminal`.
- `--skip <index>`, `--unskip <index>`: Controls stages by runtime stage index; the index is based on what is displayed in `status`/`hmcheck_list`.
- `--no-write <path ...>`: Prohibits writing to existing files or directories within the workspace; wildcard paths can be used for non-existent targets. See [Parameter Description](./03_option.md) for security restrictions.

## 4. Common Actions in the TUI

```text
status
current_tips
loop
```

When a stage fails, wait for the active operation to end, inspect the files and next steps reported by the Checker, repair them, then invoke each command and wait for its result:

```text
tool_invoke Check
tool_invoke Complete
```

If a check has no output, inspect the logs. Cancel active model/tool work with `Ctrl+C` or the [HTTP operation API](10_runtime_control.md) and wait for it to end. The following tool calls also use the model-operation slot and are rejected while it is busy:

```text
tool_invoke StdCheck {"lines":-1}
tool_invoke KillCheck
```

For a complete command reference, see [Human-Machine Collaborative Verification](./02_assit.md) and [TUI](./04_tui.md).

### Model Request Failures and Retries

When a LangChain automatic loop receives a non-retryable HTTP 4xx rejection,
it stops the current loop immediately and retains the original error for inspection.
Correct the service URL, model/credentials, or conversation/tool messages, then enter `loop` again.
HTTP 408, 409, 429, 5xx, and unclassified connection/runtime errors retain the existing retry limits and delays.
A request may be retried after missing tool results have actually been recorded,
so the model can handle the recorded tool failure. If a later request is still
rejected without further recovery progress, the loop stops.
Stopping retries does not clear the conversation, advance stages, or bypass Check, Complete, or human authorization.

## 5. Artifacts and Next Steps

Specifications, tests, and run receipts are under `<workspace>/ut_project/`. See [Result Analysis and Workflow Summary](../01_start/06_summary.md) for details.

- To involve an external Code Agent: Read [MCP Integration](../01_start/03_mcp_mode.md).
- To centrally manage multiple tasks: Read [Master Mode](../01_start/04_master_mode.md).
- To modify stages, tools, or Checkers: Start with [Custom Development Quick Start](../03_develop/01_quick_start.md).
