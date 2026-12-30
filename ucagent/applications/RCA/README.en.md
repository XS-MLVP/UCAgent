# RCA v1

[简体中文](README.md)

RCA reviews RTL allegations in native UCAgent workspaces. The default `rca:review` workflow runs one source-anchored split, three independent first reviews, investigation, counterevidence and root grouping. An optional [counterfactual RTL experiment](INTERVENTION.md) tests competing explanations. Formal acceptance requires separate evidence of the applicable obligation, trigger, consumer and CASE.

## Install

Use Linux, Python 3.11+, Git, an authorized Codex backend and the matching UCAgent checkout with ToffeeUT run retention. Like RTL2Spec, RCA ships as its own application. Run these commands at the repository root.

```bash
python -m pip install . ./ucagent/applications/RTL2Spec ./ucagent/applications/RCA
ucagent apps
rca review --help
```

The bundled launch profiles use `OPENAI_API_BASE` and `OPENAI_API_KEY` from the environment with `deepseek-flash` at `max` effort. Keep credentials out of source material and logs. Stop on denied authorization. Dynamic replay and compilation require the DUT toolchain.

## Review a project

`SOURCE` contains `Core_RTL/Core.sv` and optionally `specification.md` and `ut_project`. `REPORT` identifies a Markdown allegation. `RUN` selects an existing full ToffeeUT run such as `results/<run-id>`. Use an absolute, unused `ROOT` outside the source tree.

```bash
rca review prepare "$SOURCE" "$ROOT" --dut Core --report "$REPORT" --run "$RUN"
rca review jobs "$ROOT"
rca review run "$ROOT"
rca review report "$ROOT"
rca review verify "$ROOT"
```

For static analysis use `--seed 37` in place of `--run "$RUN"`. Repeat `--report` for multiple documents. Use `--section 1` to limit review to the first source section. Supply separately sourced requirements and a consumer with `--spec` and `--consumer`. RTL-derived material cannot establish independent design intent.

The default is `--rounds 1`. Set `--rounds 3` on preparation only for a stability study. All later commands follow `rounds.json`. A/B/C and competing patches stay inside each run. Pairwise Jaccard compares source anchors with RTL majorities. A single run has no pairwise scores and an empty union has no score. Independent workspaces share an adaptive resource budget. Laptops admit at most two while plugged in and one while discharging. `--max-parallel` can lower the limit.

Each run owns `<round>/Core/{prepared,work,home,codex,tmp,cache}`. The source inventory includes pre-existing run artifacts. Only additions enter `increment/files` and its manifest. Reuse the original paths for verification. Use a new root on retry. Master assignments, independent sessions, handoffs, citation lines, native execution and numeric waveform observations are rechecked. Missing evidence stays visible.

The [native profiles](src/rca/launch_configs/review.yaml) use the official Master, Codex backend and MCP tools. For multiple applications choose one explicit workflow with `--app rca:review --app toffee-ut --app rtl2spec --plugin dvspec`. `rca:group` revisits an indexed group. `rca:collect`, `capture`, `explore` and `reproduce` collect additional evidence. `predict`, `edit`, `trial`, `replay` and `challenge` support isolated experiments. `audit` and `validate-fix` require separate registered plans and CASE inputs. RCA seals only its own publications. Historical signatures are verified in place. Schema 3 receipts use content and execution checks, including JUnit correlation.
