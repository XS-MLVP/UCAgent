
# FAQ

## Models and Configuration

### How to switch models?

When using LangChain with OpenAI or a compatible provider, you can switch models using environment variables:

```bash
export OPENAI_MODEL="<model_name>"
export OPENAI_API_KEY="<api_key>"
export OPENAI_API_BASE="https://<provider>/v1"
```

Edit `common.agent.openai.model_name` and related fields in the project's `config.yaml`, or select another file with `--config <path>`. See [Workflow Configuration](../03_develop/03_workflow.md#3-configuration-loading-and-template-variables) for precedence and the [CLI options](./03_option.md) for model environment variables. If you launched an external MCP client manually, configure its model in that client.

### How to use `--no-embed-tools`?

The built-in configuration disables embedding and retrieval tools in single mode. A bare `--no-embed-tools` or `--no-embed-tools true` disables them. After configuring an embedding model, enable them explicitly with:

```bash
--no-embed-tools false
```

Embedding tools are not a prerequisite for ordinary file tools or test tools.

## Execution and Recovery

### How do I run independent projects?

Use a different workspace path, for example `make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_B`. An omitted workspace defaults to `./workspace`. For multi, name the existing source in the conversation; changing only `multi.global.policy.root` does not create another project. Web **Projects** supports both single and multi with the same layout. Single projects do not receive a `task-*` wrapper. See [Project Workspaces](15_workspaces.md).

### Why does startup report an active controller or a project identity conflict?

The same project cannot run two single/Global controllers. Stop its existing CLI/Web execution before resuming, or select a different workspace. Keep the declared mode and single DUT when reopening. Do not delete locks or edit project identity files to bypass the error.

### UCAgent exited midway, how to recover?

Confirm that the old UCAgent and any external Code Agent have exited. Restart with the same workspace, DUT, workflow, and configuration. If you used `--output`, pass the same value again. Enter `task_status` to check the restored stage, then enter `loop` or let the external Agent resume. See [Recovery Principles](02_assit.md#8-recovery-principles) for details.

### How do I run long verification tasks?

Use a configured CLI backend and follow [Global Agent](13_global_agent.md) to launch, log, and continue tasks. Use [Web Master](07_web_master.md) for remote management. Closing the browser does not stop managed tasks, but Global's `/quit` stops child processes. For your own client, follow the [custom CLI backend example](https://github.com/XS-MLVP/UCAgent/blob/main/examples/CustomBackend/README.md) and verify session resumption and MCP configuration.

### What to do if a Check fails?

Read the Checker's `error_code`, `next_action`, and any artifact location in `failure_summary`. If there is no structured summary, inspect the raw Checker result. To request full output, run the check again:

```text
tool_invoke Check {"stage_args":{"full_output":true}}
```

If active work causes `busy`, cancel the relevant operation with `Ctrl+C` or the [HTTP operation API](10_runtime_control.md#4-http-queries-and-control) and wait for it to end. After fixing the issue, run the tests and `Check`, record the stage journal, then run `Complete`. For any required human review, follow [Human-in-the-Loop Verification](02_assit.md).

### Why is `config.yaml` not found at startup?

Pip installation does not necessarily include a project `config.yaml`. Without `--config`, UCAgent looks for `config.yaml` in the launch directory and its other default search paths, then uses the other configuration layers if the file is absent. An explicitly named file must exist. You can:

- Create `<workspace>/config.yaml` and pass `--config <workspace>/config.yaml`, or put project settings in `<workspace>/.ucagent/setting.yaml`;
- Use the configuration and Makefile from the source repository;
- Put automatically loaded workspace settings in `<workspace>/.ucagent/setting.yaml`.

### Why is `--no-write` not taking effect?

UCAgent resolves `--no-write` paths from the launch directory and requires targets to be inside the workspace. A non-glob path must already exist. To protect future paths that match a pattern, quote the glob so UCAgent receives it. At startup this option restricts tool writes and applies filesystem read-only protection to matching existing files; normal shutdown restores their original modes.

## Tools and Terminology

### How to choose text file tools?

The current text file tools are:

- `EditTextFile`: Create, overwrite, or append to a complete text file;
- `ReplaceStringInFile`: Replace a unique segment of text in an existing file;
- `DeleteTextLines`: Delete multiple complete line blocks at once.

First use `ReadTextFile` to get the current content. For concurrent protection, set `include_sha256=true` and pass the resulting hash to the editing tool as `expected_sha256`.

### How to distinguish between CK, TC, and Bug?

CK stands for a functional checkpoint and TC for a test case. In `toffee-ut:ut`, checkpoints are in the design specification's `checkpoints`. Follow the workspace's `guide_doc/ut_results.md` to preserve the exact pytest node ID, its run, and CASE evidence for each failing node. Classify infrastructure failures as verification issues, fix them, and rerun. A DUT defect requires a confirmed independent requirement and waveform evidence from the same run.

### How to troubleshoot MCP connection failures?

If no model call started or a task stopped, first use [Runtime Troubleshooting](14_troubleshooting.md) to distinguish configuration preflight, backend execution, and business acceptance failures rather than assuming a network disconnection.

Check the following settings when connecting a client manually.

1. Use `mcp_server_status` to verify that the listener is ready. For workflows that need file tools, such as `toffee-ut:ut`, use `--mcp-server`. See [MCP Integration](../01_start/03_mcp_mode.md) for tool requirements.
2. Use `http://<host>:<port>/mcp` with the actual listening port. It may differ from the launch example when using `--mcp-server-port -1` or when the default port is occupied.
3. For remote clients, check the bind address (`--mcp-server-host`), firewall, and access permissions.

Built-in CLI backends start a private MCP endpoint for the session. If endpoint setup or client configuration validation fails, check the backend error for that session.

### How do I customize stages or tools?

See [Workflow Configuration](../03_develop/03_workflow.md) for stages, [Custom Tools](../03_develop/05_customize.md) for new tools, and the [Tool Reference](../03_develop/06_tool_list.md) for available capabilities. Use [Application and Plugin Development](../03_develop/09_plugins.md) to package independently distributed extensions.
