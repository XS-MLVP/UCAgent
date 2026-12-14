
# Custom Checker

A Checker is a deterministic stage gate. Call `Check` for feedback after generating or editing artifacts. `Complete` revalidates the current artifacts and advances the stage after all applicable gates pass. Base the decision on verifiable evidence.

## When to Use a Custom Checker

The framework provides the generic `Checker`, `BashScriptChecker`, and `BatchTask`. Applications declare their own Markdown, unit testing, and coverage checks. Write a custom Checker when the workflow needs to enforce a new rule, for example:

- Documents must contain specified titles and fields;
- Generated configurations must reference existing files;
- Every test item in a batch must have a corresponding artifact;
- External commands must return success, and their output must meet explicit conditions.

Checkers should verify observable files, configurations, or command results. Do not rely solely on progress markers written by the Agent in documents, and do not relax test assertions just to allow a stage to pass.

### From a stage goal to an acceptance rule

Before building a test environment or running a case, decide what the stage must establish, where to observe it and how to judge the result. For “the selected test reproduced the original first failure on this build,” identify the original node, the current build and both first failures. Two logs marked `FAIL` may describe different faults. A reader should be able to follow the rule from its scope, through the first missing piece of evidence, to what its success result establishes. An evidence module can parse files, resolve node ownership and match builds; the rule decides which facts suffice.

Keep each diagnostic next to its failure condition. Say what was observed, why it matters here and which artifact to repair. Make the conditions for reuse, exemption or an empty selection explicit. Test at least one plausible counterexample. When refactoring an existing rule, also check the diagnostic fields, the order in which failures surface and the behavior of both `Check` and `Complete`.

## Lifecycle

`VerifyStage` passes the configured `args` and current `cfg` to the Checker constructor, then calls `set_extra`, `set_workspace`, and `set_stage`. `StageManager` restores the stage metadata before attaching itself to the Checkers. The framework calls `on_init()` when the stage is entered:

1. `__init__` must call `super().__init__()` first, only storing parameters and creating lightweight objects;
2. Prepare workspace- or stage-dependent state in `on_init()`, then call `super().on_init()`;
3. `do_check(is_complete=False, **kwargs)` performs live validation and returns `(bool, result)`, where the result can be a string, dictionary, or list;
4. `get_template_data()` can only return cached state and cannot scan files, advance batches, or write checkpoints;
5. Every overridden `do_check` must have a meaningful docstring, as it will be displayed in stage information.

Minimal structure:

~~~python
from pathlib import Path

from ucagent import Checker


class FileExistsChecker(Checker):
    """Check if the target file exists within the workspace."""

    def __init__(self, path: str, *, need_human_check: bool = False, **kwargs):
        """Store the artifact path and optional human-review setting."""
        super().__init__()
        self.path = path
        self.set_human_check_needed(need_human_check)

    def do_check(self, is_complete=False, **kwargs) -> tuple[bool, object]:
        """Check the target file and return a pass result or structured diagnosis."""
        root = Path(self.workspace).resolve()
        target = (root / self.path).resolve()
        if Path(self.path).is_absolute() or not target.is_relative_to(root):
            return False, {
                "error_code": "INVALID_ARTIFACT_PATH",
                "error": "artifact path must be relative and remain inside workspace",
                "artifact": self.path,
                "next_action": "configure a workspace-relative artifact path",
            }
        if not target.is_file():
            return False, {
                "error_code": "FILE_MISSING",
                "error": f"required artifact is missing: {self.path}",
                "artifact": self.path,
                "expected": "a regular file",
                "next_action": "create the file, then call Check again",
            }
        return True, {"artifact": self.path}
~~~

`get_path` is used to append relative paths to the workspace but cannot replace full boundary checks. When receiving variable paths, you should resolve the real path as in the example above and confirm it remains within the workspace, including symbolic links pointing to targets.

## Configuring a Checker

