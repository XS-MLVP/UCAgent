
# Terminal user interface (TUI)

Use the terminal UI to monitor progress, read model and tool messages and enter commands. Pass `--ui tui` at launch or enter `tui` in the ordinary Console.

## Identify your screen

- **Agents tree:** You are in the Global orchestration interface. Talk to [Global](13_global_agent.md) or select an existing task to inspect progress.
- **Mission and Console** show execution details. A directly opened Single or Super is the root of its own TUI.

| Entry | Return path |
|---|---|
| Select a Sub directly in Global or through its Super | Sub → parent Super → Global → Global Console |
| Select a Sub in a direct Super or use `ucagent attach TASK --sub ID` | Sub → parent Super → Super Console |
| Select a Single in Global | Single → Global → Global Console |
| Open a Single directly | Single → Single Console |

The same Sub has the same title, layout, help and input behavior across entry points. Guidance goes through its Super and targets the selected attempt. Historical attempts are read-only.

Use `ucagent attach --path workspace/task-1@Adder@toffee-ut@ut` or `ucagent attach task-1 --root workspace` for either Single or Super. Run `ucagent attach --path workspace` for Global. Each terminal has its own working directory, draft, foreground operation and scroll position. Detaching leaves the task running. Select a saved execution with `--execution CLIENT_ID`. See [Global Agent](13_global_agent.md).

To inspect a particular Sub attempt, run `ucagent attach task-1 --root workspace --sub stage-001-prepare-sub-001 --execution CLIENT_ID --attempt 2`. Substitute the recorded task, Sub and execution IDs. Attempt numbers start at 1 and require both `--sub` and `--execution`. Missing history produces an error instead of selecting another attempt.

## Interface Components

**Mission** on the left shows the current stage. **Message** on the right displays model and tool messages. **Console** at the bottom accepts commands and displays their output. The screenshot shows a manual input check before starting automatic verification with the OpenCode backend.

![Single-task TUI showing the inventory stage in Mission and Adder RTL and specification paths in Console](../01_start/single-adder.png)

