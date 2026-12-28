"""Exercise the Formal source-to-proof contract without requiring a licensed EDA installation."""
from pathlib import Path

import pytest

from formal.checkers.formal import (
    CoverageAnalysisChecker, EnvironmentAnalysisChecker, FormalSpecJsonChecker,
    PropertyStructureChecker, ScriptGenerationChecker,
)
from formal.plugin import get_plugin
from formal.preparation import formal_context
from formal.skills.lib import formal_tools
from formal.skills.lib.formal_paths import FormalPaths
from formal.skills.lib.models import FormalRecords
from ucagent.core.workspace.preparation import preparation_manifest
from ucagent.runtime.workspace_preparation import PreparationJob


def make_records(task):
    """Supply a meaningful comparison, an assumption and a cover in one specification."""
    points = [
        dict(id="CK-RECOVER", style="Comb", description="Recover valid data", sva_body="!x || y == 1'b1;"),
        dict(id="CK-LEGAL", style="Assume", description="Legal input", sva_body="x == 0;"),
        dict(id="CK-REACH", style="Cover", description="Reach output", sva_body="y == 1;"),
    ]
    groups = [
        dict(id=f"FG-{name}", functions=[dict(id=f"FC-{name}", check_points=[point])])
        for name, point in zip(("CHECK", "API", "COVERAGE"), points, strict=True)
    ]
    records = FormalRecords(dut="Block", spec=dict(function_groups=groups))
    paths = FormalPaths(workspace=str(task), dut="Block", out="formal_test")
    formal_tools.save_records(paths.records_yaml, records)
    return paths


def test_formal_staged_selection_controls_references_wrapper_and_tcl(tmp_path):
    """A conflicting misc RTL and README must never replace the marked nested inputs."""
    source, task = tmp_path / "source", tmp_path / "task"
    files = {
        "rtl/Block.v": ("main_verilog", "module Block(input logic [7:0] x, b, output logic [7:0] y, z); endmodule"),
        "rtl/helper $1.sv": ("rtl_extra", "module Helper; endmodule"),
        "inc/common.svh": ("rtl_extra", "// header"),
        "needs.md": ("requirement", "design requirements"),
        "Block.v": ("misc", "module Block(input wrong); endmodule"),
        "README.md": ("misc", "wrong requirements"),
    }
    for name, (_, text) in files.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    categories = {name: role for name, (role, _) in files.items()}
    job = PreparationJob(get_plugin().workflows[0], source, task, "Block", {}, selected_paths=list(files),
                         source_categories=categories, source_manifest=preparation_manifest(source))
    job.execute()
    assert not job.error, job.error
    context = formal_context(None, {"WORKSPACE": str(task), "DUT": "Block", "OUT": "formal_test"})
    assert set(context["FORMAL_INPUTS"]) == {"Block/rtl/Block.v", "Block/rtl/helper $1.sv", "Block/inc/common.svh", "Block/needs.md"}
    paths = make_records(task)
    checker = PropertyStructureChecker("Block").set_workspace(task)
    passed, result = checker.do_check()
    assert passed, result
    for path in (paths.checker, paths.wrapper):
        text = Path(path).read_text()
        assert "wrong" not in text
        assert all(f"logic [7:0] {name}" in text for name in ("x", "b", "y", "z"))
    tcl = Path(paths.tcl).read_text()
    assert "Block/rtl/Block.v" in tcl and r"Block/rtl/helper \$1.sv" in tcl
    assert 'Block/Block.v' not in tcl and "common.svh" not in tcl
    (task / "Block/rtl/Block.v").unlink()
    assert not checker.do_check()[0]


@pytest.fixture
def proof(tmp_path, monkeypatch):
    """Replace only the FormalMC executable, keeping the real renderer, parser and checkers."""
    dut = tmp_path / "Block/Block.sv"
    dut.parent.mkdir()
    dut.write_text("module Block(input x, output y); assign y=x; endmodule")
    paths = make_records(tmp_path)
    logs = []
    def execute(cmd, exec_dir, timeout, on_start):
        """Create only the artifacts explicitly requested by this test."""
        log = logs.pop(0)
        if log is not None:
            Path(paths.log).write_text(log)
            Path(paths.fanin).parent.mkdir(exist_ok=True)
            Path(paths.fanin).write_text("Nets: 2/2 100.0%")
        return True, "", "", ""
    monkeypatch.setattr(formal_tools, "run_formal_command_sync", execute)
    return paths, logs, ScriptGenerationChecker("Block").set_workspace(tmp_path)


