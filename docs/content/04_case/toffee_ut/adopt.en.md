
# Take over an existing project · adopt

Use `toffee-ut:adopt` when you inherit a [Toffee project](project.md) and need to sort out which existing tests can be reused versus rerun. It produces a handoff report for human sign-off. If the task goal and stage list are already clear, [scope ut directly](ut.md#scope).

## 1. Preserve progress

This workflow runs in the numbered directory of a prepared Single UT task. Stop the previous instance first, and replace `/abs/workspace/task-1@MyDUT@toffee-ut@ut`, `MyDUT`, and `ut_project` with your task directory, DUT name, and project directory. Full `ut` and `adopt` default to the same progress file, `.ucagent/ucagent_info.json`, and cannot resume each other's state—switching directly over saved `ut` progress raises `Workspace progress belongs to`. Pick an unused filename such as `adopt.json` for the initial handoff.

## 2. Inventory the existing workspace

```bash
ucagent resume --path /abs/workspace/task-1@MyDUT@toffee-ut@ut --dut MyDUT --output ut_project \
  --app toffee-ut:adopt --override vmanager.progress_file=adopt.json \
  --single --backend opencode --ui tui --loop
```

To resume this handoff, rerun the CLI command with the same `--override`. Web does not restore arbitrary CLI overrides. You can put `vmanager.progress_file` in a dedicated adoption configuration and pass it with `--config`.

State your goal, acceptance criteria, and out-of-scope boundaries to the agent. For example: “Investigate missing monitor samples in the same cycle. List affected tests and propose revalidation. Leave code alone for now.”

## 3. Confirm the handoff

Review `ut_project/docs/reviews/MyDUT-adoption.md` for relevant assets, dependencies, `selected_stages`, and `revalidation` suggestions. Resolve any open questions before [human review](../../02_usage/02_assit.md). At this point you are signing off on a plan—no build or tests have run yet.

Stop the adoption instance and drop `vmanager.progress_file=adopt.json` when switching back to `ut`:

- **Run the agreed stages**: Put the agreed `ut_task` and `ut_task_stages` in your config and [start the scoped task](ut.md#scope). It saves progress independently and resumes with that same config.
- **Resume the full task**: Restart `ut` with its original workspace and config (omitting the adoption config). Because the two progress files were kept separate, the full run picks up where it left off.

Resume the same numbered task. Its runtime snapshot selects the progress file for this workflow.
