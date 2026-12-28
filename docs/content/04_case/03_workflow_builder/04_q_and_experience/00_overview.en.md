# Q&A and Experience Summary

This section collects common issues seen when running Workflow Builder for real business builds, evaluations, and incremental updates, with concrete ways to verify each cause. Pick the category closest to your symptom, then follow its verification steps to gather evidence.

## Categories

| Document | Primary Issues |
| --- | --- |
| [Installation and Environment Issues](01_installation_and_environment.md) | UCAgent paths, virtual environments, proxies, dependencies, and local configuration |
| [Runtime and Stage Failures](02_runtime_and_stage_failures.md) | TUI, history, Checker, references, continuous retries, and stage hangs |
| [Evaluation, Approval, and Incremental Updates](03_evaluation_and_incremental_updates.md) | Report omissions, approvals, candidates, idle loops, deployment, and closure |
| [Console and Ports](04_console_and_ports.md) | Port conflicts, exits, filtering, editing, and version deletion |
| [Performance, Context, and Stability](05_performance_and_stability.md) | Long stages, continuous compression, streaming interruptions, and browser lock |
| [Workflow Design Quality](06_workflow_design_quality.md) | Formalism, design plans, tools/Checkers/docs, and path contracts |

## Troubleshooting Evidence Priority

1. Inputs, outputs, and exit codes of deterministic commands.
2. Complete Checker descriptions, arguments, and source branches.
3. Target file contents, hashes, timestamps, and structured reports.
4. TUI tool calls and model responses.
5. Hypotheses about network, model, or task complexity.

If you only have guesses from level 5, run a small isolating check to separate causes before rewriting workflow rules.

## Recording New Experiences

Include phenomenon, impact, possible causes, verification method, handling steps, and preventive measures in every new entry. Cite evidence for confirmed causes, and mark unverified correlations as "To Verify." Keep business-specific details in examples rather than turning them into universal rules.

## Standard Issue Recording Template

```markdown

## Issue Title

**Phenomenon**: Directly observable outputs, counts, and timestamps.
**Impact**: Blockage, erroneous artifacts, performance, or maintenance impact.
**Status**: Confirmed / High Probability / To Verify.
**Possible Causes**: Ranked by evidence strength.
**Verification Method**: Commands, files, fields, and expected differences.
**Handling Steps**: Begin with minimal, reversible actions.
**Preventive Measures**: Rules to modify, tests, or documentation.
```

Record the command and `cwd` with exit codes; record relative paths, `mtime`, or hashes with files; and record the active stage and retry count with TUI observations. Without that context, identical error messages across workspaces can mean completely different things.

## Severity and Public Experience

Triage startup failures, infinite loops, corrupted deployed files, and false completions first; unmet core requirements and broken tools next; and edge cases or ergonomics after that. Log single-run findings in that run's implementation plan first, and promote them to the shared FAQ—backed by a deterministic regression—once confirmed across another use case or traced to a general code defect.