ASSERTED = "1 Block_wrapper.u_checker.A_CK_RECOVER : Pass\n"
COVERED = "2 Block_wrapper.u_checker.C_CK_REACH : Pass\n"


@pytest.mark.parametrize("body", ["", "    ", "// missing", "/* missing */ ;", " 1'b1 ;", "(1'b1);", "1'b1; // TODO"])
def test_formal_rejects_placeholder_bodies(proof, body):
    """A comment or spaced placeholder cannot implement a check point."""
    paths, _, script = proof
    records = formal_tools.load_records(paths.records_yaml)
    records.spec.function_groups[0].functions[0].check_points[0].sva_body = body
    formal_tools.save_records(paths.records_yaml, records)
    assert not PropertyStructureChecker("Block").set_workspace(paths.workspace).do_check()[0]
    assert not script.do_check()[0]


@pytest.mark.parametrize("bad", [
    ASSERTED, COVERED, "", COVERED + ASSERTED + ASSERTED,
    ASSERTED + COVERED.replace("Pass", "Undec"), COVERED + ASSERTED.replace("Pass", "Unknown"),
    ASSERTED + COVERED.replace("Block_wrapper", "Wrong_wrapper"),
    ASSERTED + COVERED + "blackboxes: 1\n",
])
def test_no_partial_or_invalid_proofs(proof, bad):
    """Every expected assertion and cover needs one conclusive result for this DUT."""
    paths, logs, script = proof
    logs.append(bad)
    passed, diagnostic = script.do_check()
    assert not passed and diagnostic["details"]
    assert formal_tools.load_records(paths.records_yaml).run_results is None


def test_old_log_does_not_count_as_new_execution(proof):
    """Even after success a new proof without a log must not extend the iteration history."""
    paths, logs, script = proof
    logs.extend([ASSERTED + COVERED, None])
    assert script.do_check()[0]
    previous = Path(paths.records_yaml).read_bytes()
    passed, diagnostic = script.do_check()
    assert not passed and "avis.log" in diagnostic["details"]
    assert Path(paths.records_yaml).read_bytes() == previous
    assert not Path(paths.fanin).exists()


def test_current_failures_and_trivial_results_are_reported(proof):
    """A failing property is valid evidence for the later analysis stage."""
    paths, logs, script = proof
    logs.append((ASSERTED + COVERED).replace("Pass", "Fail"))
    passed, message = script.do_check()
    assert passed and "2 properties failed" in message
    results = formal_tools.load_records(paths.records_yaml).run_results
    assert results.stats["cover_fail_count"] == results.stats["fail_count"] == 1
    logs.append("Info-P016: property Block_wrapper.u_checker.A_CK_RECOVER is TRIVIALLY_TRUE\n"
                "Info-P016: property Block_wrapper.u_checker.C_CK_REACH is TRUE\n")
    passed, message = script.do_check()
    assert passed and "TRIVIALLY_TRUE" in message


def test_analysis_and_coverage_check_current_proof_inputs(proof):
    """Reuse an unchanged proof and reject stale logs after the source or coverage changes."""
    paths, logs, script = proof
    logs.append(ASSERTED + COVERED)
    assert script.do_check()[0]
    coverage = CoverageAnalysisChecker("Block").set_workspace(paths.workspace)
    analysis = EnvironmentAnalysisChecker("Block").set_workspace(paths.workspace)
    assert coverage.do_check()[0]
    assert analysis.do_check()[0]
    Path(paths.fanin).write_text("Nets: 3/3 100.0%")
    logs.append(ASSERTED + COVERED)
    assert coverage.do_check()[0] and not logs
    Path(paths.rtl_dir, "Block.sv").write_text("module Block(input x, output y); assign y=~x; endmodule")
    logs.append(None)
    passed, diagnostic = analysis.do_check()
    assert not passed and "avis.log" in diagnostic["details"]


