
# Test a candidate RTL patch · fix

Use `toffee-ut:fix` to check whether a candidate RTL change eliminates a confirmed first mismatch. The original RTL and failure evidence remain untouched in the original project.

## 1. Check prerequisites

- An open CASE, an [accepted original reproduction](review.md), and a verifiable build recipe, with the reproduction pointing to the same RTL issue.
- Explicit authorization to try a patch on the selected CASE. If you only have the initial failure report, a mismatching reproduction, or uncertain attribution, return to `review` first.

## 2. Select and authorize the CASE

This workflow runs in the numbered directory of a prepared Single UT task. Stop the previous instance and fill in your single-task workspace, DUT name, project directory, and CASE ID (for a CASE from Global, [locate the task workspace](project.md#from-global) first). Automated patching requires UCAgent-managed [OpenCode](../../01_start/00_installation.md#3-configure-the-model-backend) or LangChain so edits remain scoped. The final `--override` grants permission to edit the isolated copy:

```bash
ucagent resume --path /abs/workspace/task-1@MyDUT@toffee-ut@ut --dut MyDUT --output ut_project \
  --app toffee-ut:fix \
  --override "runtime_options.ut_review_cases=['BUG-001-CASE-001']" \
  --override "runtime_options.ut_authorize_fix=True" \
  --single --backend opencode --embed-tools off --ui tui --loop
```

The agent uses `ReviewUTCase` to inspect the selection. If an `accepted_fix` already exists, it reuses that record; otherwise it edits the isolated candidate, rebuilds from the original recipe, and reruns the selected node using the original assertion and seed. Make sure any missing permissions or build inputs are resolved before starting.

## 3. Decide whether to regress

In the original CASE directory, compare `candidate.diff`, `fix.log`, and `fix.md` to verify which changes were actually compiled, whether the first mismatch disappeared, and whether any new mismatch appeared. If a build or run is interrupted, inspect the logs and keep unexecuted tests marked as unverified.

Remember that a targeted PASS covers only those retested nodes—this workflow neither merges patches nor closes bugs automatically. Once you decide to adopt the fix, [rebuild and run a full regression](ut.md#regression) on the target revision, covering both affected scenarios and previously passing tests.
