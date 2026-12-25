
# LLM Check and Refinement

The UCAgent Checker first uses deterministic rules to verify stage artifacts. The optional LLM Check provides two types of assistance on top of this:

- **Fail Refinement**: Suggests repairs after repeated structured failures from `Check` or `Complete`.
- **Pass Check**: After deterministic validation passes in `Complete`, a separately configured model reviews the stage. When the review returns normally, the stage needs an affirmative `ApproveStagePass` decision to advance.

Both features are disabled by default. When enabled, the stage still has to meet its original checks and human review requirements.

## 1. Minimal Configuration

Fail Refinement:

```bash
export ENABLE_LLM_FAIL_SUGGESTION=true
export FAIL_SUGGESTION_MODEL="<model_name>"
export FAIL_SUGGESTION_API_KEY="<api_key>"
export FAIL_SUGGESTION_API_BASE="https://<provider>/v1"
```

Pass Check:

```bash
export ENABLE_LLM_PASS_SUGGESTION=true
export PASS_SUGGESTION_MODEL="<model_name>"
export PASS_SUGGESTION_API_KEY="<api_key>"
export PASS_SUGGESTION_API_BASE="https://<provider>/v1"
```

Fail and Pass each have their own OpenAI-compatible connection settings and can use a different model or quota from the main model. For environment variables in Master-managed tasks, configure `deployment.default_env` as described in the [Web Master Guide](07_web_master.md).

The same configuration can be written into the project YAML:

```yaml
vmanager:
  llm_suggestion:
    check_fail_refinement:
      enable: true
      clss: ucagent.core.stage.llm_suggestion.OpenAILLMFailSuggestion
      args:
        model_name: "<model_name>"
        openai_api_key: "<api_key>"
        openai_api_base: "https://<provider>/v1"
        min_fail_count: 3
      bypass_stages: []
      target_stages: []
      default_apply_all_stages: true
    check_pass_refinement:
      enable: true
      clss: ucagent.core.stage.llm_suggestion.OpenAILLMPassSuggestion
      args:
        model_name: "<model_name>"
        openai_api_key: "<api_key>"
        openai_api_base: "https://<provider>/v1"
      bypass_stages: []
      target_stages: []
      default_apply_all_stages: true
```

The `enable` field in the configuration file can also use environment variable placeholders, for example `enable: $(ENABLE_LLM_FAIL_SUGGESTION: false)`. Do not write secrets into documentation, logs, or runtime snapshots.

## 2. When It Triggers

### Fail Refinement

With Fail Refinement enabled, the suggestion model runs only when `Check` or `Complete` returns a usable `failure_summary` and consecutive failures reach `min_fail_count` (default `3`). Passing validation resets the counter. Advancing a batch also resets it first, though a stage reporting "another batch remains" sets the counter to `1` because the stage itself is still incomplete—so two more failures in the next batch hit the default threshold.

Pass `stage_args.full_output: true` to inspect raw results and skip Fail Refinement for that call. The suggestion model receives the current stage task and failure report, inspects relevant files with read-only tools, and returns suggestions in `action`. Verify those suggestions against the original `failure_summary`, fix the issue, and rerun `Check`.

### Pass Check

When the Checker in the `Complete` path passes, and Pass Check is enabled for the current stage, UCAgent passes the stage task, check results, and stage Diff to the review model. The review model needs to:

- If it finds problems, give specific repair suggestions and submit `{"pass_or_not": false}` to `ApproveStagePass`.
- If it finds no problems, submit `{"pass_or_not": true}` to `ApproveStagePass`.

An explicit rejection blocks `Complete`. **If the review call raises an exception (such as `Generate pass suggestion failed` in the logs), the current version bypasses the model review gate and lets the stage proceed as long as deterministic checks and any configured human review pass.** Inspect your model connection and logs in that case rather than treating a skipped check as model approval, and enable [required human review](02_assit.md#4-forced-human-review) whenever human sign-off is mandatory.

## 3. Stage Filtering

Each suggestion configuration supports:

| Field | Function |
| --- | --- |
| `bypass_stages` | Exclude listed stages from the global filter; takes precedence over `target_stages` |
| `target_stages` | If nonempty, exclude unlisted stages; an empty list imposes no target restriction |
| `default_apply_all_stages` | Apply review to stages that passed the filters above. Defaults to `true` and must remain `true` when using `target_stages` |

Once the feature is enabled, a stage's `need_fail_llm_suggestion` or `need_pass_llm_suggestion` overrides these filters. Use LFail/LPass on the Agent page, or inspect or set the flags with `lmcheck_fset <index> [true/false/None]` and `lmcheck_pset <index> [true/false/None]` in the Console. `None` restores the global filter. Stage flags cannot start an unconfigured review model.

If `loop` keeps running after a rejection, enter `pause` to request a pause and wait for the active operation to finish before toggling flags (retry later on `busy`). Address the reviewer's feedback first; if you determine Pass Check does not fit the stage and disable it, the next `Complete` still runs deterministic Checkers and any mandatory human review, without being blocked by the earlier model rejection.

For example, to enable Pass Check just for source review of the specification and test implementation in `toffee-ut:ut`, select those stages and configure the model as in section 1:

```yaml
vmanager:
  llm_suggestion:
    check_pass_refinement:
      enable: true
      target_stages: [functional_specification_review, test_case_implementation_in_batch]
      default_apply_all_stages: true
```

Use the `name` of a stage that actually runs in the current workflow, as shown by `task_status`. A group that only contains substages does not match its children.

## 4. Common Parameters

| Parameter | Applies To | Default | Description |
| --- | --- | --- | --- |
| `model_name` | Fail/Pass | None | Review model name |
| `openai_api_key` | Fail/Pass | None | API Key |
| `openai_api_base` | Fail/Pass | None | OpenAI-compatible API address |
| `min_fail_count` | Fail | `3` | Number of consecutive failures before calling the model |
| `summary_trigger_tokens` | Fail/Pass | Fail `32768`, Pass `65536` | Trigger threshold for conversation summary in the suggestion model |
| `summary_keep_messages` | Fail/Pass | `10` | Number of messages to retain after summarization |
| `ignore_labels` | Fail/Pass | `<think>...</think>` | Tag pairs to filter from suggestion text |
| `temperature`, `top_p` | Fail/Pass | Not set | Sampling parameters passed to the suggestion model |

## 5. Troubleshooting and Cost

- No suggestion output: Check `ENABLE_LLM_*_SUGGESTION` or the explicit YAML `enable` value, the corresponding model variables, and the API address. Use `lmcheck_flist` / `lmcheck_plist` to verify the effective flag for the current stage.
- Fail suggestion does not appear immediately: By default, 3 consecutive failures are required; you can adjust `min_fail_count`, but do not use it to mask unresolved Checker failures.
- Pass Check does not proceed: If the review withheld approval, read the reason, fix the issue, and retry `Complete`. For reviewer errors, inspect the runtime logs for connection or configuration problems.
- Suggestions and reviews add model calls, latency, and cost. Enable them for selected stages and set summary thresholds for the model's context window.
- Compare suggestions with the Checker diagnostics, original inputs and actual outputs, then rerun the checks after making corrections.

Configuration fields and default values are subject to the current version of `ucagent/setting.yaml`; to modify the implementation or add new review strategies, refer to `ucagent/core/stage/llm_suggestion/` and [Workflow Configuration](../03_develop/03_workflow.md).
