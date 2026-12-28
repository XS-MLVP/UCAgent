
# Inspect a test waveform

When a check fails, start with a simple question: **what did the DUT actually receive and drive at the sampling point?** This walkthrough uses the missing high-bit bug from the [Adder simulation report](../../01_start/adder_lab.md); for your own project, substitute your run path, node ID, and signals.

## 1. Find the recording for this test

Open `cases.json` in the [run directory](project.md#run-files), search for `tests/test_adder.py::test_addition[9223372036854775808-0-0]`, and check its `waveforms` entry. Here the recording is `results/<run-id>/waveforms/main/dut-2.fst`—do not rely on the numeric file suffix to identify a test.

- **Open it yourself:** In the web workspace file browser, navigate to that file from the project directory (`ut_project/` by default) and click **Wave**. If the viewer fails to launch, check the [reader and viewer settings](../../03_develop/10_waveform_analysis.md).
- **Ask the agent:** In an active `ut` task, give the `run` path and exact node ID using this template:

> Use WaveInfo to inspect the original recording of `<exact node ID>` in `results/<run-id>`. List the signals and time range, then check the inputs, outputs and any clocks at the failure. Give the observed values and explain how you matched the assertion's sampling time.

If `waveforms` is empty, inspect `waveform_errors`. To capture a missing waveform, keep the original failure intact and have the agent rerun the exact node via `RunToffee` with `waveforms: true` (the new recording belongs to that fresh run).

## 2. Select signals and a time window

Have the agent query the signal catalog with `test_case_name` and `run` in `WaveInfo`. This combinational adder has no clock; its signals sit under `TOP.Adder_top`, and the recording spans timestamps 0 to 1. Use the half-open window `[0, 2)` so timestamp 1 is included.

Here are the `WaveInfo` arguments (`run` is relative to the project root—substitute your actual `<run-id>`):

```json
{
  "run": "results/<run-id>",
  "test_case_name": "tests/test_adder.py::test_addition[9223372036854775808-0-0]",
  "signal_groups": {
    "clocks": [],
    "inputs": ["TOP.Adder_top.a", "TOP.Adder_top.b", "TOP.Adder_top.cin"],
    "outputs": ["TOP.Adder_top.sum", "TOP.Adder_top.cout"]
  },
  "begin_time": 0,
  "end_time": 2,
  "at_time": 1
}
```

For a clocked design, include the real clock, valid, and key handshake signals, and align log cycles using clock edges and transaction IDs—cycle 11 in a log does not necessarily correspond to timestamp 11. On long recordings, [locate events or cycles](../../03_develop/10_waveform_analysis.md#query) first to narrow down the window.

## 3. Compare the signals with the assertion

Check `timeline` for the initial state and subsequent transitions. Here there is only a single row at time 0 and no changes afterward, so the values at time 1 stay the same:

| Signals | Observed | Expected for 64-bit unsigned addition |
| --- | --- | --- |
| `a`, `b`, `cin` | `2^63`, `0`, `0` | Matches the test inputs |
| `sum` | `0` | `2^63`; the high bit should stay in the sum |
| `cout` | `1` | `0`; this addition does not overflow |

The inputs are right while the outputs break the spec. Check the [Adder widths and the other carry test](../../01_start/adder_lab.md#boundaries) to see why, and verify the original run, independent requirement, and first mismatch in [From FAIL to CASE](failures.md) before logging an issue.
