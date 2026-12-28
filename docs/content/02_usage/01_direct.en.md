
# Connect to a model API with LangChain

Use `--backend langchain` to call the model provider's API directly and run workflow tools in the UCAgent process. Have the model name, API URL and credentials ready. For OpenCode, use [client configuration](../01_start/00_installation.md#3-configure-the-model-backend) instead.

Section 1 applies to workflows using this backend. The remaining sections use ToffeeUT to demonstrate launching and controlling a task.

## 1. Configure the Model {#1-configure-the-model}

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

UCAgent uses an OpenAI-compatible interface. For the LangChain backend, `OPENAI_API_MODE` defaults to `auto`: it probes the Responses API before the first model call and falls back to Chat Completions only when the server explicitly rejects it. Set it to `responses` or `chat_completions` to pin the protocol. `OPENAI_REASONING_EFFORT` defaults to `xhigh` and is passed verbatim to the server, so choose a value supported by your model.

Configure an embedding model if you need semantic search or memory tools:

```bash
export EMBED_MODEL="<embedding_model>"
export EMBED_OPENAI_API_KEY="$OPENAI_API_KEY"
export EMBED_OPENAI_API_BASE="$OPENAI_API_BASE"
```

Single mode disables embedding tools by default. To enable them, append `--no-embed-tools false` to the launch command or set `single.launch.no_embed_tools` to `false`.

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

The configuration file supports environment variable placeholders in the form `$(NAME: default)`. See [Workflow Configuration](../03_develop/03_workflow.md#3-configuration-loading-and-template-variables) for loading order and [Parameter Description](./03_option.md) for CLI overrides and other model providers.

## 2. Prepare the Workspace

Prepare a [project workspace](15_workspaces.md) for your workflow. If you came from the [documentation example](../03_develop/08_mini_example.md), return there after configuring the model. For the ToffeeUT example below, prepare RTL, specifications and `workspace/task-1@Adder@toffee-ut@ut/` as shown in the [single-task guide](../01_start/02_normal_mode.md).

## 3. Using the CLI Directly

Start the prepared workspace with the LangChain backend:

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --agent-mode single \
  --backend langchain --tui --loop
```

If you omit `--loop`, enter `loop` in the TUI to start.

Common parameters:

- `--config <path>`: Specifies the project configuration; if not specified, the hierarchical default configuration is used.
- `--output <name>`: Changes the output directory under the workspace. This example defaults to `ut_project`.
- `--human` / `-hm`: Opens the ordinary interactive Console. Stage settings determine whether human review is required.
- `--tui`: Opens the terminal UI. See [interface and display options](./03_option.md#interface-and-display) for browser access.
- `--skip <index>`, `--unskip <index>`: Skip or restore a stage by its runtime index. Use `task_status` to look up the index.
- `--no-write <path ...>`: Protects paths inside the workspace. Relative paths are resolved from the launch directory. See [CLI options](./03_option.md) for details.

## 4. Common Actions in the TUI

```text
task_status
current_tips
```

To intervene after a stage failure, pause and wait for active work to finish. Fix the issue reported by the Checker, then run each command below and wait for its result. Once `Check` passes, record the stage journal before calling `Complete`:

```text
tool_invoke Check
tool_invoke SetCurrentStageJournal {"journal":"Fixed the reported issue and passed Check","mode":"append"}
tool_invoke Complete
```

If a check has no output, inspect the logs. Request cancellation of active model or tool work with `Ctrl+C` or the [HTTP operation API](10_runtime_control.md#4-http-queries-and-control) and wait for it to end. See [Human intervention and stage review](./02_assit.md) for completion requirements such as reference files, skill evidence, and human review, and for check diagnostics.

### Model Request Failures and Retries

When a LangChain automatic loop hits a non-retryable HTTP 4xx error, it stops immediately and keeps the original error for inspection. Your conversation history and stage state remain intact—stages still advance only through `Check`, `Complete`, and any required human review. After fixing the endpoint URL, model or credentials, or tool messages in the conversation, enter `loop` to resume.

HTTP 408, 409, 429, 5xx, and unclassified connection or runtime errors still follow the configured retry limits and backoff delays. If you record missing tool results manually, you can retry so the model handles the recorded tool failure; if subsequent requests keep failing without progress, the loop stops again.

## 5. Artifacts and Next Steps

The workflow sets the output directory. In this ToffeeUT example, specifications, tests and run receipts are under `<workspace>/ut_project/`. See [results and deliverables](../01_start/06_summary.md).

- To involve an external Code Agent: Read [MCP Integration](../01_start/03_mcp_mode.md).
- To centrally manage multiple tasks: Read [Master Mode](../01_start/04_master_mode.md).
- To modify stages, tools, or Checkers: Start with [Custom Development Quick Start](../03_develop/01_quick_start.md).
