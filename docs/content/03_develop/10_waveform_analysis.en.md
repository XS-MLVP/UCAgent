
# Waveform tools and viewers

To trace a failed test to signal values, start with [Inspect a test waveform](../04_case/toffee_ut/waveforms.md). This page covers `WaveInfo` parameters, reader dependencies and web viewer settings.

## WaveInfo query parameters {#query}

By default, `RunToffee` attempts to record registered native DUTs that support recording. It publishes recordings under the project's `results/<run-id>/waveforms/` (the default project directory is `ut_project/`). Each case fixture calls `toffee_register_dut(dut)` before advancing simulation and calls `Finish()` at teardown. To capture again, pass the exact node in `targets` and set `waveforms: true` in the `RunToffee` request.

| Parameter | Values and constraints |
| --- | --- |
| `test_case_name` | Exact pytest node ID from `cases.json`, including any parameter suffix. |
| `run`, `waveform` | Defaults to an applicable targeted or full run. Use `results/<run-id>` for an archive whose inputs still match. If several recordings match, specify a project-relative path. |
| `signal_query`, `signal_offset`, `signal_limit` | Filter signals by dotted path, `*`, `**`, `{a,b}` or `/regex/` and page through results. |
| `signal_groups` | Use exact paths from `signals`. Include at least one signal each in `inputs` and `outputs`. For combinational logic `clocks` can be empty. `internal` is optional. Use up to 32 signals across groups, with no duplicate paths. |
| `begin_time`, `end_time` | Given the catalog response `catalog`, use a half-open window with `catalog.begin_time <= begin_time < end_time <= catalog.end_time + 1`. |

`timeline` captures the initial snapshot and subsequent changes at up to 512 timestamps, grouping same-timestamp changes into a single `values` row and preserving X/Z values. If multiple DUT instances of the same package inside one test prevent unique attribution, keep the original failure, adjust the fixture to use one independent instance per test, and recapture that node selectively.

`WaveInfo` reads the recording bound to a case without restarting simulation; bug evidence formats and review rules are defined in `guide_doc/ut_waveform.md` and `guide_doc/ut_results.md`. For DesignWithPPA, when a targeted RTL check returns `rtl_debug.waveform`, pass that workspace-relative path as the required `waveform` argument to `InspectDesignWaveform` using the same signal-catalog and time-window parameters (omit `test_case_name` and `run`).

- **Declaration metadata**: Pass `signal_metadata=true` to retrieve declaration ranges, directions, types, and enums; single-bit and slice queries follow the HDL indices, preserving ascending/negative indices and array dimensions.
- **Searching long traces**: Narrow candidates with `events: [{signal: TOP.out_valid, event: rising}]` or `cycle: {clock_signal: TOP.clk, logged_cycle: 11, cycle_tolerance: 1}` (providing both requires a transition on the candidate edge itself), confirm transaction identity, and then take a bounded window as evidence.
- **Cycle-accurate joint search (`cycle_search`)**: Evaluate four-state compound conditions `where` (`all`/`any` nested up to 4 levels and 16 leaves; operators `equals`/`not_equals`/`signal_eq`/`signal_neq`/`has_xz`/`known`) on aligned clock edges (`clock_signal`, `clock_edge` as `rising`/`falling`, `sample_phase` as `pre_edge`/`post_edge`, `cycle_origin`, `[start_cycle, end_cycle)`). `match_mode` aligns with `toffee.ConditionMode` (`each_sample` by default, `enter` for False-to-True entries, `change` for True/False transitions with `matched`; `enter` and `change` require `where`), paging up to `limit` 100 entries via `next_start_cycle` with predecessor priming for seamless continuation. Mutually exclusive with `events`, `cycle`, explicit time windows, and `statistics`; returns `confirmed: false` (evidence still requires an explicit `WaveInfo` window).
- **Paired cycle comparison (`WaveDiff`)**: Read-only tool comparing `baseline` and `target` run-bound recordings on aligned clock occurrences (`clock_signal`, optional `target_clock_signal`, `cycle_origin_baseline`/`cycle_origin_target`, `sample_phase`). Accepts up to 32 equal-width signals or `{baseline, target}` pairs, `ignore_signals` (omitted from divergence checks while retained in snapshots; cannot ignore all signals), `context_cycles` (default 2, max 8), and `max_divergences` (default 16, max 64). Returns `diverged` (with `first_divergence`, `context_window`, and `next_start_cycle`), `identical`, or `length_mismatch`; returns `confirmed: false`.
- **Observation handles**: Adding `at_time` to a window query returns a task-local `observation_id`. `UTProject(action="export_case")` expands a draft's `observation_id` and `analysis` and rechecks the original capture before publishing full evidence, while `ReviewUTCase` uses separate replay references for `replay_wave` and `record_reproduction`. Each task-local store keeps its latest 128 entries (re-query after expiry or restart); static files and offline commands require complete entries.

## Readers and browser viewers

Click **Wave** on a recording in the UCAgent workspace file browser. To locate it from `WaveInfo`, prepend the project directory to its project-relative `waveform` path, for example `ut_project/results/<run-id>/waveforms/main/dut-0.fst`. Browser viewing uses framework viewer metadata, independently of `WaveInfo`'s test-case and run validation.

