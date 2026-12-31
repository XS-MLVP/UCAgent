from ..base import Backend


BACKEND = Backend(
    name="verilator",
    compile_command=(
        "verilator", "--binary", "--timing", "--timescale", "1ns/1ps", "--assert",
        "--trace", "--coverage-user", "--coverage-line", "--coverage-branch",
        "--coverage-toggle", "--coverage-expr", "--coverage-fsm", "--coverage-per-instance",
        "-Wno-fatal", "-j", "4", "-MAKEFLAGS", "OPT_FAST=-O0 VM_PARALLEL_BUILDS=0",
        "{compile_args}", "-o", "{simv}",
    ),
    run_command=(
        "{simv}", "+UVM_TESTNAME={test_name}", "+verilator+seed+{seed}",
        "+UVM_VERBOSITY=UVM_MEDIUM", "+verilator+coverage+file+{coverage_dir}",
    ),
    compile_flags=("--top-module", "tb_top", "-DUVM_NO_DPI"),
    coverage_executable="verilator_coverage",
    coverage_file="coverage.dat",
    guidance=(
        "优先按协议握手采样。对无时钟、无握手的组合接口，可在 interface 中声明 event sample_done，"
        "在接口函数 notify_sample() 内执行 -> sample_done;。Driver 待输出稳定后调用 vif.notify_sample()，"
        "并保持数据直到 Monitor 完成采样。Monitor 用 @(vif.sample_done) 等待。"
        "Verilator 5.054 不支持直接执行 -> vif.sample_done;。默认启用 UVM_NO_DPI，避免依赖 UVM DPI 后门。"
    ),
    version_pattern=r"Verilator (\d+\.\d+[.\w-]*)",
)
