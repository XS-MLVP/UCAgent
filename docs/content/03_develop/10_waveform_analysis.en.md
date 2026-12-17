
# Waveform Inspection and Viewers

## Inspect a recording by test case

By default, `RunToffee` attempts to record registered native DUTs that support recording. It publishes recordings under the project's `results/<run-id>/waveforms/` (the default project directory is `ut_project/`). Each case fixture calls `toffee_register_dut(dut)` before advancing simulation and calls `Finish()` at teardown. To capture again, pass the exact node in `targets` and set `waveforms: true` in the `RunToffee` request.

1. Get the exact pytest node ID, including any parameter suffix, from `cases.json`. For example, call `WaveInfo(test_case_name="testbenches/queue/tests/test_response.py::test_order")` for the signal catalog and recorded time range. `signal_query` supports dotted paths, `*`, `**`, `{a,b}`, and `/regex/`; use `signal_offset` and `signal_limit` to page through results.
2. The default selects applicable targeted or full-run evidence. Pass `run="results/<run-id>"` to inspect an exact archived run with current inputs. If multiple recordings are listed, pass the returned project-relative `waveform` path. If none are listed, check `waveform_errors`. Multiple instances of the same DUT package in one case prevent unique attribution. Preserve the original failure, use one independent instance of that package per case, and rerun the affected node to capture new evidence.
3. Choose exact paths from `signals` and pass `signal_groups` and a half-open window. Given the catalog response `catalog`, use `catalog.begin_time <= begin_time < end_time <= catalog.end_time + 1`. Use the upper bound to include changes at the last timestamp. Use recording timestamps and map log cycles to them using actual clock edges, handshakes, and transaction identity.

For example, pass the following arguments to `WaveInfo`, substituting actual node, signal, and time values. Include at least one signal each in `inputs` and `outputs`. For combinational logic, `clocks` can be empty. `internal` is optional. Select up to 32 signals across all groups, listing each path only once. `timeline` records the initial snapshot and subsequent changes at up to 512 timestamps in total. Changes at the same time share one `values` row, preserving X/Z.

```json
{
  "test_case_name": "testbenches/queue/tests/test_response.py::test_order",
  "signal_groups": {"clocks": ["TOP.clk"], "inputs": ["TOP.in_data"], "outputs": ["TOP.out_data"]},
  "begin_time": 80,
  "end_time": 131
}
```

`WaveInfo` reads the selected case recording without restarting simulation. The running workflow's `guide_doc/ut_waveform.md` and `guide_doc/ut_results.md` describe Bug evidence and review. When a targeted DesignWithPPA RTL check returns `rtl_debug.waveform`, pass that workspace-relative path as the required `waveform` argument to `InspectDesignWaveform`. Use the same signal-catalog and time-window parameters, omitting `test_case_name` and `run`.

Use `signal_metadata=true` for available declaration ranges, directions, types and enums. Exact bit and slice selections follow the HDL declaration, including ascending and negative indices and array dimensions. Search long captures with `events: [{signal: TOP.out_valid, event: rising}]` or `cycle: {clock_signal: TOP.clk, logged_cycle: 11, cycle_tolerance: 1}`. Together these require a transition at the candidate edge itself. Check transaction identity and take a separate bounded observation before citing evidence.

Adding `at_time` to an observation window returns a task-local `observation_id`. `UTProject(action="export_case")` can expand a draft entry containing `observation_id` and `analysis`, checking the original again before publishing full evidence. `ReviewUTCase` uses separate replay references for `replay_wave` and `record_reproduction`. Each task-local store retains its latest 128 entries. Query again after expiry or restart. Static files and offline commands require complete entries.

## Readers and browser viewers

Click **Wave** on a recording in the UCAgent workspace file browser. To locate it from `WaveInfo`, prepend the project directory to its project-relative `waveform` path, for example `ut_project/results/<run-id>/waveforms/main/dut-0.fst`. Browser viewing uses framework viewer metadata, independently of `WaveInfo`'s test-case and run validation.

| Recording | `WaveInfo` reader | Browser viewer |
| --- | --- | --- |
| FST / VCD | `pywellen>=0.25.7,<0.26` first, then `wavekit>=0.7.0,<0.8` | Surfer |
| FSDB | `wavekit>=0.7.0,<0.8.0` with Verdi `libNPI.so` | Verdi via Xpra |
| USDB | `dap` / `usdbaccess`; requires `UVD_HOME` and also searches `UVS_HOME/bin` | UVD via Xpra |

