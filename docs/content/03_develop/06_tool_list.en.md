
# Tool List

This page lists the main tools by purpose. Availability depends on the selected workflow, plugins, skill settings, and tool filters. Use the console's `tool_list` to see the current tools and their schemas. See [Customizing Tools](05_customize.md) for extension development.

## Stages and Acceptance

The table lists the main stage tools in single mode. Multi Subs do not expose `Complete`, and Global/Super do not directly use this business tool set. See the [role tool matrix](../02_usage/11_multi_agent.md#role-tool-matrix) for the callers and ordering of `Check`, `CompleteSubStage`, and `SubmitTaskResult`.

| Tool | Purpose |
| --- | --- |
| `RoleInfo` | Retrieve role, system task, and constraints |
| `Status` / `CurrentTips` / `Detail` | View stage status, current task guidance, and details |
| `Check` | Check the current stage, advancing the batch when applicable |
| `Complete` | Run final checks and applicable gates; advance the stage on success |
| `GoToStage` | Switch to a reached, unskipped stage |
| `KillCheck` / `StdCheck` | Stop a process tracked by a Checker, or inspect its stdout and stderr |
| `StageJournal` / `AllStageJournal` / `SetCurrentStageJournal` | Read or record stage journals |
| `StageWork` | Track and review independent stage work; enabled by `single.direct.autonomous_stage_work` |
| `Exit` | Request exit according to current task rules |

`StageDiff` and `StageCommit` are available to the optional pass-review Agent. Operators can use the console commands `stage_diff` and `stage_commit` to view or record stage history. `HumanHelp` can be added as an extension; it is absent from the default stage tool set.

`Check` and `Complete` validate the current artifacts. Pass additional inputs supported by the current Checker in `stage_args`; for example, `{"stage_args": {"full_output": true}}` requests the full check result. A `progress_summary` for a passing batch directs you to the next batch while the stage remains incomplete. See [Workflow Configuration](03_workflow.md) for acceptance rules.

## Files and Text

All paths should be relative to the current workspace. Writes are subject to UCAgent's writable directory and no-write configuration constraints.

| Tool | Purpose and Key Parameters |
| --- | --- |
| `ReadTextFile` | Read text using `path`, `start` (1-based), and `count`. Continue at the indicated line or use `structured_output=true` for `next_start`. Set `include_total_lines=true` for an exact total. Successful calls record reference and skill reads |
| `ReadBinFile` | Read a byte range in a binary file; implemented but not registered in the default file tool set |
| `PathList` | List directory structure by depth |
| `FindFiles` | Find files by filename pattern |
| `SearchText` | Search text or regex, with optional file, hit count, and context range limits |
| `EditTextFile` | Create or overwrite full text; supports `append` and `expected_sha256` for concurrent modification checks |
| `ReplaceStringInFile` | Precisely replace unique non-empty text; supports `line_blocks` limit, SHA-256, and `dry_run` |
| `DeleteTextLines` | Delete single lines or closed intervals by physical line number from pre-deletion snapshot; supports SHA-256 |
| `CopyFile` / `MoveFile` | Copy or move files, with option to specify overwrite behavior |
| `DeleteFile` | Delete a file by `path`, optionally checking `expected_sha256`. Use `is_dir=true` for directories and also `recursive=true` for nonempty ones |
| `CreateDirectory` | Create directory |
| `GetFileInfo` | Inspect file size, modification time, and other metadata. Set `include_line_count=true` or `include_sha256=true` to request a text line count or hash |

Example for `DeleteTextLines.line_blocks`: `[1, [10, 20]]` deletes line 1 and lines 10–20; `[10, 20]` deletes only two single lines. All ranges reference the original file; any out-of-bounds access will reject the entire operation. For `ReplaceStringInFile`, search blocks use nested closed intervals, e.g., `[[10, 20]]`, requiring uniqueness across all specified blocks.

For concurrent edit protection, request the current SHA-256 with `ReadTextFile(include_sha256=true)` and pass it as `expected_sha256` to the editing tool. Re-read and redo the edit if a conflict occurs.

## Unit Testing, Commands, and Workspace

| Tool | Purpose |
| --- | --- |
| `UTProject` / `BuildToffeeDUT` | ToffeeUT tools for inspecting or initializing a project and building a native DUT with Picker |
| `RunToffee` | Stage manager tool declared by the ToffeeUT workflow. Obtain or reuse a full result, or run targeted pytest cases. Returns case outcomes and report paths |
| `CoverageInfo` | Inspect coverage and misses from applicable validated runs |
| `UTBatchWrite` | Preview and apply batch updates to ToffeeUT's structured specifications and review entries; run `Check` after writing |
| `RunBashCommand` | Execute Bash commands in the workspace; ignored by default in tool filter configuration |
| `WorkDiff` / `WorkCommit` | View Git workspace differences or commit changes with supported file extensions. The default tool filter excludes both, and `WorkCommit` is itself disabled by default |

Do not register test infrastructure errors as DUT bugs. Failed test cases that truly expose DUT defects should retain assertions and record evidence according to the current workflow.

For supported simulators and result artifacts, see [Unit Testing: Simulators and Run Results](../02_usage/15_simulators.md).

## Waveform Evidence

| Tool | Purpose |
| --- | --- |
| `WaveInfo` | Inspect the signal catalog and bounded time windows for an exact pytest node ID |
| `ReviewUTCase` | Manage reproduction, evidence, and authorized candidate fixes for registered CASEs in `toffee-ut:review`, `toffee-ut:fix`, or a unit testing run with case follow-up enabled |

See [Waveform Inspection and Viewers](10_waveform_analysis.md) for formats, query parameters, and browser viewing.

## Skills, Planning, and Retrieval

| Tool | Purpose |
| --- | --- |
| `ListSkill` / `RunSkillScript` / `SetSkillUsage` | List skills, execute scripts, and record skill evidence for the current stage; see [Skills](../02_usage/08_skill.md) |
| `CreateToDo` | Create or overwrite a plan, requiring 2–20 steps |
| `CompleteToDoSteps` / `UndoToDoSteps` | Complete or undo steps by index starting from 1 |
| `ResetToDo` / `GetToDoSummary` / `ToDoState` | Clear plan, read summary, or get status |
| `SemanticSearchInGuideDoc` | Search indexed runtime guidance under the workspace's `guide_doc/` |
| `MemoryPut` / `MemoryGet` | Write or retrieve memory by scope |

Use `--use-todo-tools` to enable ToDo tools for the Agent. The standard single-mode MCP inventory does not include them. Search and memory tools require an embedding model and are disabled by default on the CLI; use `--no-embed-tools false` to enable them. Planning, memory, and skill usage cannot replace Checker validation.

## Assembly and MCP Scope

In single mode, `--mcp-server-no-file-tools` omits the file operation tool group, retaining basic `ReadTextFile`, stage tools, and registered extension tools. Startup also depends on workflow-required tools; see [MCP Integration](../01_start/03_mcp_mode.md). This option does not prohibit all file writes: external clients and custom tools must each comply with workspace permissions. Multi endpoints expose role-specific tools rather than this single-mode inventory.

The default `tools.ignore_tools` configuration includes `RunBashCommand`, `WorkDiff`, and `WorkCommit`. Filter rules are jointly determined by `tools.ignore_tools` and `tools.selected_tools`; adjustments should be confirmed via `tool_list` and MCP tool discovery results. CLI options are documented in [Parameter Description](../02_usage/03_option.md).
