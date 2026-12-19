# Workflow Design Quality Experience

## Most Critical Deliverables

The core deliverables of Workflow Builder are tools, Checkers, GuideDocs, config/inc, and user documentation. Manifests, schemas, and implementation plans earn their keep only by constraining those deliverables, resolving cross-stage ambiguity, or enabling deterministic checks. Before introducing any new spec, identify the concrete bug it prevents and who reads and maintains it.

## Why Implementation Plans Matter

Stage 00 creates `wfgen/workflow_implementation_plan.md`, expanding user requirements into tool data flows, Checker assertions, docs, dependencies, tests, and failure recovery. Later stages append entries with `WorkflowPlanAppender`, using "Issues and Handling" to log Checker false positives, reference ordering fixes, and design updates while keeping earlier evidence intact.

Avoid plans that merely echo user prose or pile up unimplemented abstractions—every item should map directly to the workflow build spec, real files, and acceptance checks.

## Avoid Formalism

Watch out for busywork patterns: creating a spec for every tiny step, repeating cognitive sign-offs, forcing full-doc reads at every stage, generating stub tools, padding text to hit word counts, or running the full check suite after every single doc write.

Focus instead on a small set of central truth sources, clear indexes with minimal examples, batched checks after generation, and genuine source analysis of business algorithms, Checker evidence, and developer docs.

## Tool and Checker Plan Quality

Tool plans should specify inputs, outputs, core algorithms, exceptions, path boundaries, calling stages, registration, and tests. Checker plans should specify the target, inspected fields, pass/fail rules, evidence, positive/negative fixtures, constructor args, and false-positive risks. Plans should be more concrete than user requirements without expecting users to write the implementation upfront.

## Self-Review of config and inc

Inspect `config.yaml` and `config/inc.yaml` both before and after generation: confirm all placeholders are defined, `reference_files` and `output_files` list only concrete files, references come from available inputs or strictly earlier outputs, Tools and Checkers import with matching args, `write_dirs` and `un_write_dirs` match intended write boundaries, and failure paths have explicit handlers.

## User Documentation Quality

User docs need steady structure, working commands, and real input/output descriptions, while developer docs must cite actual business source code. Vague lines like "this tool processes data" give maintainers nothing to work with—substance comes from fields, code snippets, control flow, error handling, and extension points rather than raw character counts.

## How to Absorb New Business Experience

After a business run wraps up, review every "Issues and Handling" entry in the implementation plan and classify findings into business-specific quirks, GuideDoc gaps, generator bugs, Checker bugs, or external flakiness. Promote only cross-business reproducible lessons into shared FAQs or general rules, then validate fixes on a different business type to avoid overfitting to one historical run.

## Decision Table: Is a Spec Necessary?

Before adding a new structure, ask five questions: does it have a separate downstream consumer; does it remove real ambiguity between two components; can it be verified deterministically; is update ownership clear; and is it simpler than extending an existing central spec. If any answer is unclear, skip adding it—fewer, sharper specs are easier to maintain.

## Detailed but Not Overly Detailed Plans

Useful detail covers data flow, business algorithms, errors, tests, and extension points. Repeating "read, verify, re-verify" on every step or pre-declaring unused states adds noise without value; every plan item should tie directly to a deliverable file and Checker.

## Key Code Analysis Standards

Developer docs should cite real files and symbol names, excerpt key logic, and explain inputs, control flow, return shapes, exceptions, path boundaries, and change impact. Base `docs/04开发者文档-tools.md` and `docs/05开发者文档-checkers.md` strictly on the final generated tool and Checker source.

## Cross-Business Verification

After fixing the parent workflow, test on at least one fresh use case of a different type—checking first-stage failures, generation time, doc quality, tool/Checker registration, and final `make check`. Re-testing only in the historical workspace where the bug appeared often hides assumptions about pre-existing files, history, or approvals.

## Quality Review Output

At run end, summarize valid issues, false positives, retry counts, latency hotspots, manual interventions, doc gaps, and reusable lessons, noting expected benefits and added complexity for each proposal. Keep decision rationale on user-deferred suggestions so future evaluation rounds do not resurrect them automatically.