
# ToffeeUT simulators and build recipes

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

Depending on how you build or reuse the DUT package, choose one of three paths:

- **Use the registered recipe**: Call `BuildToffeeDUT()` directly without passing override arguments.
- **Select only the simulator**: Set `runtime_options.ut_simulator` and pass the build inputs directly to `BuildToffeeDUT`.
- **Reuse an existing package**: Set `runtime_options.ut_dut_package` to the workspace-relative path of the compiled package directory (if a simulator is also configured explicitly, it must match the package).

Because `BuildToffeeDUT` does not overwrite an existing package, rebuild in a fresh workspace or archive the old package first whenever you switch simulators or change RTL or build inputs.

Inspection checks the main file, dependencies and include directories of a registered recipe. With explicit `ut_rtl_dirs`, `outside_review_count` and `outside_review_files` report the count and examples of build sources outside review scope. Compilation stays in the DUT build stage. For `UT_BUILD_TIMING_REQUIRED`, confirm delay semantics before enabling `timing: true` in the Verilator recipe. Keep logs and archive partial output before rebuilding.

In [Web Master](07_web_master.md), open **Launch**, choose `toffee-ut:ut` and select the RTL, requirements and supporting files. Set **Config Path** to a business configuration containing `runtime_options.ut_simulator` or `runtime_options.ut_native_build_recipe`. Tag an in-source configuration as **Config**. Click **Launch Task**. The workflow builds the DUT with `BuildToffeeDUT`. Provide the tools, libraries and licenses in each environment used for building, running or viewing.

## GSim

Ensure `gsim` is on `PATH` and provide a complete `.fir` file using the FIRRTL `circuit` name as the top module (mark this file as **Main RTL** in Web Master). The build uses `mem_direct` without SystemVerilog filelists, include directories, or macros.

While [GSim's own `--trace-fst`](https://github.com/OpenXiangShan/gsim/blob/a0ccf4beecaf6e059ad696df8a6b276b3478609e/src/main.cpp#L149-L154) enables FST support in the generated C++ model, the [Picker v3.1.1 GSim wrapper](https://github.com/XS-MLVP/picker/blob/v3.1.1/template/lib/dut_base.cpp#L512-L514) leaves `SetWaveform` unwired (behavior may vary in other Picker releases), so passing an `.fst` filename alone will not record waveforms.

For `RunToffee` to save per-case FST recordings (viewable with `WaveInfo` and Surfer), the exported DUT package must implement `SetWaveform`, return `fst` from `GetWaveFormat()`, and write out the file. Case outcomes and functional coverage are still collected without waveforms; if your task requires waveform evidence, rerun with a trace-capable build.

## UVS

- **Compilation and environment**: Picker v3.1.1 uses `UVS_HOME` and `UVD_HOME` in its [UVS build configuration](https://github.com/XS-MLVP/picker/blob/v3.1.1/template/lib/cmake/uvs.cmake) (check the matching file for other Picker versions). Put `uvs` on `PATH` and configure site licensing.
- **Coverage and USDB queries**: Native coverage collection requires `uvcov` in the runtime environment (typically under `$UVS_HOME/bin`). USDB queries require `UVD_HOME` and locate `dap` and `usdbaccess` in the `bin` directories of `UVD_HOME` and `UVS_HOME` (real-valued variables are excluded from digital signal analysis).
- **Browser viewing**: Opening UVD in the browser requires `uvd`, `usdbaccess`, and [Xpra](09_web_xpra.md) in the CMD service environment. If multiple design databases match, pass `--dbdir` in `cmd_api.waveform_viewers.usdb.args` to select the directory containing `ddb.db` inside the workspace.

UVS resolves the design CDB using the original absolute path recorded at compile time, so compile in the workspace where tests will run and rebuild if you move it. Master rejects UVS launches with archived workspaces: set `launch.default_args.use_zip_workspace: false` in `~/.ucagent/setting.yaml` and expose the shared workspace at the same absolute path to child Agents.

## Check simulator outputs {#find-the-current-runs-evidence}

Call `RunToffee()` for full-run results (it can reuse an applicable completed run), or pass exact pytest node IDs as `targets`. The fixture calls `toffee_register_dut(dut)` before advancing simulation and `Finish()` at teardown. See the [VCS guide](10_vcs.md) for VCS instance construction and coverage setup.

Read `coverage_reports` in the `RunToffee` result for the actual report paths, relative to the project root. In addition to functional coverage, Verilator can generate native coverage HTML, while VCS and UVS can generate `vendor-coverage.html` and `native-viewers.html`. Click **Open in browser** in the web workspace to view HTML.

Use [the run receipt and logs](../04_case/toffee_ut/project.md#run-files) to confirm the selection and input revision. To check an output, [inspect the test waveform](../04_case/toffee_ut/waveforms.md).
