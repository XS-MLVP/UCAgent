"""Exercise read-only, evidence-bound drafting on real and synthetic RTL."""

import json
import shutil
from pathlib import Path

import pytest

from rtl2spec.fmagent_workflow import FMAgentAnalysisSettings
from rtl2spec.generic_evidence import generate_generic
from dvspec.knowledge import load_catalog
from rtl2spec.tools import RTL2SpecCommand

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/GenericBlock"
SINK = """module Sink (
  input logic clk, rst, offer, available,
  input logic [6:0] payload,
  output logic can_take, accepted,
  output logic [6:0] captured
);
assign can_take = available;
always_ff @(posedge clk) begin
  if (rst) begin
    captured <= '0;
    accepted <= 1'b0;
  end else begin
    accepted <= offer && can_take;
    if (can_take && offer) captured <= payload;
  end
end
endmodule
"""


@pytest.fixture
def operation():
    """Use the same optional input that a reader can try in the example."""
    return json.loads((EXAMPLE / "operation.json").read_text())


@pytest.fixture
def register(tmp_path):
    """Capture just the RTL and elaboration settings, without a required mapping file."""
    inputs = tmp_path / "inputs/GenericBlock"
    inputs.mkdir(parents=True)
    for filename in ("GenericBlock.sv", "rtl2spec.json"):
        shutil.copy(EXAMPLE / filename, inputs)
    generate_generic(tmp_path, "GenericBlock", "Generic", "draft")
    return RTL2SpecCommand(
        workspace=str(tmp_path), output_dir="draft", un_write_dirs=["draft"]
    )


def test_knowledge_discovery(tmp_path):
    """Browse from an agent without access to the shell or pre-existing artifacts."""
    tool = RTL2SpecCommand(workspace=str(tmp_path))
    index = tool.invoke({"action": "knowledge", "module": "Example"})
    assert "register" in index["topics"] and "back_to_back" in index["scenarios"]
    for key in ("register", "register_load", "back_to_back"):
        selected = tool._run("knowledge", "Example", knowledge_id=key)
        assert (
            selected["behaviors"]["register_load"]["mapping"]["kind"]
            == "enabled_register"
        )
        assert any("template" in pair for pair in selected["bindings"])
    assert (
        tool._run("knowledge", "Example", knowledge_id="absent")["error_code"]
        == "UNKNOWN_KNOWLEDGE_ID"
    )
    assert tool._run("metadata", "Example", knowledge_id="register")["ok"] is False
    assert tool._run("knowledge", "Example", operation={})["ok"] is False
    assert tool._run("instantiate", "Example")["ok"] is False
    assert not list(tmp_path.iterdir())


def test_guide_invocation_produces_linked_drafts_without_mutation(
    register, tmp_path, operation
):
    """Check the actual guide invocation, configured width and evidence locations."""
    guide = (ROOT / "src/rtl2spec/guide_doc/verification_plan_guide.md").read_text()
    arguments = json.loads(guide.split("```json\n")[1].split("```")[0])
    assert arguments["operation"] == operation

    def snapshot():
        return {
            path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()
        }

    before = snapshot()
    result = register.invoke(arguments)
    assert result["ok"] and snapshot() == before
    assert result["evidence"]["path"] == "draft/evidence/GenericBlock.preprocessed.sv"
    assert result["evidence"]["lines"] == [11, 13, 15]
    assert "32 位的 data_in" in result["design"]["register_load"]
    assert "独立规格" in result["open"][0]
    assert len(result["design"]) == 2 and len(result["verification"]) == 3
    for draft in result["verification"]:
        assert draft["behavior"] in result["design"]
        assert draft["fault"] and draft["coverage"]
        assert "data_out" not in draft["sample"]
        assert "data_out" in draft["check"]
    consecutive = next(
        item for item in result["verification"] if item["scenario"] == "back_to_back"
    )
    assert "相邻" in consecutive["sample"] and "enable=1" in consecutive["sample"]
    assert all(value in consecutive["check"] for value in ("0x55555555", "0xAAAAAAAA"))


@pytest.mark.parametrize('change', ['enable-priority', 'async-reset'])
def test_register_mapping_rejects_different_reset_semantics(tmp_path, operation, change):
    """An unchanged port map and user description must not override different RTL."""
    project = tmp_path / 'inputs/GenericBlock'
    shutil.copytree(EXAMPLE, project)
    source = project / 'GenericBlock.sv'
    rtl = source.read_text()
    if change == 'enable-priority':
        rtl = rtl.replace('if (reset)', 'if (reset && !enable)')
    else:
        rtl = rtl.replace('posedge clock', 'posedge clock or posedge reset')
    source.write_text(rtl)
    generate_generic(tmp_path, 'GenericBlock', 'Generic')
    result = RTL2SpecCommand(workspace=str(tmp_path)).invoke({
        'action': 'generic_instantiate', 'module': 'GenericBlock', 'config': 'Generic', 'operation': operation,
    })
    assert result['ok'] and result['open']
    assert result['design'] == {} and result['verification'] == [] and result['evidence']['lines'] == []


@pytest.mark.parametrize("source", ["conflict", "unknown"])
def test_unresolved_source_blocks_candidates(register, operation, source):
    """Source disputes cannot generate expected behavior even with plausible ports."""
    result = register._run(
        "generic_instantiate",
        "GenericBlock",
        "Generic",
        operation=dict(operation, source=source),
    )
    assert result["open"] and not result["design"] and not result["verification"]


