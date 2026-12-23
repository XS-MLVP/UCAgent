"""Exercise the generic RTL input workflow and its source evidence contract."""

import json
from pathlib import Path

import pytest
from conftest import complete_review

from rtl2spec.documents import METADATA_RE, artifact_paths, generate_port_scaffold
from rtl2spec.generic_evidence import parse_generic_ports
from rtl2spec.plugin import get_plugin
from rtl2spec.tools import RTL2SpecCommand


RTL = """// Synthetic test input.
module GenericBlock #(parameter WIDTH=8) (
  input logic clock,
  input logic reset,
  input logic [WIDTH-1:0] io_data,
  output logic [WIDTH-1:0] io_result
);
assign io_result = io_data;
endmodule
"""


@pytest.fixture
def generic_workspace(tmp_path: Path) -> Path:
    """Create a generic workspace with one top RTL and one related source file."""

    root = tmp_path / "generic workspace"
    source = root / "inputs/GenericBlock"
    source.mkdir(parents=True)
    (source / "GenericBlock.sv").write_text(RTL, encoding="utf-8")
    (source / "helper.sv").write_text(
        "module helper(input wire clock); endmodule\n", encoding="utf-8"
    )
    return root


@pytest.fixture
def generic_command(generic_workspace: Path) -> RTL2SpecCommand:
    """Bind the command to the generic workflow's resolved write policy."""

    return RTL2SpecCommand(
        workspace=str(generic_workspace),
        write_dirs=["outputs"],
        un_write_dirs=["inputs", ".ucagent"],
    )


def write_generic_documents(root: Path, output_dir: str = "outputs") -> None:
    """Write the maintained complete template fixture for the generic module."""

    design, plan, report = artifact_paths(root, "GenericBlock", output_dir)
    design.parent.mkdir(parents=True, exist_ok=True)
    report.parent.mkdir(parents=True, exist_ok=True)
    text = (Path(__file__).parent / "fixtures/Sbuffer_design_document_zh.md").read_text(
        encoding="utf-8"
    )
    text = text.replace("Sbuffer", "GenericBlock").replace("outputs/evidence/", f"{output_dir}/evidence/")
    design.write_text(text, encoding="utf-8")
    plan.write_text((Path(__file__).parent / "fixtures/Sbuffer_verification_plan_zh.md").read_text().replace("Sbuffer", "GenericBlock").replace("outputs/evidence/", f"{output_dir}/evidence/"))
    report.write_text(
        """# RTL2Spec 质量复核报告

## 输入基线

GenericBlock/Generic uses the captured top RTL and its registered related sources.

## 源码复核发现

P-FORWARD was checked against the generated assignment and E-RTL-01.

## 结构化事实统计

| 统计项 | 数量 | 说明 |
| --- | ---: | --- |
| P-* 总数 | 1 | 当前行为数 |
| asserted | 1 | assignment fact |
| no_deterministic_fact | 0 | 无 |
| 关联 OPEN-* | 0 | 无 |

## OPEN 与限制

未关闭项和输入假设记录在设计文档；本次没有执行外部验证工具。

## 未执行验证

仿真、综合、回归、断言编译、formal 和 coverage 均为 Unrun。

## 验收范围

仅覆盖文档、源码证据、端口映射和复核记录的一致性。
""",
        encoding="utf-8",
    )
    generate_port_scaffold(root, "GenericBlock", "Generic", generic=True, output_dir=output_dir)


def capture_generic(generic_command: RTL2SpecCommand, root: Path) -> None:
    """Capture evidence and synchronize a complete generic document fixture."""

    for action, kwargs in (
        ("generic_preflight", {}),
        ("generic_evidence", {}),
        ("generic_related_sources", {"related_files": ["helper.sv"]}),
    ):
        result = generic_command._run(
            action, "GenericBlock", config="Generic", **kwargs
        )
        assert result["ok"], result
    write_generic_documents(root, generic_command.output_dir)
    assert generic_command._run("generic_metadata", "GenericBlock", config="Generic")["ok"]
    complete_review(root, "GenericBlock", "Generic", generic=True, output_dir=generic_command.output_dir)
    for action in ("generic_lint", "generic_finalize"):
        result = generic_command._run(action, "GenericBlock", config="Generic")
        assert result["ok"], result
    record = json.loads((root / generic_command.output_dir / 'validation.json').read_bytes())
    assert record['workflow'] == 'generic-design-document'


