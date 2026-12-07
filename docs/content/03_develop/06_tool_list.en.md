
# Tool List

This page lists the primary tools by purpose. The actually available tools are determined by the workflow, plugin, skill switch, and tool filter configuration; names and parameters are subject to the schema of this run. Use `tool_list` in the console to view current tools; see [Customize Tools](05_customize.md) for custom implementations.

## Phases and Verification

The following stage tools apply to single mode. Multi Subs do not expose `Complete`, and Global/Super do not directly use this business tool set. See the [role tool matrix](../02_usage/11_multi_agent.md#role-tool-matrix) for the callers and ordering of `Check`, `CompleteSubStage`, and `SubmitTaskResult`.

| Tool | Purpose |
| --- | --- |
| `RoleInfo` | Retrieve role, system task, and constraints |
| `Status` / `CurrentTips` / `Detail` | View phase status, current task tips, and detailed information |
| `Check` | Check current phase; batch phases can advance to the next batch upon passing |
| `Complete` | Execute final checks and applicable gates; advance phase upon success |
| `GoToStage` | Return to a previously reached phase |
| `KillCheck` | Abort an ongoing check |
| `StageJournal` / `AllStageJournal` / `SetCurrentStageJournal` | Read or record phase logs |
| `StageDiff` / `StageCommit` | View or record phase artifact changes |
| `HumanHelp` | Request human assistance |
| `Exit` | Request exit according to current task rules |

`Check` and `Complete` are not success declarations: they read the current artifacts and execute the Checker. The `stage_args` parameter in arguments is used for additional inputs supported by the current Checker; `full_output: true` can request the raw check result. See [Workflow Configuration](03_workflow.md) for verification rules.

## Files and Text

All paths should be relative to the current workspace. Writes are subject to UCAgent's writable directory and no-write configuration constraints.

| Tool | Purpose and Key Parameters |
| --- | --- |
| `ReadTextFile` | Read text using `path`, `start` (1-based), and `count`. Continue with `next_start`; set `include_total_lines=true` for an exact total. Also records reference and skill reads |
| `ReadBinFile` | Read byte range of binary files |
| `PathList` | List directory structure by depth |
| `FindFiles` | Find files by filename pattern |
| `SearchText` | Search text or regex, with optional file, hit count, and context range limits |
| `EditTextFile` | Create or overwrite full text; supports `append` and `expected_sha256` for concurrent modification checks |
| `ReplaceStringInFile` | Precisely replace unique non-empty text; supports `line_blocks` limit, SHA-256, and `dry_run` |
| `DeleteTextLines` | Delete single lines or closed intervals by physical line number from pre-deletion snapshot; supports SHA-256 |
| `CopyFile` / `MoveFile` | Copy or move files, with option to specify overwrite behavior |
| `DeleteFile` | Delete file; path and confirmation parameters provided by schema |
| `CreateDirectory` | Create directory |
| `GetFileInfo` | Inspect file size, modification time, and other metadata. Set `include_line_count=true` or `include_sha256=true` to request a text line count or hash |

Example for `DeleteTextLines.line_blocks`: `[1, [10, 20]]` deletes line 1 and lines 10–20; `[10, 20]` deletes only two single lines. All ranges reference the original file; any out-of-bounds access will reject the entire operation. For `ReplaceStringInFile`, search blocks use nested closed intervals, e.g., `[[10, 20]]`, requiring uniqueness across all specified blocks.

For concurrent edit protection, request the current SHA-256 with `ReadTextFile(include_sha256=true)` and pass it as `expected_sha256` to the editing tool. Re-read and redo the edit if a conflict occurs.

## Testing, Commands, and Workspace

| Tool | Purpose |
| --- | --- |
| `RunPyTest` | Run Python tests, providing pytest parameters and timeout, and select stdout/stderr return |
| `RunTestCases` | Run a set of test cases supported by the phase |
| `RunBashCommand` | Execute Bash commands in the workspace; ignored by default in tool filter configuration |
| `WorkDiff` / `WorkCommit` | View Git workspace differences or commit allowed files; ignored by default |

Do not register test infrastructure errors as DUT bugs. Failed test cases that truly expose DUT defects should retain assertions and record evidence according to the current workflow.

The `timeout` input for `RunPyTest` defaults to 15 seconds; UCAgent also sets the tool-level `call_time_out`, defaulting to 300 seconds. Long tasks must consider both tool and client timeouts; specific behavior follows actual call configuration.

## Waveform Evidence

| Tool | Purpose |
| --- | --- |
| `WaveInfo` | Find test waveforms, analyze signals and clock alignment, and generate verifiable evidence receipts |
| `ApplyWaveInfoEvidence` | Update central waveform records in bug documents using verified receipts |
| `ReviewWaveInfoEvidenceBatch` | Prepare a batch of waveform contexts for review and atomically apply results after full audit |

Waveform tools require a reader backend for the selected format and real test data, rather than one universal library. Exploratory queries cannot replace complete evidence; parameters, TC nodes, and bug document formats follow the current tool schema and runtime `guide_doc/dut_bug_analysis.md`.

By default, analysis files are selected in FST, VCD, FSDB, USDB order; `runtime_options.waveform_analysis_format_priority` can be configured. FSDB runtime dependencies, browser limitations, and readers for other formats are documented in [Waveform Analysis Formats and Extensions](10_waveform_analysis.md).

## Skills, Planning, and Retrieval

| Tool | Purpose |
| --- | --- |
| `ListSkill` / `RunSkillScript` / `SetSkillUsage` | List skills, execute scripts, and register current phase skill evidence; see [Skills](../02_usage/08_skill.md) |
| `CreateToDo` | Create or overwrite a plan, requiring 2–20 steps |
| `CompleteToDoSteps` / `UndoToDoSteps` | Complete or undo steps by index starting from 1 |
| `ResetToDo` / `GetToDoSummary` / `ToDoState` | Clear plan, read summary, or get status |
| `SemanticSearchInGuideDoc` | Perform semantic search on running guides and project reference materials |
| `MemoryPut` / `MemoryGet` | Write or retrieve memory by scope |

ToDo tools require corresponding options to be enabled. Retrieval and memory tools depend on embedded models; currently disabled by default in CLI, can be enabled with `--no-embed-tools false`. Planning, memory, and skill usage cannot replace Checker verification.

## Assembly and MCP Scope

In single mode, `--mcp-server-no-file-tools` omits the file operation tool group, retaining basic `ReadTextFile`, stage tools, and registered extension tools. Startup also depends on workflow-required tools; see [MCP Integration](../01_start/03_mcp_mode.md). This option does not prohibit all file writes: external clients and custom tools must each comply with workspace permissions. Multi endpoints expose role-specific tools rather than this single-mode inventory.

The default `tools.ignore_tools` configuration includes `RunBashCommand`, `WorkDiff`, and `WorkCommit`. Filter rules are jointly determined by `tools.ignore_tools` and `tools.selected_tools`; adjustments should be confirmed via `tool_list` and MCP tool discovery results. CLI options are documented in [Parameter Description](../02_usage/03_option.md).