Stage configuration specifies the class via `clss`, passes `args` to the constructor, and sets new attributes from `extra_args` after instantiation via `set_extra`. Short names first resolve through the loaded plugins' Checker registry, then fall back to `ucagent.core.checkers`. The example below uses the `my_checkers` module from the [Mini Example](08_mini_example.md) by import path; add the directory containing that module to `PYTHONPATH`:

~~~yaml
stage:
  - name: generate_documentation
    desc: "Generate project documentation"
    task:
      - "Read project materials and write documentation"
    output_files:
      - "{OUT}/{DUT}_documentation.md"
    checker:
      - name: required_sections
        clss: "my_checkers.RequiredSectionsChecker"
        args:
          file_path: "{OUT}/{DUT}_documentation.md"
          required_sections:
            - "Project Overview"
            - "Function Description"
          need_human_check: false
~~~

The framework supplies the current `cfg`. Accept it explicitly or through `**kwargs` as in the Checker above. Configuration layers replace list fields wholesale, so include the entire Checker list when overriding it.

If startup cannot resolve `clss`, a short name must match a class registered by an active plugin in `Plugin.checkers` or a built-in Checker. A full `module.Class` path is imported directly without registration. Check plugin selection, `--append-py-path`, and Python dependencies against the reported import path.

## Diagnosis Results

Return a concise result on pass. On failure, if a fix method can be determined, return a bounded structured diagnosis containing at least:

- `error_code`: a stable machine-readable code;
- `error`: the specific issue;
- `next_action`: the next step to execute, such as a fix or tool call;
- `artifact`, `location`, `observed`, `expected`: provide these when helpful, keeping content bounded.

~~~python
return False, {
    "error_code": "DOCUMENT_TOO_SHORT",
    "error": "the document contains 450 words; at least 500 are required",
    "artifact": "documents/Adder_analysis.md",
    "observed": {"word_count": 450},
    "expected": {"minimum_word_count": 500},
    "next_action": "add at least 50 words of relevant content, then call Check",
}
~~~

If the result needs to retain the original command output, put the bounded diagnostic in `diagnostic` and limit the raw output to a reasonable size. Stage management preserves the original result when there is no complete diagnostic; it does not infer a summary from ordinary `error`, `details`, `STDOUT`, or `STDERR` fields. Callers can pass `{"full_output": true}` in `stage_args` to request the full check result.

The `is_complete` parameter in `do_check` defaults to `False`; the framework supplies `True` for `Complete`. Callers cannot set it in `stage_args`. Declare the stage-specific keys your Checker consumes in `accepted_stage_args`. The tool result warns about keys no gate declares. `full_output` and `timeout` are framework controls, so Checkers do not declare them.