def test_generic_workflow_is_registered() -> None:
    """Expose the generic workflow and its dedicated checker through the plugin."""

    plugin = get_plugin()
    assert [workflow.name for workflow in plugin.workflows] == [
        "xiangshan-design-document",
        "generic-design-document",
        "xiangshan-design-document-fmagent",
        "generic-design-document-fmagent",
        "xiangshan-fmagent-analysis",
        "xiangshan-verification-model",
        "generic-verification-model",
    ]
    assert plugin.workflows[1].config_file.name == "generic_design_document.yaml"
    assert any(
        checker.__name__ == "RTL2SpecGenericArtifactsChecker"
        for checker in plugin.checkers
    )


def test_generic_output_directory_preserves_previous_run(generic_workspace, generic_command):
    """A second generic run keeps its related evidence and documents in its own directory."""
    capture_generic(generic_command, generic_workspace)
    original = {
        path: path.read_bytes()
        for path in (generic_workspace / "outputs").rglob("*") if path.is_file()
    }
    output_dir = "runs/second output"
    generic_command.output_dir = output_dir
    generic_command.write_dirs = [output_dir]
    capture_generic(generic_command, generic_workspace)
    manifest = json.loads(
        (generic_workspace / output_dir / "evidence/manifest.json").read_text()
    )
    assert manifest["related_sources"][0]["module"] == "helper.sv"
    assert all(path.read_bytes() == data for path, data in original.items())
    generic_command.un_write_dirs.append(f"{output_dir}/evidence/manifest.json")
    result = generic_command._run(
        "generic_related_sources", "GenericBlock", config="Generic", related_files=["helper.sv"]
    )
    assert result["error_code"] == "WRITE_POLICY_DENIED"


def test_generic_workflow_config_contains_generic_actions() -> None:
    """Keep the selected workflow contract independent from XiangShan actions."""

    import yaml

    config = yaml.safe_load(
        get_plugin().workflows[1].config_file.read_text(encoding="utf-8")
    )
    assert config["template_overwrite"]["GENERIC_CONFIG"] == "$(RTL2SPEC_CONFIG: Generic)"
    assert config["stage"][0]["checker"][0]["clss"] == "RTL2SpecGenericArtifactsChecker"
    joined = "\n".join(config["mission"]["prompt"]["system"].splitlines())
    assert "generic_evidence" in joined
    assert "third_party/XiangShan" not in joined
    drafting = '\n'.join(config['stage'][1]['task'])
    assert '面向新手' in drafting and 'xiangshan-arch' not in drafting
    assert all(term in drafting for term in ('术语与缩写', '微架构与分工', '接口概述', '本地 SVG',
                                              '功能和特性描述', '接口和数据流', '四级 P-*', '行为依据', '附录', '专题'))
    assert len(config["stage"]) == 4
    assert config["stage"][2]["name"] == "review_source_semantics"
    assert config["stage"][3]["reference_files"] == ["guide_doc/finalization_guide.md"]



def test_generic_workflow_preserves_output_lifecycle_guard(tmp_path: Path) -> None:
    """The generic workflow applies the same user-controlled archive boundary."""
    from ucagent.util.config import Config

    old = tmp_path / "outputs/old.md"
    old.parent.mkdir(parents=True)
    old.write_text("old\n", encoding="utf-8")
    with pytest.raises(FileExistsError, match="package/archive"):
        get_plugin().workflows[1].template_context_factory(
            Config({"fmagent": {"enabled": False}}),
            {
                "WORKSPACE": str(tmp_path),
                "DUT": "GenericBlock",
                "OUT": "outputs",
            },
        )


def test_generic_capture_records_input_and_ports(
    generic_workspace: Path, generic_command: RTL2SpecCommand
) -> None:
    """Capture a non-XiangShan module without requiring an HDL build tool."""

    result = generic_command._run("generic_evidence", "GenericBlock", config="Generic")
    assert result["ok"], result
    manifest = json.loads(
        (generic_workspace / "outputs/evidence/manifest.json").read_text()
    )
    assert manifest["schema_version"] == 3
    assert manifest["generation_status"] == "provided"
    assert manifest["rtl_source"] == "inputs/GenericBlock/GenericBlock.sv"
    assert manifest["source_baseline"] == manifest["source_state"]["digest"]
    assert manifest["port_count"] == 4
    assert (generic_workspace / "outputs/evidence/ports.csv").is_file()