def test_formal_web_rtl_only_keeps_misc_readme_out_of_references(tmp_path):
    """An optional needs file must never be inferred from files marked Other Source."""
    source = tmp_path / "source"
    source.mkdir()
    (source / "Block.v").write_text("module Block(input a, output b); assign b=a; endmodule")
    (source / "README.md").write_text("unrelated")
    categories = {"Block.v": "main_verilog", "README.md": "misc"}
    task = tmp_path / "task"
    job = PreparationJob(get_plugin().workflows[0], source, task, "Block", {}, selected_paths=list(categories),
                         source_categories=categories, source_manifest=preparation_manifest(source))
    job.execute()
    assert not job.error, job.error
    context = formal_context(None, {"WORKSPACE": str(task), "DUT": "Block", "OUT": "records"})
    assert context["FORMAL_INPUTS"] == ["Block/Block.v"]
    assert all("README.md" not in row for values in context.values() for row in values)


@pytest.mark.parametrize("field", ["spec", "summary"])
def test_proof_preserves_records_changed_during_execution(proof, monkeypatch, field):
    """A new proof cannot silently undo edits made while the solver is running."""
    paths, logs, script = proof
    logs.extend([ASSERTED + COVERED] * 3)
    assert script.do_check()[0]
    execute = formal_tools.run_formal_command_sync
    edited = []

    def edit_records(*args):
        records = formal_tools.load_records(paths.records_yaml)
        if field == "spec":
            records.spec.function_groups[0].functions[0].check_points[0].sva_body = "y == x;"
        else:
            records.summary = {"overall_result": "Edited during the proof"}
        formal_tools.save_records(paths.records_yaml, records)
        edited.append(Path(paths.records_yaml).read_bytes())
        return execute(*args)

    monkeypatch.setattr(formal_tools, "run_formal_command_sync", edit_records)
    passed, diagnostic = script.do_check()
    assert not passed and ".formal_records.yaml" in str(diagnostic)
    assert Path(paths.records_yaml).read_bytes() == edited[0]
    assert not Path(paths.workspace, ".ucagent/formal_run.json").exists()

    monkeypatch.setattr(formal_tools, "run_formal_command_sync", execute)
    assert script.do_check()[0] and not logs
    records = formal_tools.load_records(paths.records_yaml)
    records.summary = {"overall_result": "Edited after the proof"}
    formal_tools.save_records(paths.records_yaml, records)
    assert CoverageAnalysisChecker("Block").set_workspace(paths.workspace).do_check()[0]


def test_assumptions_and_covers_cannot_prove_correctness(proof):
    """A passing cover only establishes reachability, even at full COI coverage."""
    paths, logs, script = proof
    records = formal_tools.load_records(paths.records_yaml)
    records.spec.function_groups.pop(0)
    formal_tools.save_records(paths.records_yaml, records)
    logs.append(COVERED)
    passed, diagnostic = script.do_check()
    assert not passed and "Comb" in str(diagnostic) and "Seq" in str(diagnostic)
    assert logs == [COVERED]
    assert formal_tools.load_records(paths.records_yaml).run_results is None
    assert not Path(paths.workspace, ".ucagent/formal_run.json").exists()
    Path(paths.log).write_text(COVERED)
    with pytest.raises(ValueError, match="Comb.*Seq"):
        formal_tools.parse_avis_log(paths.log, records=records)


@pytest.mark.parametrize("reset,reset_type,expr", [
    ("rstn", "异步低有效", "rst_n"), ("reset_b", "同步低有效", "rst_n"),
    ("reset", "异步高有效", "~rst_n"), ("rst_n", "同步高有效", None),
    ("reset_b", "asynchronous active-low", "rst_n"),
])
def test_explicit_reset_polarity_and_control_aliases(proof, reset, reset_type, expr):
    """The actual DUT, checker and Tcl reset agree even when the name is misleading."""
    paths, logs, script = proof
    Path(paths.rtl_dir, "Block.sv").write_text(
        f"module Block(input logic clock, {reset}, x, output logic y); assign y=x; endmodule")
    records = formal_tools.load_records(paths.records_yaml)
    records.basic_info = {"clock_reset": dict(
        clock_count=1, clock_signal="clock", reset_signal=reset, reset_type=reset_type,
    )}
    formal_tools.save_records(paths.records_yaml, records)
    logs.append(ASSERTED + COVERED)
    passed, diagnostic = script.do_check()
    assert passed, diagnostic
    wrapper = Path(paths.wrapper).read_text()
    checker = Path(paths.checker).read_text()
    tcl = Path(paths.tcl).read_text()
    assert ".clock(clock)" in wrapper and f".{reset}({reset})" in wrapper
    assert "assign clock = clk;" in wrapper and "def_clk clk" in tcl
    if expr:
        assignment = f"assign {reset} = {expr};"
        assert assignment in wrapper and assignment in checker
        assert "disable iff (!rst_n)" in checker and "def_rst rst_n -value 0" in tcl
    else:
        assert "disable iff (rst_n)" in checker and "def_rst rst_n -value 1" in tcl


