
# Evaluation and Approval Workflow

The goal of evaluation is to uncover real gaps between the generated workflow, user requirements, the UCAgent protocol, and the runtime environment, providing reproducible evidence. Evaluation reports are not graded essays, and the number of findings is not a quality metric.

## Component Responsibilities

Tools, Checkers, process, and environment static evaluations each handle only their own domain of responsibility. Cross-domain issues should be submitted in the most direct root cause domain, noting other affected components in the impact; do not copy the same paragraph across four separate reports. The runtime evaluation specifically checks whether real execution hangs, exit codes, and artifact behavior.

## Severity

| Level | Typical Impact |
| --- | --- |
| critical | UCAgent fails to start or retries infinitely; destructive or erroneous overwrites of formal documents; execution of unauthorized commands; erroneous claims that incomplete requirements are completed |
| high | Core tools or Checkers are unavailable; primary-path artifacts are wrong; stage handoffs break; `make check` necessarily fails |
| medium | Boundary input handling errors, difficult development/maintenance, non-primary path documentation inconsistent with implementation |
| low | Readability, hints, or localized experience issues that do not affect correctness |
| info | An observation that does not constitute a current defect |

Severity must be based on impact and reachability; it cannot be marked as critical simply because the rule text contains the word "must".

## Evidence Standards

Valid evidence must include specific files, symbols, or fields, as well as source code analysis, deterministic command exit codes, or reproducible fixtures. Writing "looks wrong" or "might have a problem" is insufficient for approval. Before submitting a finding, the evaluator should attempt to refute the claim, confirming it is not caused by optional inputs, future-stage artifacts, normalization-equivalent paths, or old reports.

## Approval Actions

- **Approve**: Allow incremental fixes within the stated scope and provide acceptance intent.
- **Reject**: Determine the issue is invalid or should not be modified, providing the reason.
- **Defer**: The issue may be valid but requires a business decision, resources, or a better time.
- **Delete**: Remove invalid or no longer needed records; this does not equate to "fixed".
- **Add Suggestion**: A user directly proposes an improvement request not originating from the evaluation Agent.

Use `make eval-review` for interactive review and `make eval-list` to see available items. For a single decision, pass `ID` and `REASON` to `make eval-approve`, `make eval-reject`, or `make eval-defer`. The console supports batch operations. Batch approval is appropriate when items share a repair scope; add the business reasoning as needed.

## Closure

After incremental modifications, re-run the affected evaluation components. The aggregator retains old runs; therefore, current quality must be judged based on the finding status of the new run. The existence of old finding text does not indicate a failed fix, nor can verification be automatically marked without a new evaluation.

## Finding Structure Example

This is one entry in the `findings` array. The containing run record identifies the source evaluation:

```json
{
  "id": "flow-first-stage-reference",
  "fingerprint": "flow-first-stage-reference-to-report",
  "rule_id": "FLOW-PROVENANCE",
  "severity": "high",
  "category": "flow",
  "component": "workflow/config.yaml",
  "title": "第一阶段引用尚未生成的报告",
  "description": "第一阶段要求读取由下一阶段生成的报告。",
  "expected": "reference_files 只引用阶段开始前存在的具体文件。",
  "actual": "stage[0] 引用了 stage[1] 才生成的 output/report.json。",
  "severity_reason": "首次运行没有这份报告，主流程无法推进。",
  "confidence": "confirmed",
  "requirement_refs": ["guide_doc/eval_flow.md:FLOW-PROVENANCE"],
  "evidence": [
    {"kind": "source", "path": "workflow/config.yaml", "location": "stage[0].reference_files", "observation": "output/report.json 首次出现在 stage[1].output_files。"}
  ],
  "impact": "首次运行不能完成第一阶段。",
  "recommendation": "同步修正中心规范和运行配置，并补充未来阶段引用的反例。",
  "repro": ["比对 stage[0].reference_files 和 stage[1].output_files。"],
  "status": "open"
}
```

The example describes the first stage referring to `output/report.json`, which a later stage produces. Use a stable `id` for the same issue and a `fingerprint` tied to its specific content. Preserve the static audit's exact `rule_id`. Record observations in `evidence` and put the fix scope and acceptance criteria in `recommendation`. The evaluation workflow requires Chinese prose in reports, as shown here; keep field names, paths, and rule IDs unchanged.

## Pre-Approval Checks

Confirm the issue exists, severity and impact match, suggestions do not exceed user requirements, modification objects and acceptance are clear, and whether it shares a root cause with other findings. If professional judgment is lacking, choose to postpone and specify the required user information.

When batch approving the same type of registration missing or document synchronization issues, each item retains an independent `source id` and `fingerprint`. Involving different business decisions or conflicting suggestions requires separate approval.

## Re-evaluation Strategy

From the Builder directory, run `run_eval_tools` for changes to tools, `run_eval_checkers` for Checkers, `run_eval_flow` for configs or documentation, and `run_eval_env` for the Makefile, setup scripts, or dependencies. Re-run each affected area for a cross-cutting change. To verify actual execution, separately choose `run_eval_runtime_default` or `run_eval_runtime_inc`.
