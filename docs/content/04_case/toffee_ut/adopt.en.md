
# Take over an existing project · adopt

Use `toffee-ut:adopt` when you inherit a [Toffee project](project.md) and need to sort out which existing tests can be reused versus rerun. It produces a handoff report for human sign-off. If the task goal and stage list are already clear, [scope ut directly](ut.md#scope).

## 1. Preserve progress

Stop the previous instance first, and replace `/abs/workspace`, `MyDUT`, and `ut_project` with your existing single-task workspace, DUT name, and project directory. Full `ut` and `adopt` default to the same progress file, `.ucagent/ucagent_info.json`, and cannot resume each other's state—switching directly over saved `ut` progress raises `Workspace progress belongs to`. Pick an unused filename such as `adopt.json` for the initial handoff.

## 2. Inventory the existing workspace

```bash
ucagent /abs/workspace MyDUT --output ut_project \
  --application toffee-ut:adopt --override vmanager.progress_file=adopt.json \
  --agent-mode single --backend opencode --tui --loop
```

To resume the handoff, rerun the same command with the same `--override`. Keep in mind that Web Projects does not restore CLI overrides automatically when reopening a single project—if you plan to reopen from the web UI, put `vmanager.progress_file` in a dedicated adoption config file and pass `--config`.

State your goal, acceptance criteria, and out-of-scope boundaries to the agent. For example: “Investigate missing monitor samples in the same cycle. List affected tests and propose revalidation. Leave code alone for now.”

## 3. Confirm the handoff

Review `ut_project/docs/reviews/MyDUT-adoption.md` for relevant assets, dependencies, `selected_stages`, and `revalidation` suggestions. Resolve any open questions before [human review](../../02_usage/02_assit.md). At this point you are signing off on a plan—no build or tests have run yet.

Stop the adoption instance and drop `vmanager.progress_file=adopt.json` when switching back to `ut`:

- **Run the agreed stages**: Put the agreed `ut_task` and `ut_task_stages` in your config and [start the scoped task](ut.md#scope). It saves progress independently and resumes with that same config.
- **Resume the full task**: Restart `ut` with its original workspace and config (omitting the adoption config). Because the two progress files were kept separate, the full run picks up where it left off.

Do not pass `--no-history` when resuming—it skips loading prior progress while still overwriting new progress.