@pytest.mark.parametrize("count,clock,reset,field", [
    (1, "typo_clk", "", "typo_clk"), (0, "", "typo_rst", "typo_rst"),
    (1, "y", "", "y"), (0, "", "y", "y"), (1, "x", "x", "x"),
    (1, "", "", "clock_signal"), (0, "x", "", "clock_count"), (-1, "x", "", "clock_count"),
    (True, "x", "", "clock_count"),
])
def test_invalid_control_signals_stop_before_render_or_proof(proof, count, clock, reset, field):
    """Resolve control signals against actual top-level input ports at every render."""
    paths, _, script = proof
    records = formal_tools.load_records(paths.records_yaml)
    records.basic_info = {"clock_reset": dict(clock_count=count, clock_signal=clock, reset_signal=reset)}
    formal_tools.save_records(paths.records_yaml, records)
    for checker in (PropertyStructureChecker("Block").set_workspace(paths.workspace), script):
        passed, diagnostic = checker.do_check()
        assert not passed and field in str(diagnostic)
    assert not Path(paths.wrapper).exists()


def test_unconfigured_controls_remain_data_ports(proof):
    """An unclocked design does not lose ordinary ports named clk or rst_n."""
    paths, logs, script = proof
    Path(paths.rtl_dir, "Block.sv").write_text(
        "module Block(input logic x, clk, rst_n, output logic y); assign y=x; endmodule")
    records = formal_tools.load_records(paths.records_yaml)
    records.basic_info = {"clock_reset": dict(clock_count=0, clock_signal="", reset_signal="")}
    formal_tools.save_records(paths.records_yaml, records)
    logs.append(ASSERTED + COVERED)
    assert script.do_check()[0]
    checker = Path(paths.checker).read_text()
    tcl = Path(paths.tcl).read_text()
    assert "input logic clk" in checker and "input logic rst_n" in checker
    assert "default clocking" not in checker and "disable iff" not in checker
    assert "def_clk" not in tcl and "def_rst" not in tcl

    records.basic_info["clock_reset"].update(clock_count=1, clock_signal="x")
    formal_tools.save_records(paths.records_yaml, records)
    passed, diagnostic = script.do_check()
    assert not passed and "existing DUT port 'clk'" in str(diagnostic)


@pytest.mark.parametrize("change,level,expected", [
    ("duplicate_group", "fg", "Duplicate FG"),
    ("duplicate_function", "fc", "Duplicate FC"),
    ("duplicate_checkpoint", "ck", "Duplicate property"),
    ("duplicate_property", "ck", "Duplicate property"),
    ("no_assertion", "ck", "Comb or Seq"),
    ("misplaced_assumption", "ck", "FG-API"),
    ("misplaced_cover", "ck", "FG-COVERAGE"),
    ("invalid_style", "ck", "Invalid style"),
])
def test_spec_requires_unique_identifiers_and_correctness(proof, change, level, expected):
    """Validate each layer before rendering, including duplicates across different parents."""
    paths, _, _ = proof
    records = formal_tools.load_records(paths.records_yaml)
    checker = FormalSpecJsonChecker("Block", check_level=level).set_workspace(paths.workspace)
    assert checker.do_check()[0]
    core, api, coverage = records.spec.function_groups
    logic = core.functions[0].check_points[0]
    cover = coverage.functions[0].check_points[0]
    if change == "duplicate_group":
        core.id = api.id
    elif change == "duplicate_function":
        core.functions[0].id = api.functions[0].id
    elif change == "duplicate_checkpoint":
        logic.id = cover.id
    elif change == "duplicate_property":
        logic.id, cover.id = "CK-ONE-TWO", "CK-ONE_TWO"
    elif change == "no_assertion":
        records.spec.function_groups.remove(core)
    elif change == "misplaced_assumption":
        logic.style = "Assume"
    elif change == "misplaced_cover":
        logic.style = "Cover"
    elif change == "invalid_style":
        logic.style = "Unknown"
    formal_tools.save_records(paths.records_yaml, records)
    passed, diagnostic = checker.do_check()
    assert not passed and expected in str(diagnostic)


