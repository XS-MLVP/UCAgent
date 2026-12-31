from ucuvmgen.resources import uvm_home

from ..base import Backend


_METRICS = "line+cond+branch+tgl+fsm+assert"
BACKEND = Backend(
    name="vcs",
    compile_command=(
        "vcs", "-full64", "-sverilog", "-timescale=1ns/1ps",
        "-cm", _METRICS, "{compile_args}", "-o", "{simv}",
    ),
    run_command=(
        "{simv}", "-no_save", "+UVM_TESTNAME={test_name}", "+ntb_random_seed={seed}",
        "+UVM_VERBOSITY=UVM_MEDIUM",
        "-cm", _METRICS, "-cm_name", "{coverage_test_name}", "-cm_dir", "{coverage_dir}",
    ),
    compile_flags=("-top", "tb_top", "-CFLAGS", "-DVCS", str(uvm_home() / "src/dpi/uvm_dpi.cc")),
    coverage_executable="urg",
    coverage_file="coverage.vdb",
    guidance="VCS 使用 UVM 1.2 和 DPI。支持通过虚接口触发 event。需要跨后端运行时，优先按协议握手采样，组合接口可在接口函数内触发采样事件。默认波形为 VCD，勿依赖专用波形插件。",
    version_pattern=r"(?i)\b(?:compiler version|version)\s*:?\s*([A-Z]-[0-9]{4}\.[0-9]+[.\w-]*)",
)
