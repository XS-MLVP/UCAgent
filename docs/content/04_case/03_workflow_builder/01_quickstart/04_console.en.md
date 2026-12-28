
# Workflow Builder and Evaluation Console

The local browser console lets you read evaluation reports, approve findings, add suggestions, inspect build designs, see UCAgent progress, and manage deployment history. Evaluation and incremental maintenance run separately.

## Startup

```bash
cd ~/work/UCAgent/examples/workflow_builder
make WS="$HOME/work/ucagent_tasks/docx/workspace" eval-ui
```

The default address is `http://127.0.0.1:8765`. If the same workspace is already served on that port, the command reports its existing address. If another workspace or application is using the port, you can check what is listening:

```bash

# Linux

ss -ltnp | grep ':8765'

# macOS

lsof -nP -iTCP:8765 -sTCP:LISTEN
```

Use a different port if you need to view another workspace in parallel:

```bash
make WS="$HOME/work/ucagent_tasks/another-docx/workspace" EVAL_UI_PORT=8766 eval-ui
```

Do not launch another instance on the same port. Once you finish approving items, press `Ctrl+C` in the console terminal to stop the server and free the port.

## Evaluation and Approval Interface

This page displays findings, user suggestions, evidence, and approval status. Filter by undecided, decided, approved, deferred, or rejected. Single-item decisions offer a default reason that you can use or edit. Use batch approval only when the items share the same repair scope.

![Console Evaluation and Approval Page](../resource/console_evaluation.png)

Deleting a review item, removing a deployment version from the list, and deleting a historical backup are separate actions. See version management below for the difference between the last two.

## Design Interface

The design page parses files by format:

- `wfgen/input_example_manifest.yaml`
- `wfgen/workflow_build.yaml`
- `wfgen/requirements_manifest.yaml`
- `wfgen/workflow_implementation_plan.md`
- `eval/incremental_report.json`
- `eval/applied_changes.json`

Files with known formats have structured views; other files have a text preview. Controlled editing is available for the three `wfgen/` YAML files and the implementation plan. Incremental reports and deployment records are available to view. Editable fields are validated before a save writes them back.

![Console Design Page](../resource/console_build_design.png)

The left pane shows the workflow file tree, while the center displays the main content with pinned document metadata at the top, section navigation below it, and an independently scrollable body. The right pane shows UCAgent's current stage and runtime status.

## Backend and Security Boundaries

![HTTP request logs in the terminal running the console](../resource/console_terminal.png)

The console operates on the workspace chosen at startup, and the server validates all paths and data formats. It binds to `127.0.0.1` by default; for remote access, forward it over a trusted tunnel instead of exposing approval and file-version controls directly.

## Next Steps After Approval

Approving items in the console only updates structured approval data—it does not start the Incremental Agent. When you finish, leave the console open or close it, then run `make WS=... run_inc` in another terminal. Once the incremental run finishes, refresh the page to review reports, deployed files, and version history, then run a fresh evaluation to close the loop.

## Page and Backend Status Mapping

| Page Action | Backend Status Change | Action That Will Not Occur Automatically |
| --- | --- | --- |
| Approve finding | Add/update approval | Do not start inc, do not modify workflow |
| Create suggestion | Write user suggestions | Do not auto-approve |
| Save structured design | Write to specified wfgen file after validation | Do not re-run build phase |
| Restore a historical version | Back up the current file, restore the selected version atomically, and add a record | Does not close the old finding |
| Delete a historical backup | Delete the selected backup contents and keep the hash and deletion audit trail | Does not delete the live file |
| Remove a deployment version record | Hide the selected record in the console and keep an audit trail | Does not delete live files or backups |

Refresh after an action and check the revision, status, and timestamp. If the browser reports success while the JSON file did not update, treat that as a backend bug rather than trusting the UI toast.

## Structured Editing Limitations

The editor exposes only fields allowed by the schema. The server computes values such as counts. Saving is disabled while UCAgent is running or its status cannot be confirmed. The server compares the file fingerprint from when you opened the editor. If the file changed, reload it before merging your changes.

For the Markdown implementation plan, you can edit only the predefined sections of the last stage record. The stage identity and earlier records are preserved. Other file previews do not provide a general-purpose text editor.

## Version Management Operations

Before a restore, check the original path, run ID, backup hash, and creation time, and enter a reason. If a live file exists, the console backs it up first so that you can restore it again later. Run the affected checks after restoring. Deleting a historical backup also requires a reason; the console cannot recover the deleted contents.

## Console Error Evidence

If a page is blank or an action fails, record the browser request path, HTTP status, response message, terminal logs, and workspace. Invalid paths and file fingerprint conflicts can both return HTTP 400. Use the response message to decide whether to check the path or reload the editor.
