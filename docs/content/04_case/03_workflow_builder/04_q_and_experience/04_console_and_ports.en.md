
# Console and Port Issues

## `Address already in use`

**Symptom**: `make eval-ui` reports that the default address, `127.0.0.1:8765`, is in use.

**Cause**: The same port is already being listened to by the console or another program. An HTTP service cannot bind to the same address and port multiple times.

**Verification**:

```bash

# Linux

ss -ltnp | grep ':8765'

# macOS

lsof -nP -iTCP:8765 -sTCP:LISTEN
```

The server probes `/api/meta` on the occupied port. If it finds a console serving the same workspace, it prints the existing URL and exits so you can open it. For another workspace or process, use a free port, for example `make eval-ui WS=/path/to/workspace EVAL_UI_PORT=8766`.

## How to release the port after approval

Return to the terminal where `make ... eval-ui` was started and press `Ctrl+C`. After the service exits, verify again using `ss` or `lsof`. If the terminal is lost, first confirm the process is indeed this project's console based on the PID, then send a normal termination signal.

## Missing Plan or Report

The console uses the Makefile's `WFB_WORKSPACE`, which defaults to `WS`. Look there for `wfgen/workflow_implementation_plan.md`, `wfgen/{requirements_manifest,input_example_manifest,workflow_build}.yaml`, `eval/incremental_report.json`, and `eval/applied_changes.json`. These are outer workspace files, outside the Builder source and generated `workflow/`.

## Incorrectly Structured Design Page Layout

Fixed-format YAML/JSON uses structural parsing; Markdown plans are parsed by phase markers and headings; files without fixed formats display full text. If parsing fails, display the error and raw text instead of rendering an empty page. Navigation belongs to the current document and should appear below the fixed basic information, with the main body scrolling independently.

## Version or Archive Deletion Fails

Deleting a version from the list records that it was hidden and leaves the deployed file and archive untouched. Deleting an archive is a separate action that requires a reason and verifies the archive path and hash. The record retains the path, hash, and deletion details, but cannot restore the deleted bytes. If deletion fails, check whether the selected version has an archive, the file still exists, and its hash matches.

## How Structured Editing Takes Effect

The design editor supports allowlisted fields in three YAML files and the body of the latest implementation-plan stage record. Validation can run before saving; only Save writes files. The server rechecks fields, prose, cross-file references, and SHA-256. For `running` or `invalid` state, stop the instance or repair its state before refreshing and saving.

## Blank Page or Data from Wrong Workspace

Request `/api/meta`, verify `result.service` is `workflow-evaluation-review`, and compare `result.workspace` with the startup command. An old tab can still be connected to another port. Then check `/api/state` and the HTTP status.

## revision conflict

`revision conflict` means the file's SHA-256 differs from the one recorded when the draft opened. The save API returns HTTP 400. Keep your unsaved content, refresh and compare the new version, then reapply the fields you intend to change. Preserve stage records added by the Agent.

## Filtering and Batch Operations

Bulk approval submits the selected IDs. Search and severity filters can hide previously selected items without clearing them. To act only on the current results, clear the selection, then select visible rows. The decided view includes approved, rejected, and deferred items; undecided items have no decision. Refresh after submitting and verify each item's decision.

## Background Process Management

Press `Ctrl+C` in the terminal that started the console. If that terminal is gone, use `ss` or `lsof` to find the PID, then verify its command line and workspace before sending `TERM`. Confirm that the port is free. Closing a browser tab does not stop the service.