@pytest.mark.parametrize("mode", ["direct", "nested", "web"])
def test_proof_follows_includes_without_promoting_units(proof, mode):
    """Copied dependencies of any suffix participate in reuse, unrelated files do not."""
    import json

    paths, logs, script = proof
    root = Path(paths.rtl_dir)
    (root / "logic").mkdir()
    body = root / "logic" / ("body.inc" if mode == "web" else "body.sv")
    include = body if mode == "direct" else root / "logic/header.svh"
    if include != body:
        include.write_text(f'`include "{body.name}"\n')
    main = root / "Block.sv"
    main.write_text('module Block(input x, output y);\n/* `include "absent" */\n'
                    f'`include "{include.relative_to(root)}"\nendmodule')
    body.write_text("assign y=x;")
    ignored = root / "logic/unrelated.sv"
    ignored.write_text("module Unrelated; endmodule")
    if mode == "web":
        selection = Path(paths.workspace, ".ucagent/formal_inputs.json")
        selection.parent.mkdir(exist_ok=True)
        selection.write_text(json.dumps({"dut": "Block", "files": {
            "Block/Block.sv": "main_verilog", "Block/logic/header.svh": "rtl_extra"}}))
    logs.append(ASSERTED + COVERED)
    assert script.do_check()[0]
    assert body.name not in Path(paths.tcl).read_text()
    ignored.write_text("unrelated change")
    assert formal_tools.run_formal_verification(paths.tcl, paths=paths, require_existing=True)["success"]
    body.write_text("assign y=~x;")
    assert not formal_tools.run_formal_verification(paths.tcl, paths=paths, require_existing=True)["success"]
    logs.append(None)
    assert not EnvironmentAnalysisChecker("Block").set_workspace(paths.workspace).do_check()[0]
    assert not logs


@pytest.mark.parametrize("operand", ['"missing.inc"', '"../outside.inc"', '`FILE'])
def test_unresolved_include_is_not_reusable(proof, operand):
    """Unknown dependencies must not yield a reusable proof receipt."""
    paths, logs, script = proof
    Path(paths.workspace, "outside.inc").write_text("assign y=x;")
    Path(paths.rtl_dir, "Block.sv").write_text(f"module Block(input x, output y);\n`include {operand}\nendmodule")
    logs.append(ASSERTED + COVERED)
    passed, result = script.do_check()
    assert not passed and "include" in str(result)
    assert not Path(paths.workspace, ".ucagent/formal_run.json").exists()


def test_cli_stages_only_referenced_top_level_fragments(tmp_path):
    """Copy arbitrary include suffixes without sweeping adjacent files into a new task."""
    source, task = tmp_path / "source", tmp_path / "task"
    source.mkdir()
    (source / "Block.sv").write_text('module Block(input x, output y);\n`include "body.inc"\nendmodule')
    (source / "body.inc").write_text('logic rom[0:1]; initial $readmemh("boot.mem", rom); assign y=rom[x];')
    (source / "boot.mem").write_text("0\n1\n")
    (source / "unused.inc").write_text('not part of the design')
    job = PreparationJob(get_plugin().workflows[0], source, task, "Block", {},
                         source_manifest=preparation_manifest(source))
    job.execute()
    assert not job.error, job.error
    assert (task / "Block/body.inc").read_bytes() == (source / "body.inc").read_bytes()
    assert (task / "Block/boot.mem").read_text() == "0\n1\n"
    assert not (task / "Block/unused.inc").exists()


