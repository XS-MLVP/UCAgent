
# FAQ

## Models and Configuration

### How to switch models?

Check `--backend` in your launch command. Select the model where the connection is made:

- **OpenCode (quick start):** Use `/models` in OpenCode and confirm that you receive a reply. To pin the model for your next launch, [set the full model ID](../01_start/03_mcp_mode.md#32-using-the-command-line-backend) in the launch terminal.
- **Direct API access with LangChain:** [Configure the model API](01_direct.md#1-configure-the-model) with `OPENAI_MODEL`, `OPENAI_API_BASE` and `OPENAI_API_KEY`, or select a project configuration with `--config <path>`.
- **Manually connected MCP client:** Select the model in the environment that runs that client.

### How to use `--no-embed-tools`?

Basic file operations need no embedding model. Single mode disables embedding and retrieval tools by default, as do `--no-embed-tools` and `--no-embed-tools true`. To use semantic search, [configure an embedding model](01_direct.md#1-configure-the-model) and append `--no-embed-tools false` to the launch command.

## Execution and Recovery

### How do I run independent projects?

Give each project its own [workspace](15_workspaces.md). For example, if the first Global uses `./workspace`, run `ucagent global workspace_B --backend opencode --tui` in another terminal. You can pause and resume the projects independently. See [concurrent execution](../04_case/01_multirun.md) for other options.

### Why do I see an active controller or workspace identity conflict?

One Global can run per management root, alongside multiple tasks. Each task directory permits one active executor. Connect to the running task or stop it before resuming. Keep the original mode and DUT. Leave lock and identity files intact.

### UCAgent exited midway, how to recover?

First check whether only the interface closed or the task process also exited. If it is still running, return to the existing session.

- **Global:** Open the original workspace and use `/agents` to check the task ID and process state. Use `/continue task-1` for a Single or live Super and `/resume task-1` for an exited Super. To repeat completed Super work, [select a starting stage](00_lifecycle.md#super-resume). If the task needs review or more budget, [resolve the pause first](11_multi_agent.md#issue-categories-pausing-and-recovery).
- **Single:** Confirm that the previous process and any external client have stopped, then reuse the original workspace, target name, workflow, configuration, `--backend`, and `--output`. To inspect progress before resuming, launch with `--tui` or `--human` and omit `--loop`. Verify the restored stage with `task_status`, then enter `loop` or let the external client continue. See [Recovery principles](02_assit.md#8-recovery-principles).

### Will a long task continue if I close the interface?

Closing a [Web Master](07_web_master.md) tab, leaving a task TUI or entering `/quit` on Global home leaves submitted tasks running. Reconnect with `ucagent attach <task-directory>`. To end an execution, select the task in Tasks and click **Stop**. See [Viewing from another terminal](13_global_agent.md#viewing-from-another-terminal).

### What to do if a Check fails?

In Global, open the task, inspect the failed stage and follow [multi-agent recovery](11_multi_agent.md#issue-categories-pausing-and-recovery). The commands below apply to the **single-mode Console**.

Read `error_code`, `next_action` and the file location in `failure_summary`. If there is no structured summary, inspect the raw Checker result. To request full output, run the check again:

```text
tool_invoke Check {"stage_args":{"full_output":true}}
```

If you get `busy`, wait for the operation to finish. To cancel it, use `Ctrl+C` or the [HTTP operation API](10_runtime_control.md#4-http-queries-and-control). After fixing the issue, rerun affected steps, call `Check`, record the stage journal and call `Complete`. See [Human intervention and stage review](02_assit.md) for approvals.

### Why is `config.yaml` not found at startup?

A pip installation does not necessarily ship a project `config.yaml`. When `--config` is omitted, UCAgent searches the launch directory and default search paths for `config.yaml`, falling back to other configuration layers if none is found (an explicitly specified `--config` path must exist). You can:

- Create `<workspace>/config.yaml` and pass `--config <workspace>/config.yaml`;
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

### What do CK, TC and Bug mean in a ToffeeUT report?

A checkpoint (CK) specifies behavior to check. A test case (TC) exercises it. When a test fails, first rule out errors in the test environment and expected result, then compare the evidence from that run with the requirements to determine whether there is a design bug. See [ToffeeUT results and deliverables](../01_start/06_summary.md).

### How to troubleshoot MCP connection failures?

If no model call started or the task has already stopped, first check [Runtime Troubleshooting](14_troubleshooting.md) to distinguish configuration preflight, backend execution, and acceptance failures before assuming a network drop.

Check the following settings when connecting a client manually.

1. Use `mcp_server_status` to verify that the listener is ready. For workflows that need file tools, such as `toffee-ut:ut`, use `--mcp-server`. See [MCP Integration](../01_start/03_mcp_mode.md) for tool requirements.
2. Use `http://<host>:<port>/mcp` with the actual listening port. It may differ from the launch example when using `--mcp-server-port -1` or when the default port is occupied.
3. For remote clients, check the bind address (`--mcp-server-host`), firewall, and access permissions.

Built-in CLI backends start a private MCP endpoint for the session. If endpoint setup or client configuration validation fails, check the backend error for that session.

### How do I customize stages or tools?

See [Workflow Configuration](../03_develop/03_workflow.md) for stages, [Custom Tools](../03_develop/05_customize.md) for new tools, and the [Tool Reference](../03_develop/06_tool_list.md) for available capabilities. Use [Application and Plugin Development](../03_develop/09_plugins.md) to package independently distributed extensions.
