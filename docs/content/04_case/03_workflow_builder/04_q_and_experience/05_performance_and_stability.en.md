# Performance, Context, and Stability Observations

## Is a 20-40 minute single-stage run normal?

Business complexity naturally stretches tool, Checker, and doc generation times, so duration alone proves nothing. Healthy long runs keep emitting varied tool calls, updating files, or shrinking the failing set; stalled runs keep re-reading the same large files, re-running full checks, compacting back to back, or repeating the same summary with no state change.

Logging stage start time, the last five tool calls, target file `mtime`, retry count, and compaction timestamps tells you far more than staring at the TUI.

## Continuous Context Compression

**Mechanism**: Compaction only summarizes prior history. If the stage prompt immediately tells the Agent to re-read bulky reports, specs, docs, and source trees in full, the fresh context fills right back up and the Agent spins in discovery loops without editing anything.

**Handling**: Run evaluations by domain and incremental fixes by approved batch. Start from indexes and read only direct dependencies. Record confirmed evidence, active IDs, pending items, and next steps into the run report or stage log so work resumes cleanly after compaction. Keep operational GuideDocs concise and link out to detailed specs.

**Prevention**: Cap single tool output sizes, read narrow line ranges or structured queries, and avoid prompts that sound like "read every file end to end."

## `incomplete chunked read`

This means the HTTP stream closed from the peer side before the response finished—typically due to the model backend, proxy, network link, timeouts, or large-payload instability rather than a local file-lock write error.

If it keeps happening right after reading a specific file, that file is usually just the last tool result before the next model request, not a crash in the reader itself. Compare context size, whether failures cluster on model turns, whether short requests succeed, and logs across proxies and servers. Editing huge chunks at once increases latency and payload size, making it a plausible contributor, though a stack trace alone cannot prove the root cause.

## `config.yaml` and `Makefile` appearing locked

Run `stat` on both the target file and its parent directory, and check if another process is writing to the workspace. Parent `make run` guards permissions under `.ucagent/history`, while `make run_inc`/`run_inc_cli` restore owner write permission on `workflow/` on entry and exit. Because deployment replaces targets via a same-directory temp file, the parent directory still needs to be writable. Capture the exact failing path and command error before assuming permissions are broken.

## Browser profile lock warning

When running separate browser checks, closing the browser can delete the profile `lock` file while cleanup is walking it, producing `ENOENT`. Confirm the test exited cleanly, the browser process is gone, and only that lock path was missing before wiping the validation folder. Note that `make run_inc` and `run_inc_cli` clear outer `tmp/ui_validation/`, so avoid running them concurrently with browser checks using that path.

## Performance Optimization Principles

- Batch independent file writes first, then run comprehensive checks once.
- Serialize writes to shared specs and registration files while preparing independent tools in parallel.
- Re-run only affected checks during repair, saving the full check for stage sign-off.
- Read summaries, indexes, and direct source dependencies instead of full-tree re-scans.
- Stop repeating commands when state and files stop changing, and switch to repair or blocked handling.

## How to Distinguish Network, Request Size, and Business Errors

The failure layers leave distinct traces: model stream drops usually end inside `httpx/openai streaming`; business failures come back as structured Tool or Checker responses; local permission errors surface as explicit `PermissionError` or replace failures. Log the failing step, the size of the preceding tool result, and what happens on auto-retry.

If short requests stay solid while large-context turns in the same stage repeatedly drop, context or response size is likely involved—still compare proxy and server limits too. Switching networks rules out one link, not every downstream limit.

## Context Budget Practices

Start from the references and indexes named in the active YAML, and open only the implementation and direct dependencies tied to each issue. Bound tool outputs, log evidence promptly in structured reports, and track completed IDs plus the next step so recovery after compaction is seamless.

## Batch Check Strategy

Generate docs as a batch, run `make check_docs` once in the generated workflow root, and then complete the parent stage's doc acceptance. Debug failures with focused reruns before running the full check. Keep independent source prep parallel and shared config/spec edits serialized.

## Performance Recording Table

Track at least `stage`, start time, last file-change time, invocation count, failure count, compaction count, target file count, and final exit code. Compare those numbers across different business runs to verify whether a rule change actually speeds things up.