@pytest.mark.parametrize('extra', ['xiangshan_commit', 'other_inputs'])
def test_generic_manifest_cannot_expand_scope_to_xiangshan(generic_workspace, generic_command, extra):
    """Unrelated project metadata must not make a tracked external source a generic input."""
    from rtl2spec.generic_evidence import validate_generic_evidence

    assert generic_command._run('generic_evidence', 'GenericBlock', config='Generic')['ok']
    path = generic_workspace / 'outputs/evidence/manifest.json'
    manifest = json.loads(path.read_bytes())
    manifest[extra] = 'other-project'
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='generic schema'):
        validate_generic_evidence(generic_workspace, 'GenericBlock', 'Generic')


def test_generic_related_source_is_hashed_and_reported(
    generic_workspace: Path, generic_command: RTL2SpecCommand
) -> None:
    """Record an input file by relative path and retain its content hash."""

    assert generic_command._run(
        "generic_evidence", "GenericBlock", config="Generic"
    )["ok"]
    result = generic_command._run(
        "generic_related_sources",
        "GenericBlock",
        config="Generic",
        related_files=["helper.sv"],
    )
    assert result["ok"], result
    manifest = json.loads(
        (generic_workspace / "outputs/evidence/manifest.json").read_text()
    )
    record = manifest["related_sources"][0]
    assert record["module"] == "helper.sv"
    assert record["path"] == "inputs/GenericBlock/helper.sv"
    assert record["evidence_id"].startswith("E-REL-")


def test_generic_related_source_rejects_path_escape(
    generic_workspace: Path, generic_command: RTL2SpecCommand
) -> None:
    """Reject a related source path that leaves the module input directory."""

    result = generic_command._run(
        "generic_related_sources",
        "GenericBlock",
        config="Generic",
        related_files=["../outside.sv"],
    )
    assert result["error_code"] == "INVALID_ARGUMENTS"


def test_generic_document_metadata_uses_source_baseline(
    generic_workspace: Path, generic_command: RTL2SpecCommand
) -> None:
    """The shared template receives generic source metadata instead of XiangShan fields."""

    capture_generic(generic_command, generic_workspace)
    design = artifact_paths(generic_workspace, "GenericBlock")[0]
    marker = json.loads(METADATA_RE.findall(design.read_text())[0])
    assert "source_baseline" in marker
    assert "xiangshan_commit" not in marker
    assert "RTL/source 基线" not in design.read_text()


def test_generic_lint_accepts_arbitrary_port_names_mapped_in_appendix_a(
    generic_workspace: Path, generic_command: RTL2SpecCommand
) -> None:
    """The port table supplies coverage when the body uses logical aliases."""

    source = generic_workspace / "inputs/GenericBlock/GenericBlock.sv"
    source.write_text(
        RTL.replace("io_data", "data_i").replace("io_result", "data_o"),
        encoding="utf-8",
    )
    for action, kwargs in (
        ("generic_preflight", {}),
        ("generic_evidence", {}),
        ("generic_related_sources", {"related_files": ["helper.sv"]}),
    ):
        result = generic_command._run(
            action, "GenericBlock", config="Generic", **kwargs
        )
        assert result["ok"], result
    write_generic_documents(generic_workspace)
    design, _, _ = artifact_paths(generic_workspace, "GenericBlock")
    design.write_text(
        design.read_text()
        .replace("io_data", "data_i")
        .replace("io_result", "data_o"),
        encoding="utf-8",
    )
    assert generic_command._run(
        "generic_metadata", "GenericBlock", config="Generic"
    )["ok"]
    complete_review(generic_workspace, "GenericBlock", "Generic", generic=True)
    result = generic_command._run("generic_lint", "GenericBlock", config="Generic")
    assert result["ok"], result
    assert json.loads(result["stdout"])["warnings"] == []


def test_generic_source_change_invalidates_existing_evidence(
    generic_workspace: Path, generic_command: RTL2SpecCommand
) -> None:
    """A changed input source cannot silently pass a later document check."""

    capture_generic(generic_command, generic_workspace)
    helper = generic_workspace / "inputs/GenericBlock/helper.sv"
    helper.write_text(helper.read_text() + "// changed\n", encoding="utf-8")
    result = generic_command._run("generic_lint", "GenericBlock", config="Generic")
    assert not result["ok"]
    assert "generic input source changed" in result["stdout"]