To reproduce this view, [prepare the DUT inputs](../01_start/02_normal_mode.md#21-prepare-the-dut) and start a new task from the project directory.

```bash
ucagent run Adder --app toffee-ut --single --backend opencode --ui tui
```

Enter `tool_invoke UTProject {"action":"inspect"}` and check for `Adder/Adder.v` and `Adder/README.md`. Enter `loop` to start verification. For a running task, attach to it or open it from the Global **Agents** tree.

- Mission Panel (Left)

  - Stage list: Displays the index, title, stage skills (when enabled), failure count, and duration. Color meanings:
    - Green: Unskipped stages before the current index; use `task_status` to check actual completion.
    - Red: Current stage.
    - Yellow: Skipped stages, marked `skipped`.
  - Changed Files: Recently modified files in the output directory. More recent files are displayed in green.
  - Tools Call: Tool invocation status and counts. Busy tools are highlighted in yellow (e.g., SqThink(2)).
  - Daemon Commands: Background operations in this session, with their start times and elapsed durations.
  - Status: Agent statistics such as model, runtime, and context.

- Message Panel (Right)

  - Live message stream with model replies, reasoning summaries exposed by the backend, tool calls, and system prompts. Reasoning text exposed by CLI backends starts with `[Thinking]`.
  - Cyan `PROGRESS` means the current batch passed and the next one is ready. Red `FAIL` indicates an unmet check. Green `PASS` indicates a successful check.
  - Supports focus and scroll control. The panel title stays `Message` even after older entries are trimmed; queue overflow and long-line truncation keep an inline omission notice.

- Console (Bottom)
  - Output: Area for command and system output, supporting paginated viewing. Its title stays `Console` after older entries are trimmed.
  - Input: Command line (default prompt `(UnityChip)`) with history and completion. A spinner and command names show active foreground work.
  - The status bar below the Console summarizes runtime, model, backend, speed, and idle time.

ToffeeUT stage titles show the latest verified counts. For example, `[场景: 86 | 矩阵: 156]` means 86 scenarios and 156 matrix cells. During test implementation, `[场景: 43/86 | 本批: 3/10]` means 43 of 86 active scenarios have execution and required comparison evidence, including 3 of the 10 in the current batch. Verified failures count toward progress. See the full run’s PASS and FAIL counts for outcomes. Batch progress initializes on stage entry and updates on `Check` and `Complete`.

The Single task TUI refreshes stage durations every second. Super/Sub pages advance an active stage timer from the latest snapshot while waiting for remote updates and stop estimating once disconnected. Completed stage durations stay fixed, and polling the stage list does not read artifact history.

To keep the UI responsive, messages and console output are rendered in slices with bounded buffers:

- **Refresh cadence**: Messages render every 0.1 seconds in slices of up to 8,192 characters and 128 newlines; remaining text continues on subsequent ticks.
- **Message buffer**: Keeps up to 1,000 completed lines and 65,536 characters; each line (including an unfinished line) keeps up to its last 4,096 characters.
- **Console buffer**: Replay keeps up to 1,000 segments and 65,536 characters, with up to 1,000 rendered lines; a single direct append displays up to its final 8,192 characters and 128 lines.
- **Pending queue**: Buffers up to 262,144 characters and 4,000 chunks; on overflow, it keeps recent text and inserts an omission notice.

CLI task inputs use the same concise display previews as LangChain while still sending the full context to the model. JSON entered by the user or read from a file is shown verbatim.

These bounds apply only to UI rendering and scrollback—model context, Check/Complete evidence, and raw operation results remain intact. For results larger than 64 KiB, notifications include a retrieval hint; if the CMD API is enabled on that instance, fetch the full payload from `GET /api/operations/{operation_id}`. The launcher sets up local control for managed tasks. Set `--cmd-api` at launch to choose a browser address as described in [Runtime Control](10_runtime_control.md).

Large outputs arrive in batches and scrollback is finite. Whether earlier output can be recovered from disk depends on runtime log archival; see [troubleshooting](14_troubleshooting.md#responsiveness-and-memory) for test log locations.

## Operations and Shortcuts

**Global Operations**

- Press Enter to run a command in a Single or Super task. `loop [instruction]` starts or continues the model loop, `pause` requests a safe pause, and `stop` closes the instance.
- On a child page, press Esc, enter `back` or click **Back** to go up one level. `q`, `quit`, `exit` and Ctrl+Q also go up one level. At the root they return to Console, as does **Close TUI**.
- `Ctrl+C` cancels only this session's active foreground operation. The UI stays open when idle. Use `pause` to pause a task started from another terminal.
- Esc:
  - Closes the help panel if it is open.
  - Returns to the latest message when the Message panel has focus.
  - Dismiss completion or exit paging before going back. Esc stays on the root page.
- Tab: Focus the input or complete the command. Press repeatedly to browse candidates. Shift+Tab moves to the previous focusable widget.
- Shift+Left / Shift+Right: Select text when the input line has focus. With output focus, Shift+Right clears the display but does not delete log files.

**Panel Resizing**

- Ctrl+Left / Ctrl+Right: Decreases/increases the width of the left Mission panel.
- Ctrl+Up / Ctrl+Down: Increases/decreases the height of the bottom Console output area.
- Ctrl+H / Ctrl+J / Ctrl+K / Ctrl+L: Vim-style panel adjustment shortcuts, functionally equivalent to Ctrl+Left / Ctrl+Down / Ctrl+Up / Ctrl+Right (i.e., h=left j=down k=up l=right).

**Console Operations**

- Up / Down:
  - If Output is in paginated mode, scrolls the output;
  - Otherwise, used for command history navigation (places historical commands into the input line, which can be edited and executed with Enter).
- PageUp / PageDown: Pages through the Console Output.

Press PageDown to the end to resume following the latest output and keep your draft. See [Global Agent](13_global_agent.md) for Esc behavior on Super/Sub pages.

**Messages Panel Operations**

- Up / Down (when Messages panel is focused): Manually scrolls the message list.
- Esc (when Messages panel is focused): Exits manual scrolling and resumes automatic following of the latest messages.

**Themes and Help**

- Ctrl+T: Opens the theme selector dialog. Press Enter to confirm the selected theme, or Esc to cancel and restore the original theme.
- F1: Shows/hides the shortcut key help panel.

Closing the TUI of a live task opened with `--ui tui` or `ucagent attach` also returns to Console. Enter `tui` to reopen the task root or `q` to disconnect. Reconnect with `ucagent attach --path <task-directory>`. Empty TUI input never repeats the previous command. See [runtime control](10_runtime_control.md).

## Commands and Usage

- Commands: Type a command such as `loop`, `task_status`, `current_tips`, or `help`, then press Enter.
- Use `config_explain skill.enabled` in a task to see the current value and its source. It reads the resolved task configuration without reloading files.
- History Commands: Use Up / Down to select a historical command, then press Enter to execute.
- Clear output: Enter `clear` to clear Console Output while keeping the Message panel and log files.
- Background commands: Append `&` to run work in the background for this session; completion notices appear in Output. This does not increase model concurrency, and Ctrl+C still targets active foreground work only. On writable Single and Super pages, try `sleep 9 &`. A Sub page sends guidance to its Super and keeps the ampersand in the message.
- System commands: Run shell commands explicitly with `shell <command>`. Unknown commands fail with an error; Python expression evaluation is not supported.
- Active operations appear above the command input. `list_demo_cmds` lists configured example commands.

See [Runtime Control](10_runtime_control.md) for JSON arguments, service controls, operation queries, and instance shutdown.

### Message Configuration (messages_config)

With LangChain, use `messages_config` to view settings and `messages_config <key> <value>` to adjust compression for the current instance. LangChain compresses history when either enabled threshold is exceeded.

- `max_tokens`: Estimated context token limit; `0` disables this trigger.
- `max_keep_msgs`: Context message-count limit; `0` disables this trigger.
- `max_summary_tokens`: Maximum output tokens per summary; must be positive.
- `tail_keep_msgs`: Number of recent messages kept unchanged after compression. It cannot exceed `max_keep_msgs` when that limit is enabled.

```text
messages_config
messages_config max_keep_msgs 200
messages_config max_tokens 131072
```

`status` displays the message compression status using only three compact fields: `ProviderTokens` displays server-side cumulative tokens as `input/output/total`, `Context` displays estimated tokens and message count as `current value/threshold`, and `Compression` displays the reason for the most recent compression and the size before and after. If the server does not return usage, `ProviderTokens` displays `unavailable`; use `messages_config` to view detailed configuration.

Messages and Console Output follow the latest content by default. After scrolling manually, scroll to the end to resume following.

## Using with Web Master

TUI and Web complement each other well depending on your workflow:

1. Use the TUI for fast local debugging and fine-grained command control.
2. Use Web Master for multi-task monitoring, managed execution, and remote collaboration.

Recommended workflow:

1. Prepare inputs on the Launch page and start the selected workflow.
2. Use the **Tasks** page to track startup and logs.
3. Enter the Agent page to execute phase batch control and result review.
4. If the task already has a local Console or TUI, you can continue there. `--web-terminal` can run alongside a local terminal; use each task's own URL to distinguish browser sessions.

See the [Web Master Guide](07_web_master.md) for the controls available to managed tasks.
