
# Waveform Inspection and Viewers

## Inspect a recording by test case

`RunToffee` captures registered native DUTs by default and stores the recordings under `ut_project/results/<run-id>/waveforms/`. Each case fixture calls `toffee_register_dut(dut)` before advancing simulation and calls `Finish()` at teardown. If you need a new capture, rerun the exact node with `RunToffee(targets=[...], waveforms=true)`.

1. Call `WaveInfo(test_case_name="tests/test_response.py::test_order")` for the signal catalog and recorded time range. `signal_query` supports dotted paths, `*`, `**`, alternatives, and `/regex/`; use `signal_offset` and `signal_limit` to page through results.
2. When a case has multiple recordings, pass the returned project-relative `waveform` path. The default selects applicable targeted or full-run evidence. Pass `run="results/<run-id>"` to inspect an exact archived run with current inputs.
3. Choose exact signal names from the catalog and pass `signal_groups`, `begin_time` (inclusive), and `end_time` (exclusive). These are native recorded timestamps; align logged cycles using actual clock transitions, handshakes, and transaction identity. A query is limited to 32 signals and 512 events. X/Z values are retained.

`WaveInfo` reads the selected case recording without restarting simulation. The running workflow's `guide_doc/ut_waveform.md` and `guide_doc/ut_results.md` describe Bug evidence and review. For a targeted DesignWithPPA RTL check that returns `rtl_debug.waveform`, `InspectDesignWaveform` uses the same signal-catalog and time-window parameters.

## Readers and browser viewers

Open a capture from the UCAgent workspace file browser. Browser viewing uses framework viewer metadata, independently of `WaveInfo`'s test-case and run validation.

| Recording | `WaveInfo` reader | Browser viewer |
| --- | --- | --- |
| FST / VCD | `pywellen` | Surfer |
| FSDB | `wavekit` with Verdi `libNPI.so` | Verdi via Xpra |
| USDB | `dap` / `usdbaccess` in the installations configured by `UVD_HOME` and `UVS_HOME` | UVD via Xpra |

GSim does not produce native waveforms. See the [ToffeeUT simulator guide](../02_usage/10_vcs.md) for backend setup. The CMD service launching Verdi or UVD needs access to the original recording and the viewer; configure [Xpra](../02_usage/09_web_xpra.md) before opening it from the browser.

Set viewers in `cmd_api.waveform_viewers`. A `kind: web` entry points to a same-origin viewer such as `/surfer/`; `kind: xpra` takes a launch script, its arguments, its environment, and an idle timeout. CMD replaces `{wave_meta}` in script arguments with the validated metadata path. Restart CMD after changing settings. If the original capture still exists but viewer metadata has become invalid, keep the evidence and recreate the ordinary viewing entry from the capture in the workspace browser.

See the [UnitTest archive](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UnitTest/docs/guides/waveform_analysis.en.md) for historical replay, reader registration, and Bug document examples.
