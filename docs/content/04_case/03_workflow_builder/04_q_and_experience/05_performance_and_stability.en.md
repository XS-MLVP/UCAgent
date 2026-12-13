
# Performance, Context, and Stability Observations

## Is a 20-40 minute single-stage run normal?

Business complexity affects tool, Checker, and documentation generation times, but duration alone cannot determine normality. Effective long-running tasks continuously generate diverse tool invocations, file changes, or progressively shrink the failing set; ineffective long-running tasks typically repeatedly read the same large files, perform full checks, compress consecutively, or restate conclusions without state changes.

Recording the stage start time, the last five tool invocations, the target file mtime, failure count, and compression timestamp is more reliable than observing the TUI display.

## Continuous Context Compression

**Mechanism**: Compression only summarizes existing history. If compression triggers a task to immediately read large amounts of reports, contracts, docs, and source code, the new context will quickly exceed limits again, and the Agent may continuously build understanding without modification.

**Handling**: Work through evaluations by area and incremental updates by approved batch. Start with indexes and read only direct dependencies. Record verified evidence, current IDs, pending items, and the next action in the run report or stage record so work can resume after compression. Keep operational guidance short and link to detailed contracts.

**Prevention**: Limit single tool output, use line ranges and structured queries; do not interpret "fully understanding the process" as reading every file verbatim.

## `incomplete chunked read`

This exception indicates that the HTTP stream was closed by the peer before the complete response ended. It may involve the model service, proxy, network link, timeout, or connection stability under large requests. It is not a Python file write error directly caused by a business file being locked.

If the exception consistently occurs after reading a specific file, the file may simply be the last tool result of the next model request, not proving that the read action itself crashed. Compare request context size, whether it consistently occurs at the model node, whether short requests succeed, and different proxy paths and service logs. Editing too much content at once increases generation time and response body, which is a risk factor, but the stack trace alone cannot confirm it as the sole cause.

## `config.yaml` and `Makefile` appearing locked

Use `stat` to inspect the target file and its parent, and check whether another process is writing to the workspace. The parent `make run` guards permissions under `.ucagent/history`; parent `make run_inc` and `run_inc_cli` try to restore owner write permission to `workflow/` on entry and exit. Deployment replaces the file from a temporary sibling, so the directory still needs to be writable. Check the actual path and command error before diagnosing a permission failure.

## Browser profile lock warning

If you run separate browser validation, browser exit can remove a profile `lock` while cleanup is inspecting it, resulting in `ENOENT`. Confirm the test exit code, that the browser exited, and that the missing path is only the lock before cleaning that validation directory. Parent `make run_inc` and `run_inc_cli` clear the outer `tmp/ui_validation/`; do not start them while a validation run uses that path.

## Performance Optimization Principles

- Generate independent files in batches, performing a comprehensive check on the final run.
- Share specs and register files for serial writes; independent business tools can prepare in parallel.
- After failure, only re-run affected checks, then perform a full check before stage completion.
- Read summaries, indexes, and related source code without re-reading full text.
- Stop repeating commands when state shows no change, entering repair or blocking branches.

## How to Distinguish Network, Request Size, and Business Errors

Model stream exception stacks typically stop at `httpx/openai streaming`; business errors usually return structured results from Tools or Checkers; local file permission errors appear as specific `PermissionError` or replace failures. Record the exception occurrence node, the size of the last tool result before the request, and behavior after automatic retry.

Stable short requests repeatedly experiencing stream interruption within the same stage while carrying large documents indicate that context or response scale are high-probability factors, but proxy and service limits must still be compared. Failure persists after switching networks, which can only partially rule out link issues and cannot prove a single root cause.

## Context Budget Practices

Start with the reference files and indexes required by the current YAML. For each issue, read the relevant implementation and direct dependencies. Bound tool output, record evidence promptly, and retain IDs and next actions so work can resume after compression.

## Batch Check Strategy

Generate the documentation as a batch, run `make check_docs` once in the generated workflow, then complete the parent stage's document checks. Resolve failures with focused reruns before the full validation. Independent sources can be prepared in parallel; shared config and spec changes need serial updates.

## Performance Recording Table

Record at least: stage, start time, last change time, invocation count, failure count, compression count, target file count, and final return code. Compare these metrics across business scenarios to determine if new rules truly improve speed, rather than relying solely on subjective experience.
