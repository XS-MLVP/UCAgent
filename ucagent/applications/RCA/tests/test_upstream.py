import hashlib
import json

import pytest

from rca.claim_review.upstream import producers


@pytest.fixture
def export(tmp_path):
    pytest.importorskip("pyslang")
    work, archive = tmp_path / "Leaf", tmp_path / "soc"
    archive.mkdir()
    inventory = {}
    for folder, name, source in (
        ("bosc_Leaf_RTL", "bosc_Leaf", "module bosc_Leaf(input a,b, output y); endmodule"),
        ("contract-context", "Parent", """module Parent(input x);
  wire bus;
  wire alias_net = bus;
  bosc_Leaf leaf(.a(alias_net),.b({bus,x}),.y(result));
  Sink consumer(.data(result));
  wire hit = result & x;
  always @(posedge clk) if (valid) begin
    if (miss) sample <= 0;
    else sample <= result;
  end
  Wrapper wrap(.data(bus));
  Other read_only(.data(bus));
endmodule"""),
    ):
        rel = f"{folder}/{name}.sv"
        (work / folder).mkdir(parents=True)
        (work / rel).write_text(source)
        (archive / (name + ".sv")).write_text(source)
        inventory[rel] = hashlib.sha256(source.encode()).hexdigest()
    lock = json.dumps(inventory).encode()
    (work / "inputs.lock").write_bytes(lock)
    (work / "record.json").write_text(json.dumps(dict(inputs=hashlib.sha256(lock).hexdigest())))
    (archive / "Wrapper.sv").write_text(
        "module Wrapper(output logic data); always @(posedge clk) data <= src; Driver d(.o(src)); endmodule")
    (archive / "Driver.sv").write_text("module Driver(output o); assign o = x ? y : z; endmodule")
    (archive / "Other.sv").write_text("module Other(input data); endmodule")
    (archive / "Sink.sv").write_text("module Sink(input data); wire used = data & valid; endmodule")
    return work, archive


def test_registered_producer_and_complex_port(export):
    out = producers(*export, "Parent", ["a", "b"])
    path, = out["paths"]["a"]
    assert path["stop"] == "expression"
    assert [s["module"] for s in path["route"]] == ["Parent"] * 3 + ["Wrapper"] * 2 + ["Driver"]
    assert path["route"][3]["operator"] == "<="
    assert path["route"][0]["start"] == 4
    assert out["paths"]["b"][0]["stop"] == "unconnected_or_complex"
    assert producers(*export, "Parent", ["a"], depth=2)["paths"]["a"][0]["stop"] == "depth"


def test_incomplete_and_cyclic(export):
    driver = export[1] / "Driver.sv"
    driver.unlink()
    assert producers(*export, "Parent", ["a"])["paths"]["a"][0]["stop"] == "missing_module"
    driver.write_text("module Driver(output o); assign o = q; assign q = o; endmodule")
    assert producers(*export, "Parent", ["a"])["paths"]["a"][0]["stop"] == "cycle"


def test_consumer_uses_and_direction(export):
    paths = producers(*export, "Parent", ["y"], downstream=True)["paths"]["y"]
    assert {p["stop"] for p in paths} == {"read_candidate"}
    assert sorted((v["route"][-1]["module"], v["route"][-1]["use"]) for v in paths) == [
        ("Parent", "assignment"), ("Parent", "wire"), ("Sink", "wire")]
    assignment, = (p["route"][-1] for p in paths if p["route"][-1]["use"] == "assignment")
    assert [g["positive"] for g in assignment["guards"]] == [False, True]
    with pytest.raises(ValueError):
        producers(*export, "Parent", ["a"], downstream=True)


@pytest.mark.parametrize("pin", ["y", "absent", "../outside"])
def test_requires_dut_input(export, pin):
    with pytest.raises(ValueError):
        producers(*export, "Parent", [pin])


@pytest.mark.parametrize("file", ["Parent.sv", "bosc_Leaf.sv", "inputs.lock"])
def test_frozen_anchors(export, file):
    path = (export[0] if file.endswith("lock") else export[1]) / file
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError):
        producers(*export, "Parent", ["a"])

def test_parent_alias_ending_at_external_pin(export):
    work, archive = export
    rel = "contract-context/Parent.sv"
    source = (work / rel).read_bytes().replace(b"alias_net = bus", b"alias_net = external_pin")
    (work / rel).write_bytes(source)
    (archive / "Parent.sv").write_bytes(source)
    lock = json.loads((work / "inputs.lock").read_bytes())
    lock[rel] = hashlib.sha256(source).hexdigest()
    data = json.dumps(lock).encode()
    (work / "inputs.lock").write_bytes(data)
    (work / "record.json").write_text(json.dumps(dict(inputs=hashlib.sha256(data).hexdigest())))
    result = producers(work, archive, "Parent", ["a"])
    assert result["paths"]["a"][0]["stop"] == "unresolved"
