
# ToffeeUT unit verification

ToffeeUT writes simulation tests from design requirements and compares the outputs of the design under test (DUT) against expected values. One project directory holds the tests, run records, and individual issue reports (CASEs).

## Get started

- **First time?** [Verify Adder with Global](../../01_start/first_verification.md), from submitting files to checking results.
- **Have RTL and requirements?** [Verify your circuit](../../01_start/02_normal_mode.md) with a single agent.
- **Received a project?** Find the workspace, tests and runs in the [project layout](project.md).

## Workflow guides {#choose-a-workflow}

The five workflows are independent entry points. **Pick the one that fits your current task**—you do not need to run them in sequence.

| Task | When to use it |
| --- | --- |
| [Verification and regression · ut](ut.md) | Start, resume, or rerun tests. Full verification delivers tests and a report. |
| [Take over a project · adopt](adopt.md) | Review an existing project and agree on what needs rerunning. |
| [Reproduce a failure · review](review.md) | Rerun a CASE in the original project and verify whether it fails at the same point. |
| [Test an RTL patch · fix](fix.md) | With an accepted RTL reproduction and permission, test a patch in a copy. |
| [Isolated debugging · bug_review](bug_review.md) | Hand off CASEs from one run. Reviewer findings stay in a separate copy. |

## Results and debugging {#global-review}

- **Have a report?** [Check the delivery scope](../../01_start/06_summary.md) or read a simulation report and its coverage with the [four Adder tests](../../01_start/adder_lab.md).
- **Only see FAIL?** Follow [From FAIL to CASE](failures.md) and [inspect the test waveform](waveforms.md) to distinguish test problems from DUT faults.
- **Received a CASE from Global?** [Find the original workspace](project.md#from-global) before choosing a review path.

## Simulation and settings

[Simulators and build recipes](../../02_usage/15_simulators.md) · [Using VCS](../../02_usage/10_vcs.md) · [Waveform tools and viewers](../../03_develop/10_waveform_analysis.md) · [Options](options.md) · [Main workflow stages](options.md#ut-stages) · [Automatic failure follow-up](options.md#case-followup)