def test_ambiguous_or_changed_include_invalidates_proof(proof, monkeypatch):
    """A new shadow file and an edit during the proof must each invalidate the receipt."""
    paths, logs, script = proof
    root = Path(paths.rtl_dir)
    (root / "Block.sv").write_text('module Block(input x, output y);\n`include "body.inc"\nendmodule')
    body = root / "body.inc"
    body.write_text("assign y=x;")
    logs.extend([ASSERTED + COVERED] * 2)
    assert script.do_check()[0]
    shadow = Path(paths.tests) / body.name
    shadow.write_text("assign y=~x;")
    result = formal_tools.run_formal_verification(paths.tcl, paths=paths, require_existing=True)
    assert not result["success"] and "body.inc" in result["error"]
    shadow.unlink()
    # Normalizing ".." before following the link would hash the wrong body.inc.
    outside = Path(paths.workspace) / "outside"
    (outside / "dir").mkdir(parents=True)
    (outside / "body.inc").write_text("assign y=~x;")
    (root / "alias").symlink_to(outside / "dir", target_is_directory=True)
    main = root / "Block.sv"
    original = main.read_text()
    main.write_text(original.replace("body.inc", "alias/../body.inc"))
    result = formal_tools.run_formal_verification(paths.tcl, paths=paths, require_existing=True)
    assert not result["success"] and "alias/../body.inc" in result["error"]
    main.write_text(original)
    execute = formal_tools.run_formal_command_sync

    def edit_input(*args):
        body.write_text("assign y=~x;")
        return execute(*args)

    monkeypatch.setattr(formal_tools, "run_formal_command_sync", edit_input)
    passed, diagnostic = script.do_check()
    assert not passed and "changed during verification" in str(diagnostic)
    assert not Path(paths.workspace, ".ucagent/formal_run.json").exists()


@pytest.mark.parametrize("identifier", [r'\flag"', r'\flag//', r'\flag/*'])
def test_escaped_identifier_does_not_hide_an_include(proof, identifier):
    """A legal escaped name can contain punctuation immediately before a directive."""
    paths, logs, script = proof
    root = Path(paths.rtl_dir)
    (root / "Block.sv").write_text(f'module Block(input x, output y);\nwire {identifier} ; '
                                  '`include "data.inc"\nendmodule\n')
    body = root / "data.inc"
    body.write_text("assign y=x;")
    logs.append(ASSERTED + COVERED)
    assert script.do_check()[0]
    body.write_text("assign y=~x;")
    assert not formal_tools.run_formal_verification(paths.tcl, paths=paths, require_existing=True)["success"]


@pytest.mark.parametrize("operation", ["$readmemb", "$readmemh"])
@pytest.mark.parametrize("web", [True, False])
def test_memory_images_in_headers_invalidate_proofs(proof, operation, web):
    """Memory data is hashed even when omitted from the Web list of compilation units."""
    import json
    paths, logs, script = proof
    root = Path(paths.rtl_dir)
    if web:
        selection = Path(paths.workspace, ".ucagent/formal_inputs.json")
        selection.parent.mkdir(exist_ok=True)
        selection.write_text(json.dumps({"dut": "Block", "files": {"Block/Block.sv": "main_verilog"}}))
    (root / "Block.sv").write_text('module Block(input x, output y);\n`include "init.svh"\nendmodule')
    (root / "init.svh").write_text(
        '// $readmemh("ignored.hex", rom);\nstring label = "$readmemb(not_a_file)";\n'
        f'logic rom[0:1]; initial {operation} /* data */ ( // ROM\n "rom.mem", rom, 0, 1);\nassign y=rom[x];')
    image = root / "rom.mem"
    image.write_text("0\n1\n")
    logs.append(ASSERTED + COVERED)
    assert script.do_check()[0]
    assert image not in formal_tools.proof_dependencies(paths)[0]
    assert image.name not in Path(paths.tcl).read_text()
    assert formal_tools.run_formal_verification(paths.tcl, paths=paths, require_existing=True)["success"]
    image.write_text("1\n0\n")
    assert not formal_tools.run_formal_verification(paths.tcl, paths=paths, require_existing=True)["success"]
    image.unlink()
    result = formal_tools.run_formal_verification(paths.tcl, paths=paths, require_existing=True)
    assert not result["success"] and "rom.mem" in result["error"]


@pytest.mark.parametrize("filename", ['"../external.hex"', 'file_param', '{"rom", ".hex"}', '"rom.hex" + suffix'])
def test_unresolved_memory_operand_cannot_create_receipt(proof, filename):
    """Do not claim complete inputs if the memory filename cannot be determined."""
    paths, logs, script = proof
    Path(paths.workspace, "external.hex").write_text("0\n1\n")
    Path(paths.rtl_dir, "rom.hex").write_text("0\n1\n")
    Path(paths.rtl_dir, "Block.sv").write_text('module Block(input x, output y);\n'
        f'logic rom[0:1]; initial $readmemh({filename}, rom); assign y=rom[x];\nendmodule')
    logs.append(ASSERTED + COVERED)
    passed, result = script.do_check()
    assert not passed and "$readmemh" in str(result) and logs
    assert not Path(paths.workspace, ".ucagent/formal_run.json").exists()