def test_scenario_permissions_do_not_change_the_design(register, operation):
    """Only explicitly allowed combinations can become check candidates."""
    operation["scenarios"] = {"back_to_back": "forbidden", "after_reset": "unknown"}
    result = register._run(
        "generic_instantiate", "GenericBlock", "Generic", operation=operation
    )
    assert result["design"] and not result["verification"]
    assert result["excluded"] == ["register_load.back_to_back"]
    assert all(
        any(key in entry for entry in result["open"])
        for key in ("after_reset", "unselected_change")
    )


@pytest.mark.parametrize(
    "change",
    [
        {"scenarios": {"full_exchange": "allowed"}},
        {"scenarios": {"back_to_back": True}},
        {"basis": " "},
        {"extra": 1},
        {"ports": {}},
        {"source": "verified"},
        {"enable": "reset"},
        {"enable": "unknown"},
        {"data": "data_out", "result": "data_in"},
        {"enable": "data_in", "data": "enable"},
    ],
)
def test_rejects_invalid_roles_permissions_and_fields(register, operation, change):
    """Fail clearly on invalid declarations instead of guessing or truncating."""
    if change.keys() <= operation["ports"].keys():
        operation["ports"].update(change)
    else:
        operation.update(change)
    result = register._run(
        "generic_instantiate", "GenericBlock", "Generic", operation=operation
    )
    assert result["error_code"] == "INVALID_KNOWLEDGE_MAPPING" and result["next_action"]


def test_same_shape_does_not_prove_roles_and_stale_ports_are_rejected(
    register, operation, tmp_path
):
    """Swapping two controls preserves shape but changes the meaning of an operation."""
    operation["ports"].update(reset="enable", enable="reset")
    result = register._run(
        "generic_instantiate", "GenericBlock", "Generic", operation=operation
    )
    assert result["open"] and not result["verification"] and not result["design"]
    (tmp_path / "draft/evidence/ports.csv").write_text("tampered")
    result = register._run(
        "generic_instantiate", "GenericBlock", "Generic", operation=operation
    )
    assert not result["ok"] and "ports.csv" in result["error"]


@pytest.mark.parametrize("broken", [False, True])
def test_back_to_back_sink_is_not_a_register_or_a_request_counter(tmp_path, broken):
    """A valid-only completion pulse must not support a handshake obligation."""
    source = tmp_path / "inputs/Sink"
    source.mkdir(parents=True)
    (source / "Sink.sv").write_text(
        SINK.replace("offer && can_take", "offer") if broken else SINK
    )
    generate_generic(tmp_path, "Sink", "Generic")
    tool = RTL2SpecCommand(workspace=str(tmp_path))
    operation = {
        "kind": "ready_valid_sink",
        "ports": {
            "clock": "clk",
            "reset": "rst",
            "valid": "offer",
            "ready": "can_take",
            "data": "payload",
            "commit": "accepted",
            "result": "captured",
        },
        "source": "spec",
        "basis": "示例接口约定：相邻两拍可接收，阻塞时保持请求。",
        "scenarios": {"back_to_back": "allowed", "wait_resume": "allowed"},
    }
    result = tool._run("generic_instantiate", "Sink", "Generic", operation=operation)
    if broken:
        assert result["open"] and not result["verification"]
        return
    assert not result["open"] and "wait_resume" in result["manual"][0]
    assert set(result["design"]) == {"sink_transfer"}
    (draft,) = result["verification"]
    assert (
        "offer=1、can_take=1" in draft["sample"] and "accepted" not in draft["sample"]
    )
    assert "accepted" in draft["check"] and "0x55、0x2A" in draft["check"]
    assert "can_take=1" not in draft["case"]


@pytest.mark.parametrize("analysis", [False, True])
def test_xiangshan_capture_supports_explicit_mapping(
    command, monkeypatch, operation, analysis
):
    """Exercise the XiangShan evidence path using the local fixture compiler."""
    rtl = (EXAMPLE / "GenericBlock.sv").read_text().split(") (", 1)[1]
    rtl = rtl.replace("logic ", "").replace("WIDTH-1", "7")
    monkeypatch.setenv("RTL2SPEC_TEST_STATE_RTL", "module Sbuffer (" + rtl)
    if analysis:
        command.analysis = FMAgentAnalysisSettings()
    assert command._run("evidence", "Sbuffer")["ok"]
    operation["basis"] = "合成样例 Sbuffer.sv 中的直接写入分支。"
    result = command._run("instantiate", "Sbuffer", operation=operation)
    assert result["ok"] and "8 位" in result["design"]["register_load"]
    assert result["evidence"]["path"] == "outputs/evidence/Sbuffer.preprocessed.sv"


def test_catalog_templates_are_specific_to_supported_mappings():
    """A parameterized scenario references a typed role mapping and all three outputs."""
    catalog = load_catalog()
    for pair in catalog["bindings"]:
        if "template" in pair:
            mapping = catalog["behaviors"][pair["behavior"]]["mapping"]
            assert (
                mapping["kind"] in {"enabled_register", "ready_valid_sink"}
                and mapping["design"]
            )
            assert pair["template"].keys() == {"case", "sample", "check"}
