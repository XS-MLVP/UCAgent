
# Verify with VCS and Inspect Results

This guide uses `Adder` to show how to configure VCS, launch from Web Master, and inspect VDB coverage and FSDB recordings. Complete the [prerequisites](../01_start/00_installation.md) and prepare the RTL, specification, and model backend. For command-line tasks, choose `--application toffee-ut:ut` and set `simulator: vcs` in the [build recipe](15_simulators.en.md#select-and-build-the-dut).

## Configure the VCS Environment

This section assumes VCS, Verdi, and licensing are configured for your site, the UCAgent Python environment is active, and `picker`, `vcs`, and `verdi` are available in the current terminal. Picker also requires `VCS_HOME` and `VERDI_HOME` to point to the installations when compiling.

FSDB analysis uses wavekit and requires Verdi's NPI library, `libNPI.so`. Configure the actual installation path in the same Bash terminal used to start UCAgent:

```bash
export VCS_HOME=/path/to/vcs/version
export VERDI_HOME=/path/to/verdi/version
export WAVEKIT_NPI_LIB="$VERDI_HOME/share/NPI/lib/linux64/libNPI.so"
export LD_LIBRARY_PATH="$(dirname "$WAVEKIT_NPI_LIB")${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export GLIBC_TUNABLES=glibc.rtld.optional_static_tls=262144
```

| Setting | Purpose |
| --- | --- |
| `VERDI_HOME` | Verdi installation root; retain the existing value if your EDA environment already sets it correctly. |
| `WAVEKIT_NPI_LIB` | Explicit full path to `libNPI.so`. |
| `LD_LIBRARY_PATH` | Search paths for NPI and its dependencies, preserving existing entries. |
| `GLIBC_TUNABLES` | Reserve static TLS space for VCS dynamic libraries; set before starting Master/UCAgent. |

This is a common installation layout; use the actual `libNPI.so` location if yours differs. An explicit path is unnecessary when your existing environment already discovers NPI through `VERDI_HOME`. See [Waveform Inspection and Viewers](../03_develop/10_waveform_analysis.md) for further configuration details.

Review the configured values:

```sh
echo "WAVEKIT_NPI_LIB=$WAVEKIT_NPI_LIB"
echo "LD_LIBRARY_PATH=$LD_LIBRARY_PATH"
echo "GLIBC_TUNABLES=$GLIBC_TUNABLES"
```

Confirm that the paths match your installation.

Example terminal output:

```text
WAVEKIT_NPI_LIB=/path/to/verdi/version/share/NPI/lib/linux64/libNPI.so
LD_LIBRARY_PATH=/path/to/verdi/version/share/NPI/lib/linux64
GLIBC_TUNABLES=glibc.rtld.optional_static_tls=262144
```

Before viewing Verdi in your browser, complete the server-side setup in [Graphical Applications with Xpra](09_web_xpra.md).

## Launch VCS from Web Master

### Use a Shared Workspace for Local Runs

When Master and child Agents run as the same user on the same machine and you want to view results online, merge the following into `~/.ucagent/setting.yaml`, preserving existing `launch` settings:

```yaml
launch:
  default_args:
    use_zip_workspace: false
```

Child Agents use the Master's compiled workspace directly, preserving the actual run paths of recordings, coverage databases, and signed viewer metadata. Then start Master from the configured terminal:

```bash
ucagent --as-master-persist --as-master
```

Open `http://localhost:8800`. For remote deployment and authentication, see the [Web Master Guide](07_web_master.md). Running `export` in another terminal does not change an existing process's environment; coordinate running tasks before restarting the affected services.

### Compile and Start from the Launch Page

Follow [Master Mode](../01_start/04_master_mode.md) to import RTL and the specification, mark **Verification Needs**, and select the top module. Select **VCS** under **Picker Simulator** before compiling, then launch with **UT**. Recompile if you change simulators.

Launch automatically builds and runs the Picker command with `--sim vcs`, DPI access (`--rw dpi`), `-c`, and FSDB output. This preview is illustrative; you do not need to run it manually:

```bash
picker export /path/to/Adder.v --sim vcs --rw dpi \
  --sname Adder --tname Adder --tdir /path/to/workspace/ \
  -c -w /path/to/workspace/Adder/Adder.fsdb
```

![Select VCS, compile the DUT, and launch from the Launch page](resource/vcs_launch.png)

Compilation has succeeded in this screenshot, but **Launch Task** has not yet been clicked. The screenshot uses an archived workspace; with a shared workspace the launch command points to a local directory.

If you use Verdi 2024.09 or newer and the default PLI setup is incompatible with your installation, add `--verdi-mode modern` under **Picker Arguments** and recompile. See [Picker's VCS build configuration](https://github.com/XS-MLVP/picker/blob/v3.1.1/template/lib/cmake/vcs.cmake).

## Monitor Progress and Read Reports

Use **Task** to inspect the status and runtime output. Once the Agent registers, open it from **Dashboard** to inspect stages, artifacts, and console output. A stage can pass its checks even when DUT cases fail; use the current `cases.json` and case diagnostics to determine the outcomes.

![Stages, workspace files, and console output on the Agent page](resource/vcs_task_progress.png)

The screenshot shows the panel layout; unit test results are in `ut_project/results/` by default. In this workspace's file area, click **View** to preview Markdown or **Open in browser** for HTML. See [the current run's evidence](15_simulators.en.md#find-the-current-runs-evidence) for report and log paths. Per-case issues appear under `ut_project/docs/bugs/` by default; use their run and exact node ID to find the corresponding recording.

## Inspect VDB Coverage

Construct each fixture instance with `DUTClass(*toffee_ut_sim_args(DUTClass, *sim_args))`, call `toffee_register_dut(dut)` before reset, and call `Finish()` at teardown to finalize its private VDB in the run directory. After execution, the runner uses `urg` when it needs to merge multiple databases, then queries cumulative metrics and line misses locatable to source lines through the DUT package's `coverage/coverage` tool; branch and toggle misses are reported as cumulative counts.

Open `vendor-coverage.html` from `RunToffee` and follow its native viewer link to browse the VDB in Verdi. The button uses the absolute path recorded in the report; even if synchronization retains the database, the CMD service opening the viewer still needs access to that path. Use `CoverageInfo` for metrics and gaps in the task. Rerun changed cases by exact node ID, then call `RunToffee()` for full-run coverage. Review misses against this run's evidence and the basis for any exclusions.

## Inspect FSDB Waveforms

1. Get the run and exact case node from its CASE report or `cases.json`. Find the recording path in `cases.json` or in the `waveform` result from `WaveInfo`, then click **Wave** on the matching `.fsdb` in the workspace file area.
2. The default viewer starts server-side Verdi in Xpra. If prompted, use the current CMD/Master authentication entry.
3. Compare inputs, outputs, and expectations using clock edges and transaction context. A waveform timestamp is different from a test log's cycle count.

Wait for the test to finish writing the recording. Keep `*.daidir/simv.kdb` and the associated sources from the same build. Picker v3.1.1 passes `-kdb` to VCS automatically; this is version-specific behavior. Add it explicitly when invoking VCS directly, and check the build command for other Picker versions. With no database, the viewer can load associated Verilog/SystemVerilog sources. When multiple databases match, add `"--dbdir", "Adder/libDPIAdder.so.daidir"` before `"--"` in `cmd_api.waveform_viewers.fsdb.args` to select the correct directory inside the workspace.

When the viewer metadata includes a window and cursor, the launcher restores them in the FSDB's native time unit. If time-unit detection or Tcl startup fails, inspect the application's output and exit status in Xpra diagnostics.

![Verdi displaying RTL and the FSDB waveform in the browser](resource/vcs_waveform_result.png)

Viewer tools generate and sign `.fsdb.json`. Keep the recording and associated artifacts together. If moving the workspace invalidates the metadata, follow [Waveform Inspection and Viewers](../03_develop/10_waveform_analysis.md) to create an ordinary viewer entry from the original recording. After the task exits, use a CMD service that can access that workspace to open the viewer.

## Troubleshooting

| Symptom | Check first |
| --- | --- |
| VCS is disabled in Launch | Check `picker` and `vcs` in the Master's `PATH`; refresh after fixing the environment. |
| Compilation or simulation reports a license error | Check site licensing, service connectivity, and the exact error. |
| Native coverage is missing | Check `RunToffee` diagnostics and run logs: the Picker build needs `-c` and `coverage/coverage`, and the fixture must call `Finish()`. Merging multiple VDBs also requires `urg`. |
| WaveInfo cannot read FSDB | Check wavekit, the NPI path, and dynamic-library dependencies in the runtime environment; restart after changes. |
| FSDB analysis works but browser-based Verdi does not | Check `verdi`, licensing, and the [Xpra session diagnostics](09_web_xpra.md). |
| Design database is mismatched or ambiguous | Use the same build's FSDB, database, and sources. Select the correct database or rebuild as directed. |
| Reports or waveforms are missing | Confirm the workspace and run ID, whether tests finished and capture was enabled, and whether workspace archives or sync retained the run directory. |
