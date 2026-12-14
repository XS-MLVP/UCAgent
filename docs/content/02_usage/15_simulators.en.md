
# Unit Testing: Simulators and Run Results

Unit testing uses Picker to build the native DUT and Toffee's managed pytest runner to run the cases. Follow the [installation guide](../01_start/00_installation.md) to set up the toolchain. Picker, UCAgent, and the generated DUT package need matching Python environments and native libraries.

| Simulator | Main input | Picker access mode | Waveforms | Native code coverage |
| --- | --- | --- | --- | --- |
| Verilator | Verilog/SystemVerilog | `mem_direct` | FST | DAT with physical-line review and exact point deltas |
| [VCS](10_vcs.md) | Verilog/SystemVerilog | `dpi` | FSDB | VDB with cumulative metrics and source locations for line misses only |
| [GSim](#gsim) | One complete FIRRTL `.fir` circuit | `mem_direct` | Depends on the DUT package's recording interface | Current Picker does not export native code coverage |
| [UVS](#uvs) | Verilog/SystemVerilog | `dpi` | USDB | Per-instance CDB, summarized by `uvcov` |

Managed runs collect exact case outcomes and functional coverage the same way for all four backends. Verilator and VCS require physical-line coverage review by default. UVS statement, condition, toggle, and FSM metrics do not count as physical-line data.

## Select and Build the DUT

Use `--application toffee-ut:ut`. With no selected backend or compiled package, the default is Verilator. The build environment needs `picker`, `verilator`, and the compiler toolchain; native coverage processing also needs `verilator_coverage`. Supported Verilator versions and array/struct requirements depend on the installed Picker release; check its [compatibility guide](https://github.com/XS-MLVP/picker/blob/master/doc/en/reference/compatibility.md). You can register a build recipe in the file passed to `--config`, for example:

```yaml
runtime_options:
  ut_native_build_recipe:
    simulator: verilator
    source_file: Alu/rtl/Alu.sv
    top: AluCore
    filelist: [Alu/rtl/Decoder.sv]
    include_dirs: [Alu/include]
```

The example DUT is `Alu`, but the top module in the main source is `AluCore`, so the recipe sets `top` explicitly. New projects default to the DUT name. All paths are relative to the prepared task workspace. List additional `.v` or `.sv` sources individually in `filelist` and header search directories in `include_dirs`. Omit both for a single file with no extra includes.

Call `BuildToffeeDUT()` without overrides to use the registered recipe. You can also set `runtime_options.ut_simulator` and then supply inputs to `BuildToffeeDUT`. To reuse a compiled package, set `runtime_options.ut_dut_package` to its workspace-relative directory; any explicitly selected simulator must match the package. After changing simulators, RTL, or build inputs, rebuild in a fresh workspace or archive the old package first. The tool does not overwrite an existing package.

From [Web Master](07_web_master.md), import the RTL and specification, select a backend under **Picker Simulator**, compile, and launch with **UT**. If a backend is disabled, check the Master process's `PATH` and click **Refresh**. Compilation, execution, and viewing can run in different environments; configure the tools, libraries, and licenses where they are used.

## GSim

Put `gsim` on `PATH`. Provide one complete `.fir` with the FIRRTL `circuit` name as the top. In Web Master, mark the file as **Main RTL**. The build uses `mem_direct` without SystemVerilog filelists, includes, or macros.

[GSim's own `--trace-fst`](https://github.com/OpenXiangShan/gsim/blob/a0ccf4beecaf6e059ad696df8a6b276b3478609e/src/main.cpp#L149-L154) enables FST support in the generated C++ model. The [Picker v3.1.1 GSim wrapper](https://github.com/XS-MLVP/picker/blob/v3.1.1/template/lib/dut_base.cpp#L512-L514) leaves `SetWaveform` unwired, so supplying an `.fst` filename does not make the exported DUT package record. This is a source reference to the audited release, not a requirement to install that version; recording behavior may differ in other releases. For `RunToffee` to publish per-case FST recordings, a trace-capable package must implement `SetWaveform`, return `fst` from `GetWaveFormat()`, and actually write the file. The recordings are then available to `WaveInfo` and Surfer. Case outcomes and functional coverage are still retained without a recording. Use a trace-capable build if the task requires waveform evidence.

## UVS

Picker v3.1.1 uses `UVS_HOME` and `UVD_HOME` in its [UVS build configuration](https://github.com/XS-MLVP/picker/blob/v3.1.1/template/lib/cmake/uvs.cmake); check the matching configuration for other installed releases. Put `uvs` on `PATH` and configure site licensing. The runtime needs `uvcov` for native coverage, which can be in `$UVS_HOME/bin`. USDB queries require `UVD_HOME` and look for `dap` and `usdbaccess` in the `bin` directories of `UVD_HOME` and `UVS_HOME`. Real-valued variables are excluded from digital signal analysis. Browser viewing requires `uvd`, `usdbaccess`, and [Xpra](09_web_xpra.md) in the CMD service environment. If the design database is ambiguous, use `--dbdir` in `cmd_api.waveform_viewers.usdb.args` to select a design database directory containing `ddb.db` inside the workspace.

UVS needs the design CDB at the original absolute path recorded when the DUT was compiled. Compile in the workspace where cases will run, and rebuild at the destination after moving it. Master rejects UVS launch with an archived workspace. Set `launch.default_args.use_zip_workspace: false` in `~/.ucagent/setting.yaml` and make the shared workspace available to child Agents at the same absolute path.

## Find the Current Run's Evidence

Call `RunToffee()` for full-run results (it can reuse an applicable completed run), or pass exact pytest node IDs as `targets`. The fixture calls `toffee_register_dut(dut)` before advancing simulation and `Finish()` at teardown. See the [VCS guide](10_vcs.md) for VCS instance construction and coverage setup.

| Artifact under the project's `results/<run-id>/` (default project directory: `ut_project/`) | Contents |
| --- | --- |
| `cases.json`, `junit.xml`, `stdout.log`, `stderr.log` | Exact nodes, outcomes, phases, and failure diagnostics |
| `receipt.json`, `manifest.json` | Completed execution: selection, inputs, and artifact identities |
| `attempt.json` | An unsuccessful execution without a receipt; inspect its status and logs before rerunning |
| `coverage_reports` returned by `RunToffee` | Project-relative paths to available functional coverage, Verilator coverage HTML, or `vendor-coverage.html` and `native-viewers.html` for VCS/UVS |
| `waveforms/` | Completed per-case recordings |

Preview Markdown in the current workspace's file area or use **Open in browser** for HTML. Match reports to the current run and exact case node. Stage completion alone does not establish that every DUT case passed. See [Waveform Analysis and Viewers](../03_develop/10_waveform_analysis.md) for signal queries and browser viewing.
