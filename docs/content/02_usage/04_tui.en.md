
# TUI

## TUI (Interface and Operations)

UCAgent includes a built-in terminal user interface (TUI) based on Textual, designed for local interactive observation of task progress, message streams, and console output, as well as for directly entering commands (such as starting loops, querying state, invoking tools, and controlling services).

Pass `--tui` when launching a prepared workspace, or enter `tui` in the ordinary Console. The sections below use the single-Agent UI. In multi mode, the Global home screen has a conversation and an Agent tree; see [Global Agent](13_global_agent.md) for Super/Sub navigation and local attachment.

### Interface Components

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
  - Supports focus and scroll control. The panel title stays `Message`, including after history eviction. Queue overflow and long-line truncation retain their in-text notices.

- Console (Bottom)
  - Output: Area for command and system output, supporting paginated viewing. Its title stays `Console` after history eviction.
  - Input: Command line (default prompt `(UnityChip)`) with history and completion. A spinner and command names show active foreground work.
  - The status bar below the Console summarizes runtime, model, backend, speed, and idle time.

The standalone TUI refreshes stage times every second. Super/Sub pages also advance an active stage clock from the latest snapshot while waiting for remote updates, and stop estimating when disconnected. Finished durations remain fixed. Stage-list polling does not read artifact history.

Messages are processed every 0.1 seconds in slices of at most 8,192 characters and 128 newlines; pending text continues on later ticks. The Message panel retains at most 1,000 completed logical lines and 65,536 characters; each line, including the unfinished line, keeps up to its last 4,096 characters. Console replay retains at most 1,000 segments and 65,536 characters, with up to 1,000 rendered lines; a direct append displays at most its final 8,192 characters and 128 lines. Pending display queues retain at most 262,144 characters and 4,000 chunks. Queue overflow keeps recent text and shows an in-text omission notice.

CLI task inputs use the same concise display previews as LangChain; the complete task context still goes to the model. JSON written by the user or read from a file remains literal task content.

These limits apply to display and replay. They do not truncate model context, Check/Complete evidence, or original operation results. Heavy output may appear in batches, and scrolling history is finite. Automatic notifications for operation results exceeding 64 KiB show a retrieval hint; `GET /api/operations/{operation_id}` returns the complete result. A complete disk copy of ordinary display text depends on runtime log archival; the UI does not promise to retain all output. See [troubleshooting](14_troubleshooting.md#responsiveness-and-memory) for test log locations.

### Operations and Shortcuts

**Global Operations**

- Enter: execute a registered command. `quit/exit/q` or Ctrl+Q only leaves TUI; tasks and services keep running. Use `shutdown` to close the instance.
- Ctrl+C: request cancellation of this session's foreground operation. Idle Ctrl+C leaves the UI open.
- Esc:
  - Closes the help panel if it is open.
  - Returns to the latest message when the Message panel has focus.
  - In a single task, clears the draft when the input line has focus, even while paging.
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

After leaving TUI, enter `tui` in the same Console to reopen the view. In ordinary Console, `q`, `quit`, and `exit` close the instance. Pressing Enter on an empty TUI input does not repeat the previous command.

### Commands and Usage

- Commands: Type a command such as `loop`, `task_status`, `current_tips`, or `help`, then press Enter.
- History Commands: Use Up / Down to select a historical command, then press Enter to execute.
- Clear output: Enter `clear` to clear Console Output while keeping the Message panel and log files.
- Background commands: append `&` to mark work as background for this session; completion appears in Output. This does not increase model concurrency, and Ctrl+C targets active foreground work only.
- Run a system command explicitly with `shell <command>`. Unknown commands are rejected; Python expression execution is unavailable.
- Active operations appear above the command input. `list_demo_cmds` lists configured example commands.

See [Runtime Control](10_runtime_control.md) for JSON arguments, service controls, operation queries, and instance shutdown.

#### Message Configuration (messages_config)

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

Messages and Console Output follow the latest content by default. After scrolling manually, scroll to the end to resume following. Check the focus before pressing Esc: it clears drafts when the input line has focus.

## Using with Web Master

TUI and Web are not mutually exclusive; it is recommended to combine them based on the scenario:

1. TUI is suitable for local quick debugging and fine-grained command input.
2. Web Master is suitable for cluster observation, hosted task operations, and remote collaboration.

Collaboration Recommendations:

1. Prepare inputs on the Launch page and start the selected workflow.
2. Use the Task page to track startup and logs.
3. Enter the Agent page to execute phase batch control and result review.
4. If the task already has a local Console or TUI, you can continue there. `--web-terminal` can run alongside a local terminal; use each task's own URL to distinguish browser sessions.

See the [Web Master Guide](07_web_master.md) for the controls available to managed tasks.