See the [Unit Testing: Simulators and Run Results](../02_usage/15_simulators.md) for compilation and recording setup. The CMD service launching Verdi or UVD needs access to the original recording and the viewer. Configure [Xpra](../02_usage/09_web_xpra.md) before opening it from the browser. See the [VCS guide](../02_usage/10_vcs.md) for NPI, licensing, and FSDB databases and [UVS](../02_usage/15_simulators.md#uvs) for USDB tooling and databases.

The full framework and application requirements install both readers. Standalone ToffeeUT supports `ucagent-toffee-ut[pywellen]` or `ucagent-toffee-ut[wavekit]`; the former uses `pylibfst` for FST declaration ranges. Plugin startup does not require both readers. The decoder checks versions and imports per format and falls back only for unavailable dependencies during open. Parse failures, absent signals, invalid windows or changed files are errors. No other file, instance or run is substituted. Offline commands use the default order.

```yaml
runtime_options:
  ut_waveform_readers:
    fst: [pywellen, wavekit]
    vcd: [wavekit]
```

Omitted formats retain the default order; a single entry pins the reader. Only `fst` and `vcd` accept overrides, each a nonempty list without duplicates. `WaveInfo`, CASE export, checkers, replay and `InspectDesignWaveform` use this policy per task.

## Viewer Entry Points and Metadata

Open a ToffeeUT `report.md` in UCAgent Web and click **打开波形并定位** (open focused waveform). `export_case` publishes the verified signals and window with the CASE. For example, `[4,16)` with `at_time=9` opens at `start=4`, `end=15`, `cursor=9`. A point observation selects just that timestamp. The signed sibling `.json` next to each delivered capture stores viewer settings only. A capture without observations opens in the default view. The file browser's **Wave** button reuses the same settings.

Published recordings use `waveform-<CASE directory name>.<extension>`, for example `waveform-BUG-001-CASE-001-repeated-pulse.fst`. Multiple captures in one CASE add `-1`, `-2`, etc. before the extension. Long names retain a prefix and a short digest to leave room for the sibling `.json`.

For a review, select the replay observation with `replay_wave` and submit it with `record_reproduction`. In-project publication adds `waveform-<CASE directory name>-reproduce.<extension>` and its viewer settings to the original CASE and links the replay view from `reproduce.md`. Isolated reviews keep their replay views in `review/waveforms/<replay-id>/<CASE>/`. If the review relies solely on the original observation, open it from `report.md`.

To share the run's view before publication, use `UTProject(action="focus_wave", observation_id=...)`. It rechecks the observation and write permissions and preserves existing viewer settings.

The browser obtains configured extensions from `GET /api/waveform/viewers`. When you open a recording, it posts a workspace-relative path, for example `{"waveform_file":"waves/a.fst"}`, to `POST /api/waveform/metadata`. The service creates the sibling `a.fst.json` only if it is absent, preserves existing valid settings, and returns a viewer link at `/wave/?meta=<workspace-relative JSON path>`. Each link identifies the actual recording without substituting another run or format.

Metadata uses `schema_version: 1` and includes the sibling `waveform_file` name, `signals`, `source_files`, and `dut_python_path`. Use an empty list for unknown associated sources and `null` for an unknown DUT Python entry. File paths are relative to the JSON directory and must stay inside the workspace after resolving symlinks. Optional `test_file` and `test_case` identify the file and exact test node. When a time window is present, `start`, `end`, and `cursor` use nonnegative decimal strings in native timestamps to avoid JavaScript integer rounding. Metadata is capped at 1 MiB and 64 distinct signals.

The `integrity_hmac` binds metadata to its content and workspace-relative path. `WaveInfo` does not create viewer JSON. The workspace's absolute path selects a key under the service user's `~/.ucagent/waveform_keys/`. CMD verifies the signature before routing the viewer, returning Surfer settings, or creating an Xpra session. Moving a directory can invalidate the original link and signature; the relative link still identifies the raw recording in an archive. Use `prepare-review` to generate local links for an isolated reviewer. Published CASEs include viewer settings in their file digests: restore the originals if damaged or missing. Only for ordinary viewing, back up and move aside the invalid sibling JSON before creating a new viewer entry. Viewer metadata does not replace `WaveInfo`'s verification of the run, case, and artifact.

## Configure Viewers

Viewers are configured by extension under `cmd_api.waveform_viewers`. For example:

```yaml
cmd_api:
  waveform_viewers:
    fst:
      kind: web
      url: /surfer/
    fsdb:
      kind: xpra
      script: verdi/launch_verdi.py
      args: ["--meta", "{wave_meta}", "--verdi", "verdi"]
      env: {}
      idle_timeout: -1
```

`kind: web` selects a same-origin viewer path bounded by `/`, without a query string. Surfer reads the verified settings from `GET /api/waveform/metadata?meta=...`, opens the recording, and restores signals, window, and cursor.

For `kind: xpra`, GET validates the metadata and shows the launch page. The page posts `{"wave_meta":"waves/a.fsdb.json"}` to `POST /api/xpra/sessions`; CMD verifies the metadata again and starts the program from service configuration. Identical viewer settings can reuse a live session. Relative `script` paths resolve under the running package's `ucagent/scripts/`; Python scripts use CMD's Python interpreter. CMD replaces `{wave_meta}` in the arguments with the verified absolute JSON path. Set the process environment with `env` and use `-1` or an integer from `1` to `4294967` seconds for `idle_timeout`. Restart the UCAgent process running CMD after editing the configuration file.

## Surfer Buses and Rebuilding

Multi-bit digital signals display as collapsed buses. Expand a bus to inspect individual bits with their original indices and X/Z values. FST recordings with ARRAY, ENUM, or PACK hierarchy attributes are converted to VCD for Surfer in the browser; the original recording in the workspace stays intact.

The bundled Surfer uses [upstream commit `3ab79e7`](https://gitlab.com/surfer-project/surfer/-/tree/3ab79e7220f937cb3fadf1117f15d344e5f7e990); the source patch and license are under `ucagent/scripts/surfer/`. Initialize the submodules at that revision (`instruction-decoder` at `02bdcbfd5663a72e4a0b1b9d54519412d417fab1` and `f128` at `e60de395f0d6454c1dc546b87f06a6358425b6b6`) and keep `Cargo.lock`. To rebuild, use Rust 1.90+, the `wasm32-unknown-unknown` target, `patch`, and `wasm-bindgen-cli 0.2.113`:

```bash
python ucagent/scripts/surfer/rebuild.py --source /absolute/path/to/surfer
```

The script checks dependencies and tool versions and updates the JS/WASM bundle and integrity digests. Use `--wasm-bindgen` to select the executable or `--output` to target an existing preview asset directory. With Playwright Chromium/WebKit installed, exercise VCD/FST loading, time window, cursor, and bus expansion:

```bash
UCAGENT_RUN_SURFER_BROWSER_TESTS=1 python -m pytest -q tests/test_surfer_metadata_browser.py
```

Set `UCAGENT_SURFER_CHROMIUM_EXECUTABLE` to use an installed Chrome.

## Test the Xpra Viewer Without Verdi

`tests/fixtures/fake_verdi.py` exercises CMD, Xpra, Tcl arguments, and browser interaction using a test fixture without decoding real FSDB. Install Xpra, its HTML5 client assets, Xvfb, Python Tk, and the project's test dependencies, then run:

```bash
UCAGENT_RUN_WAVE_XPRA_INTEGRATION=1 python -m pytest -q tests/test_waveform_xpra_runtime.py
```

To check actual browser rendering, signal and time placement, and reconnects, start the fixture service and use the test password from its private info file:

```bash
python tests/test_waveform_xpra_runtime.py --serve --host 127.0.0.1 --port 8765 --info /tmp/wave-xpra-info.json
```

```bash
export UCAGENT_WAVE_XPRA_URL=http://127.0.0.1:8765
export UCAGENT_WAVE_XPRA_PASSWORD='<password from the private info file>'
export UCAGENT_WAVE_XPRA_ARTIFACTS=/tmp/wave-xpra-screenshots
python -m pytest -q tests/test_waveform_xpra_browser.py
```

Set `UCAGENT_XPRA_CHROMIUM_EXECUTABLE` to use an installed Chrome. Real FSDB decoding and Verdi-version compatibility still require the corresponding runtime environment.

See the [v2.3.2 documentation](https://github.com/XS-MLVP/UCAgent/blob/v2.3.2/docs/content/03_develop/10_waveform_analysis.en.md) for historical replay, reader registration, and Bug document examples.