A Checker may add `progress: {"scope": "stable-task-or-batch", "remaining": 12}` to its explicit diagnostic.
`scope` is a nonempty string of at most 200 characters; `remaining` is a nonnegative integer derived from current inputs and verified artifacts.
When the same failure recurs and a previously recorded scope reaches a new minimum, the stage manager resets its repeated-failure count. A scope change, a return to an earlier minimum, or a model's progress claim does not reset it. This field does not change Check/Complete acceptance or model execution budgets.
Repeated-failure notices use `error_code`, `location`, `failure_key`, and, when present, `checker_name` and `checker_class`. `artifact` only locates evidence. Do not assume summaries always include Checker identity. If different checks can share a location and error code, distinguish them with a stable `failure_key` rather than a changing run ID. This count is used by `vmanager.checker_repeat_failures` and is distinct from [model-round stall protection](03_workflow.en.md#9-loop-stall-protection).

When a necessary input or capability is missing, an explicit diagnostic may include `prerequisites: [{"kind": "file_exists", "value": "inputs/spec.md"}]`. Declare the actual dependency of the current failure rather than copying model-supplied `stage_args`. Multi-agent recovery independently checks whether it is missing and whether authorized tools or other roles can restore it. Use registered condition kinds, with at most 20 entries. `tool_available` and `capability_available` must identify capabilities the task requires. Only the current failed check's declaration is authoritative; passing checks or stage changes invalidate it. Ordinary unfinished outputs and implementation difficulty do not establish external dependencies.

## Batch Checker

When processing test cases, features, or line mappings in batches, use `BatchTask` instead of writing separate checkpoints and batch state machines:

Import `BatchTask` from the package root (`from ucagent import BatchTask`). In `do_check`, derive the current task lists from validated inputs and artifacts, then reconcile the state and advance the batch:

~~~python
note_msg = []
self.batch_task.sync_source_task(current_source_tasks, note_msg, "source tasks changed")
self.batch_task.sync_gen_task(current_generated_tasks, note_msg, "generated tasks changed")
return self.batch_task.do_complete(
    note_msg=note_msg,
    is_complete=is_complete,
    fail_source_msg="generate artifacts for the missing source items",
    fail_gen_msg="remove generated items that are absent from the source",
    exmsg="read the current batch details before continuing",
)
~~~

This call is used within an existing batch Checker's `do_check` and cannot replace source data scanning and artifact validation. Actual implementation also requires:

- Setting `batch_size` before constructing `BatchTask`;
- Preserving and synchronizing `source_task_list`, `gen_task_list`, `tbd_task_list`, and `cmp_task_list`;
- Treating source files as the source of truth, using checkpoints only for recovery;
- Removing or marking tasks as expired when source data changes; unknown, duplicate, or forged progress must fail;
- Completing batch transitions with `do_complete()`. When a batch passes and another remains, this saves progress, resets the stage's consecutive failure count, and returns an incomplete result with guidance for the next batch;
- Returning clear diagnoses for empty source lists, invalid paths, and incomplete artifacts.

Batch recovery uses the owning stage’s `meta_data.batches` in the workflow progress file. The framework attaches the StageManager after restoring stage metadata, then initializes the Checker; standalone Checker callers must follow this order too. Use `BatchTask.save_state()` when reconciliation requires an explicit save; normal transitions already save through `do_complete()`. Both use the existing StageManager writer, including a configured progress filename, without separate batch files.

Line mapping formats depend on the workflow. DesignWithPPA's `unit-design-tdd` uses `file_list` to select source files, excluding runtime guides. It maps nonblank physical lines to `FG-*/FC-*/CK-*` or a justified `IGNORE/FC-*/CK-*` (see the runtime `guide_doc/design_spec_line_map.md`). ToffeeUT uses the actual input inventory and maps lines to checkpoint IDs or a justified `IGNORE` (see the runtime `guide_doc/ut_stages.md`). Both limit mapping ranges to 100 physical lines.

## Human Review and Stage Gates

A Checker can call `set_human_check_needed(True)` in its constructor. `VerifyStage` uses that flag to require human review for the stage. The stage engine checks recorded reference reads, matching outputs, and skill evidence. Checkers should still validate necessary inputs: an unmatched `reference_files` pattern creates no reading obligation.

The `Complete` skill gate applies only when skill support is enabled and the current stage's `skill_list` is nonempty. `force_use_skill: false` makes those skills optional; `general_skill_list` always stays outside the requirement. When skills are disabled, Checkers must still be able to perform the same verification using ordinary tools and existing artifacts.

## Test Custom Checkers

Must cover:

- File not found, empty files, and format errors;
- Normal input, boundary values, and invalid input;
- Workspace path boundaries;
- Completeness and bounded content of diagnostic fields;
- Synchronization behavior of batch tasks after adding, removing, or modifying source data.

See the repository for a runnable minimal implementation at
[examples/MiniWorkflow/my_checkers.py](https://github.com/XS-MLVP/UCAgent/blob/main/examples/MiniWorkflow/my_checkers.py).
For complete tool and workflow examples, see [Custom Development Intro](01_quick_start.md), [Workflow Configuration](03_workflow.md), and
[Mini Example](08_mini_example.md).