| Recording | `WaveInfo` reader | Browser viewer |
| --- | --- | --- |
| FST / VCD | `pywellen>=0.25.7,<0.26` first, then `wavekit>=0.7.0,<0.8` | Surfer |
| FSDB | `wavekit>=0.7.0,<0.8.0` with Verdi `libNPI.so` | Verdi via Xpra |
| USDB | `dap` / `usdbaccess`; requires `UVD_HOME` and also searches `UVS_HOME/bin` | UVD via Xpra |

See [Simulators and build recipes](../02_usage/15_simulators.md) for compilation and recording setup. The CMD service launching Verdi or UVD needs access to the original recording and the viewer. Configure [Xpra](../02_usage/09_web_xpra.md) before opening it from the browser. See the [VCS guide](../02_usage/10_vcs.md) for NPI, licensing, and FSDB databases and [UVS](../02_usage/15_simulators.md#uvs) for USDB tooling and databases.

The full framework and application requirements install both readers. Standalone ToffeeUT supports `ucagent-toffee-ut[pywellen]` or `ucagent-toffee-ut[wavekit]`; the former uses `pylibfst` for FST declaration ranges. Plugin startup does not require both readers. The decoder checks versions and imports per format and falls back only for unavailable dependencies during open. Parse failures, absent signals, invalid windows or changed files are errors. No other file, instance or run is substituted. Offline commands use the default order.

```yaml
runtime_options:
  ut_waveform_readers:
    fst: [pywellen, wavekit]
    vcd: [wavekit]
```

Omitted formats retain the default order; a single entry pins the reader. Only `fst` and `vcd` accept overrides, each a nonempty list without duplicates. `WaveInfo`, `WaveDiff`, CASE export, checkers, replay and `InspectDesignWaveform` use this policy per task.

## Viewer Entry Points and Metadata

Open a ToffeeUT `report.md` in UCAgent Web and click **打开波形并定位** (open focused waveform). `export_case` publishes the verified signals and window with the CASE. For example, `[4,16)` with `at_time=9` opens at `start=4`, `end=15`, `cursor=9`. A point observation selects just that timestamp. The signed sibling `.json` next to each delivered capture stores viewer settings only. A capture without observations opens in the default view. The file browser's **Wave** button reuses the same settings.

Published original captures use `waveform-<CASE directory name>.<extension>`, for example `waveform-BUG-001-CASE-001-repeated-pulse.fst`. Multiple captures in one CASE add `-1`, `-2`, etc. before the extension. Long names retain a prefix and a short digest to leave room for the sibling `.json`.

For a review, select the replay observation with `replay_wave` and submit it with `record_reproduction`. In-project publication adds `waveform-<CASE directory name>-reproduce.<extension>` and its viewer settings to the original CASE and links the replay view from `reproduce.md`. Isolated reviews keep their replay views in `review/waveforms/<replay-id>/<CASE>/`. If the review relies solely on the original observation, open it from `report.md`.

To share the run's view before publication, use `UTProject(action="focus_wave", observation_id=...)`. It rechecks the observation and write permissions. If the viewer configuration already exists, the call fails without overwriting it; open the existing configuration in the workspace and navigate to the timestamp returned in the diagnostic.

The browser fetches configured extensions from `GET /api/waveform/viewers`. When you open a recording, it posts a workspace-relative path (such as `{"waveform_file":"waves/a.fst"}`) to `POST /api/waveform/metadata`. The service generates the sibling `a.fst.json` only if missing, preserves existing valid settings, and returns `/wave/?meta=<workspace-relative JSON path>`—each link stays bound to that recording without switching runs or formats.

Metadata structure and constraints:

- **Schema (`schema_version: 1`)**: Holds the sibling `waveform_file` name, `signals`, `source_files`, and `dut_python_path` (empty list when sources are unknown, `null` when the DUT Python entry is unknown), plus optional `test_file` and `test_case`. File paths are relative to the JSON directory and must remain inside the workspace after resolving symlinks.
- **Precision and size limits**: Time-window `start`, `end`, and `cursor` values use non-negative decimal strings in native timestamps to avoid JavaScript integer rounding. Metadata is capped at 1 MiB and 64 distinct signals.
- **Signing and verification**: `integrity_hmac` binds the metadata content and workspace-relative path using a key selected from `~/.ucagent/waveform_keys/` by absolute workspace path (`WaveInfo` never writes viewer JSON). CMD verifies the signature before routing the viewer, returning Surfer settings, or starting an Xpra session.
- **Moves and recovery**: Moving a directory can invalidate the link and signature, though the relative link still identifies the raw recording in an archive; use `prepare-review` to generate local links for an isolated reviewer. Published CASEs protect viewer settings under their file digests (restore originals if damaged or missing); for ordinary viewing only, back up and move aside a broken sibling JSON before recreating the viewer entry. Viewer metadata never replaces `WaveInfo` verification of the run, case, or artifact.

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

For `kind: xpra`, GET validates the metadata and renders the launch page; when the page posts `{"wave_meta":"waves/a.fsdb.json"}` to `POST /api/xpra/sessions`, CMD re-verifies the metadata and starts the configured viewer (reusing an active session when settings match).

Relative `script` paths resolve under the running package's `ucagent/scripts/`, Python scripts run with CMD's Python interpreter, and `{wave_meta}` is replaced with the verified absolute JSON path. Configure environment variables via `env` and set `idle_timeout` to `-1` or an integer from `1` to `4294967` seconds; restart the CMD UCAgent process after editing the configuration.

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
