# Console and Port Issues

## `Address already in use`

**Symptom**: `make eval-ui` reports that the default address, `127.0.0.1:8765`, is already in use.

**Cause**: The console or another process is already listening on that port, so the HTTP server cannot bind to it again.

**Verification**:

```bash
# Linux
ss -ltnp | grep ':8765'

# macOS
lsof -nP -iTCP:8765 -sTCP:LISTEN
```

On startup, the command probes `/api/meta` on the occupied port. If it belongs to the same workspace, it prints the running URL and exits so you can open it directly; if another workspace or process holds the port, pick a free port such as `make eval-ui WS=/path/to/workspace EVAL_UI_PORT=8766`.

## How to release the port after approval

Return to the terminal running `make ... eval-ui`, press `Ctrl+C`, and verify with `ss` or `lsof` that the port is free. If that terminal is gone, verify the PID's command line belongs to this console before sending a termination signal.

## Missing Plan or Report

The console reads from the Makefile's `WFB_WORKSPACE` (defaulting to `WS`). Look there for `wfgen/workflow_implementation_plan.md`, `wfgen/{requirements_manifest,input_example_manifest,workflow_build}.yaml`, `eval/incremental_report.json`, and `eval/applied_changes.json`—these outer workspace files sit outside Builder source and the generated `workflow/`.

## Incorrectly Structured Design Page Layout

Fixed-format YAML/JSON uses structured parsing, Markdown plans split by stage markers and headings, and other files render as raw text. Parse failures show the error alongside raw text instead of a blank page; the document outline sits below the fixed metadata bar while the body scrolls independently.

## Version or Archive Deletion Fails

Deleting a version from the UI list only marks it hidden with an audit log, leaving deployed files and archives intact. Deleting an archive is a separate operation that requires a reason and validates the archive path and hash; afterward, metadata stays in place while the archived bytes are gone and can no longer be restored. If deletion fails, check whether that version had an archive on disk and whether its hash still matches.

## How Structured Editing Takes Effect

The design editor covers allowlisted fields across three YAML files plus the body of the latest implementation-plan stage record. Validation can run ahead of time, while only Save writes to disk. On save, the server re-checks fields, prose, cross-file references, and SHA-256; if the workspace state is `running` or `invalid`, stop the instance or fix the state before refreshing and saving.

## Blank Page or Data from Wrong Workspace

Query `/api/meta`, confirm `result.service` is `workflow-evaluation-review`, and compare `result.workspace` against your launch command—an old browser tab may still point to another port. Then inspect `/api/state` and server HTTP logs.

## revision conflict

`revision conflict` (HTTP 400) means the file's SHA-256 changed on disk after the draft opened. Save your unsubmitted edits elsewhere, refresh to inspect the newer version, and reapply your intended field updates without overwriting stage records appended by the Agent.

## Filtering and Batch Operations

Bulk approval submits all checked IDs. Search and severity filters can hide already-checked rows without deselecting them—clear the selection first before picking visible rows if you want to act only on filtered results. The decided view groups approved, rejected, and deferred items; undecided items have no decision yet. Refresh after submitting to confirm each item's status.

## Background Process Management

Press `Ctrl+C` in the terminal that launched the console. If the terminal is gone, find the PID with `ss` or `lsof`, confirm its command line and workspace, send `TERM`, and check that the port is released—closing a browser tab leaves the server running.