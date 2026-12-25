
# ToffeeUT options and stages

Pass YAML settings with `--config`. Input paths resolve relative to the [task workspace](project.md#paths), and list fields replace earlier lists wholesale (see [workflow configuration](../../03_develop/03_workflow.md) for precedence). This `toffee-ut:ut` example assumes RTL under `Adder/rtl/` and two specification files:

```yaml
runtime_options:
  ut_documents: [Adder/README.md, Adder/docs/interface.md]
  ut_rtl_dirs: [Adder/rtl]
  ut_timeout: 1800
  ut_workers: 2
```

## Main workflow options

| Field | Default | Meaning |
| --- | --- | --- |
| `ut_document_mode` | `auto` | Uses `provided` when documents exist and `derive` otherwise; explicit `provided` requires at least one nonempty document. |
| `ut_documents` / `ut_rtl_dirs` | `null` | Lists of document and RTL paths. `null` reuses registered paths or enables discovery. `[]` selects no paths for that input type. |
| `ut_dut_package` | `null` | Workspace-relative path to a native DUT package matching your Python and xcomm ABI. `dut/<DUT>/` in the project takes precedence, so archive it or use a fresh workspace when switching packages. |
| `ut_native_build_recipe` / `ut_simulator` | `null` | [Build recipe and simulator](../../02_usage/15_simulators.md); defaults to Verilator when neither a choice, recipe, nor package is given. |
| `ut_task` / `ut_task_stages` | Empty string / `null` | [Scoped tasks](ut.md#scope) need a nonempty description and a deduplicated list of enabled stage names. |
| `ut_timeout` / `ut_workers` | `1200` / `1` | Timeout in seconds (1–3600) and positive integer worker count. |
| `ut_run_seed` | `null` | Fixed seed from 1–2147483647; when unset, a run call can pass one. |
| `ut_reference_model` / `ut_mock_components` | `false` | Enable reference model and upstream Mock stages respectively. |
| `ut_human_env_spec_review` / `ut_human_env_review` | `false` | Enable human review of the test environment spec and implementation respectively. |
| `ut_line_coverage` | `null` | Physical line review defaults to on for Verilator and VCS; unsupported on GSim and UVS. |
| `ut_native_coverage_thresholds` | `default` | Defaults: 99% lines, 99% branches, and 90% toggles when collected. With line review on, set 0–100 percentages for `line`, `branch`, or `toggle`. |
| `ut_waveform_readers` | `{}` | [Waveform reader settings](../../03_develop/10_waveform_analysis.md). |
| `ut_lemma_packs` | `[]` | Explicit list of external constraint lemma pack IDs to opt into (e.g. `[cache]`, `[axi4, chi]`); when empty, only built-in Tier 0 `core-rtl@0.1.0` loads. |
| `ut_lemma_pack_paths` | `null` | Optional local directories containing uninstalled lemma packs (for local development); unnecessary once `uca-lemma-soc` is installed. |
| `ut_lemma_layers` | `null` | All layers by default. Select a nonempty subset of `ut`, `formal`, `static`, `it`, `system` by `best_layer`; `[ut, formal, static]` retains combinational logic, latch and CDC hints. |
| `ut_lemma_auto_hint` | `true` | Scan the DUT name and RTL ports at startup to suggest matching unloaded packs without force-loading them. |

Remember that a custom `ut_native_coverage_thresholds` mapping replaces all defaults. Setting `{line: 95}` alone leaves branches and toggles unconstrained; to keep all three thresholds, write `{line: 95, branch: 99, toggle: 90}` and confirm the simulator actually collects each metric.

## Constraint lemma plugins and external spec bundles {#lemmas}

UCAgent ships a built-in capability plugin `lemmas` (`ucagent/plugins/Lemmas/`, visible in `ucagent --list-plugins` and distinct from standalone workflow applications) providing 21 universal synchronous-RTL Tier 0 lemmas (`core-rtl@0.1.0`) plus entry-point discovery for external packages:

```bash
# Optional clean-room SoC/CPU lemma packs (Apache-2.0, 19 packs / 227 lemmas) and official RISC-V PDFs (CC-BY-4.0)
pip install uca-lemma-soc uca-lemma-riscv-spec
```

`toffee-ut:ut` needs no extra `--plugin lemmas`. Start with the built-in pack for a FIFO or UART; select `fpu` for floating point or `cache` for a cache. Run `uca-lemma-soc packs` to list packs or `uca-lemma-soc show L-FPU-NAN-SIGNZERO-01` to inspect a card. For the single-precision ALU:

```yaml
runtime_options:
  ut_lemma_packs: [fpu]
  ut_lemma_layers: [ut, formal, static]
```

Or pass overrides on the CLI:

```bash
ucagent toffee-ut "$(mktemp -d)" ALU754 --source examples/ALU754 \
  --agent-mode single --backend opencode --no-embed-tools --use-skill --loop --exit-on-completion \
  --override "runtime_options.ut_lemma_packs=['fpu']" \
  --override "runtime_options.ut_lemma_layers=['ut', 'formal', 'static']"
```

- **Screen and revisit:** The startup shortlist uses RTL and the existing profile. Omission does not mean inapplicability. Refresh it with `UTProject(action="lemmas", lemma_view="candidates")`. Omit `lemma_view` for the configured layers. During coverage improvement, use `lemma_view="all"` for every loaded layer, including `static`, without selecting more packs. With 0.1.0 packages, this example returns `core-rtl@0.1.0` and `fpu@0.1.0` in `loaded_packs`, 26 cards in the configured layers and 27 in all.
- **Verify:** Expand `UTProject(action="lemmas", lemma_ids=["L-FPU-NAN-SIGNZERO-01"])` for stimuli and observation points. Record the evidence and `targets` for each `APPLIES` entry in `lemma_dispositions`. Add a TestPlan checkpoint per target with `lemma` and `target`, optionally alongside a functional `requirement`. An applicable lemma can independently establish an RTL defect with a failed comparison and waveform from the same node. Delivery `lemma_results` use current full-run evidence; handoffs do not count as passes. See runtime `guide_doc/ut_contracts.md`.
- **Sources and skills:** For normative PDFs use `uca-lemma-riscv-spec path riscv-aia` and copy into the task workspace's `inputs/docs/` or list all documents in `ut_documents`. Use `ListSkill` when Skills are enabled; `UTProject(action="lemmas", skill="uca-lemma-soc")` reads the package guide directly.
- **Cross-workflow reuse:** Other applications (`formal`, `rtl2spec`, etc.) can enable `plugin.selectors: [lemmas]` to attach the shared `QueryLemmas` tool and configure `runtime_options.lemma_packs` / `lemma_layers`.

## Current failures or historical cases? {#case-followup}

| Entry point | Selection | Settings |
| --- | --- | --- |
| `follow_up_failed_cases` in `ut` | Functional failures in the current full run | `ut_case_followup` takes `none` (default), `reproduce`, or `fix`. When enabled, `ut_followup_cases: null` requires every functional failure to already have a valid open single-node CASE and original receipt (a single missing record blocks follow-up); or pass distinct exact pytest node IDs with parameters. |
| Standalone [review](review.md) / [fix](fix.md) | Registered cases, including historical runs | `ut_review_cases` takes a nonempty list of unique full IDs like `BUG-001-CASE-001` or full directory names (`CASE-001` alone is not enough). Only `fix` requires and accepts `ut_authorize_fix: true`. |

- **Reproduce automatically after full verification:** Set `ut_case_followup: reproduce`. `ut_followup_cases` only filters which failures to follow up, while main verification still delivers results for the full run.
- **Review existing results only:** Once a full run and complete failure evidence exist, [launch just the follow-up stage](ut.md#scope) as shown below (replacing the example node with your failing node). Setting `ut_task_stages` skips main verification and checks only follow-up evidence for the selected failure:

```yaml
runtime_options:
  ut_task: Reproduce only the failure with complete evidence from this run
  ut_task_stages: [follow_up_failed_cases]
  ut_case_followup: reproduce
  ut_followup_cases: ["testbenches/queue/tests/test_response.py::test_resume[stall-1]"]
```

`ut_case_followup: fix` reproduces first, then tries a patch for RTL failures that match on the first mismatch and have a verifiable build; standalone `fix` requires an already accepted reproduction. Automated follow-up runs on UCAgent-managed OpenCode or LangChain (delegated by the Super in multi mode).

### Example: reproduce failures automatically in a new Global task {#global-followup}

Enable reproduction in your `ut` task config (for instance `/abs/ut-followup.yaml`), keeping whatever build settings the project requires. Leave stage selection unrestricted so main verification finishes tests and delivers its report first:

```yaml
runtime_options:
  ut_case_followup: reproduce
```

In your launch directory's `global.yaml`, [point the workflow to that config file](../../02_usage/13_global_agent.md#configuring-the-workflow-catalog) using its absolute path:

```yaml
management:
  target_configs:
    "toffee-ut:ut": /abs/ut-followup.yaml
```

Run `ucagent global --backend opencode --config global.yaml --ui tui` and submit a new `toffee-ut:ut` task, then inspect `follow_up_failed_cases` and the `reproduce.md` beside each reviewed CASE. For an existing report, [locate the original task workspace](project.md#from-global) first.

## Main workflow stage names {#ut-stages}

Below are the 21 top-level stages of `toffee-ut:ut` in [workflow file](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/src/toffee_ut/workflows/ut.yaml) order. For scoped tasks, populate `ut_task_stages` with enabled stage names. Expanding substages shifts runtime indices, so always use the indices printed by `task_status` for `--skip`, `hmcheck_set`, and `GoToStage`.

| Stage name | Purpose or condition |
| --- | --- |
| `requirement_analysis_and_planning` | Analyze requirements and plan the work |
| `dut_function_understanding` | Identify design functionality |
| `functional_specification_analysis` | Define behavior groups, requirements and checkpoints; skip line mapping without input documents |
| `functional_specification_refine` | Refine specifications |
| `static_bug_analysis` | Identify potential issues by static analysis |
| `dut_wrapper_implementation` | Create the DUT wrapper and pytest fixture |
| `coverage_model_implementation` | Implement coverage groups and points |
| `test_environment_implementation` | Build the test environment; human review and Mock substages default off |
| `basic_api_implementation` | Implement basic interfaces |
| `reference_model_implementation` | Implement a reference model when `ut_reference_model: true` |
| `reference_model_fixture_imp` | Integrate the reference model when `ut_reference_model: true` |
| `basic_api_functional_test` | Test basic interfaces |
| `create_test_case_templates` | Create test case templates |
| `comprehensive_verification_and_bug_analysis` | Implement and run tests in batches and investigate failures |
| `refine_test_cases_based_on_functional_points` | Refine cases against functional points |
| `static_bug_validation` | Check candidates from static analysis |
| `generate_random_test_cases` | Generate randomized tests |
| `line_coverage_analysis_and_improvement` | With `runtime_options.ut_line_coverage` set to `null`, enabled by default only for Verilator and VCS |
| `verification_review_and_summary` | Review scope and results |
| `record_and_report_bugs` | Register issues and deliver the report |
| `follow_up_failed_cases` | Follow up when `ut_case_followup` is `reproduce` or `fix` |

