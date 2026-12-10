
# Unit Testing: Simulators and Run Results

Unit testing uses Picker to build the native DUT and Toffee's managed pytest runner to run the cases. Follow the [installation guide](../01_start/00_installation.md) to set up the toolchain. Picker, UCAgent, and the generated DUT package need matching Python environments and native libraries.

| Simulator | Main input | Picker access mode | Waveforms | Native code coverage |
| --- | --- | --- | --- | --- |
| Verilator | Verilog/SystemVerilog | `mem_direct` | FST | DAT with physical-line review and exact point deltas |
| [VCS](10_vcs.md) | Verilog/SystemVerilog | `dpi` | FSDB | VDB with cumulative metrics and locatable misses |
| [GSim](#gsim) | One complete FIRRTL `.fir` circuit | `mem_direct` | Depends on the DUT package's recording interface | Current Picker does not export native code coverage |
| [UVS](#uvs) | Verilog/SystemVerilog | `dpi` | USDB | Per-instance CDB, summarized by `uvcov` |

All four backends retain exact case outcomes and Toffee functional coverage. Verilator and VCS enable physical-line coverage review by default. UVS statement, condition, toggle, and FSM metrics do not count as physical-line data.

## Select and Build the DUT

Use `--application toffee-ut:ut`. Verilator is the default; make sure `verilator`, `verilator_coverage`, and the compiler toolchain are available. To use another backend, you can register a build recipe with `--config`, for example:

```yaml
runtime_options:
  ut_native_build_recipe:
    simulator: vcs
    source_file: Adder/Adder.v
    top: Adder
```

Input paths are relative to the task workspace. You can also set `runtime_options.ut_simulator` and then provide the inputs to `BuildToffeeDUT`. To reuse a compiled package, set `runtime_options.ut_dut_package` to its workspace-relative directory; the selected backend must match the package. Rebuild the DUT when switching backends.

From [Web Master](07_web_master.md), import the RTL and specification, select and compile the backend under **Picker Simulator**, and launch with **UT**. If a backend is disabled, check the Master process's `PATH` and click **Refresh**. Set vendor environment variables before starting the services that use them.

## GSim

Put `gsim` on `PATH`. Provide one complete `.fir` with the FIRRTL `circuit` name as the top. In Web Master, mark the file as **Main RTL**. The build uses `mem_direct` without SystemVerilog filelists, includes, or macros.

GSim itself supports `--trace-fst` to enable FST recording in the generated C++ model. Picker's current GSim wrapper does not wire up that interface, so supplying Picker with an `.fst` filename does not produce a trace. If a DUT package implements `SetWaveform` and advertises `fst` through `GetWaveFormat()`, `RunToffee` captures and publishes each case's FST through the same interface, and `WaveInfo` and Surfer can open it. When no capture is available, case outcomes and functional coverage are still retained. Use a trace-capable build if the task requires waveform evidence.

## UVS

Make `uvs` and `uvcov` available to UCAgent; `uvcov` can also be in `$UVS_HOME/bin`. Set `UVD_HOME` and `UVS_HOME` for `usdbaccess` and `dap`. Real-valued variables are excluded from digital signal analysis. Browser-based UVD runs on the server and requires `uvd` and [Xpra](09_web_xpra.md). You can use `--dbdir` in `cmd_api.waveform_viewers.usdb.args` to select a design database inside the workspace.

UVS needs the design CDB at the original absolute path recorded when the DUT was compiled. Compile in the workspace where cases will run, and rebuild at the destination after moving it. With Master, set `launch.default_args.use_zip_workspace: false` in `~/.ucagent/setting.yaml` so child Agents use the original shared workspace.

## Find the Current Run's Evidence

Call `RunToffee()` for the full selection, or pass exact pytest node IDs as `targets`. The fixture calls `toffee_register_dut(dut)` before advancing simulation and `Finish()` at teardown. See the [VCS guide](10_vcs.md) for VCS instance construction and coverage setup.

| Artifact under `ut_project/results/<run-id>/` | Contents |
| --- | --- |
| `cases.json`, `junit.xml`, `stdout.log`, `stderr.log` | Exact nodes, outcomes, phases, and failure diagnostics |
| `receipt.json`, `manifest.json` | Run selection, inputs, and artifact identities |
| Coverage links returned by `RunToffee` | Toffee functional coverage, Verilator native coverage, or `vendor-coverage.html` for VCS/UVS |
| `waveforms/` | Completed per-case recordings |

Preview Markdown in the current workspace's file area or use **Open in browser** for HTML. Match reports to the current run and exact case node. Stage completion alone does not establish that every DUT case passed. See [Waveform Analysis and Viewers](../03_develop/10_waveform_analysis.md) for signal queries and browser viewing.