def test_generic_preflight_rejects_ambiguous_top(tmp_path: Path) -> None:
    """Two files declaring the same top module fail before evidence is published."""

    source = tmp_path / "inputs/Duplicate"
    source.mkdir(parents=True)
    for name in ("a.sv", "b.sv"):
        (source / name).write_text("module Duplicate(input clock); endmodule\n")
    command = RTL2SpecCommand(
        workspace=str(tmp_path), write_dirs=["evidence"], un_write_dirs=["inputs"]
    )
    result = command._run("generic_preflight", "Duplicate", config="Generic")
    assert not result["ok"]
    assert "ambiguous" in result["stdout"]


@pytest.mark.parametrize(
    "text,expected_widths",
    [
        (
            "module X(clk, data, result); input clk; input [7:0] data; output [7:0] result; endmodule",
            [1, 8, 8],
        ),
        (
            "module X #(parameter W=4) (input [W-1:0] data, output result); endmodule",
            [4, 1],
        ),
    ],
)
def test_generic_port_parser_supports_common_verilog_forms(
    text: str, expected_widths: list[int]
) -> None:
    """Accept ANSI, non-ANSI, and numeric-parameter port declarations."""

    assert [port["width"] for port in parse_generic_ports(text, "X")] == expected_widths


def test_generic_port_parser_accepts_a_zero_port_module() -> None:
    """Permit a legal module with no external interface."""

    assert parse_generic_ports("module X; endmodule", "X") == []


@pytest.mark.parametrize("enabled", [False, True])
def test_generic_ports_follow_local_conditional_configuration(enabled: bool) -> None:
    """Optional ports follow source-local defines without retaining disabled branches."""

    text = ("`define HAS_BUS\n" if enabled else "") + """
module X(input clk,
`ifdef HAS_BUS
    input [31:0] data,
`else
    input fallback,
`endif
    output done);
endmodule
"""
    ports = parse_generic_ports(text, "X")
    assert [(port["name"], port["width"]) for port in ports] == [
        ("clk", 1), ("data", 32) if enabled else ("fallback", 1), ("done", 1)
    ]


def test_generic_ports_track_nested_defines_undef_and_elsif() -> None:
    """Inactive defines do not leak and nested conditionals retain the chosen branch."""

    text = """
`define OUTER
`define REMOVED
`undef REMOVED
`ifdef ABSENT
    `define LEAK
    `undef OUTER
`endif
module X(input clk,
`ifdef OUTER
    `ifndef REMOVED
        `ifdef LEAK
            output wrong,
        `elsif OUTER
            output [7:0] selected,
        `else
            output other,
        `endif
    `endif
`endif
    input rst_n);
endmodule
"""
    assert [(p["name"], p["width"]) for p in parse_generic_ports(text, "X")] == [
        ("clk", 1), ("selected", 8), ("rst_n", 1)
    ]


def test_generic_non_ansi_ports_follow_conditional_declarations() -> None:
    """Classic port declarations use only the active direction and width."""

    text = """
`define WIDE
module X(clk, data);
input clk;
`ifdef WIDE
output [15:0] data;
`else
input data;
`endif
endmodule
"""
    assert [(p["name"], p["direction"], p["width"]) for p in parse_generic_ports(text, "X")] == [
        ("clk", "input", 1), ("data", "output", 16)
    ]


@pytest.mark.parametrize(
    "directives,error",
    [
        ("`else\n", "without a matching"),
        ("`elsif FLAG\n", "without a matching"),
        ("`endif\n", "without a matching"),
        ("`ifdef FLAG\n", "unterminated"),
        ("`ifdef FLAG\n`else\n`else\n`endif\n", "duplicate"),
        ("`ifdef FLAG\n`else\n`elsif OTHER\n`endif\n", "after `else"),
        ("`ifdef\n`endif\n", "requires a macro name"),
        ("`ifndef\n`endif\n", "requires a macro name"),
        ("`define\n", "requires a macro name"),
        ("`undef\n", "requires a macro name"),
        ("`ifdef FLAG\n`else FLAG\n`endif\n", "unexpected arguments"),
    ],
)
def test_generic_ports_reject_malformed_conditionals(directives: str, error: str) -> None:
    """Malformed directives must fail instead of publishing an inferred port set."""

    with pytest.raises(ValueError, match=error):
        parse_generic_ports(directives + "module X(input clk); endmodule\n", "X")
