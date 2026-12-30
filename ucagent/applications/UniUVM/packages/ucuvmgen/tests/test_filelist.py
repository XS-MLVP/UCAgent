"""Check simulator inputs and on-demand queries against the actual generated files."""

import json
from pathlib import Path
from shutil import copytree

from ucuvmgen.testbench import generate_tb, list_testbench_sources


def test_filelist_and_lazy_index(tmp_path):
    project = copytree(Path(__file__).resolve().parents[1] / "examples/mcdf", tmp_path / "mcdf")
    bench = project / "testbench.yaml"
    output = tmp_path / "custom"
    written = generate_tb(bench, output)
    filelist = output / "filelist.f"
    assert filelist in written
    text = filelist.read_text()
    assert f"+incdir+{project}\n" in text
    assert f"+incdir+{output}/agents/channel_agent\n" in text
    assert text.count("/channel_agent_pkg.sv") == 1
    order = [
        "uvm_pkg.sv", "uc_agent_base_pkg.sv", "uc_env_base_pkg.sv", "uc_clk_rst_if.sv",
        "channel_if.sv", "channel_txn_pkg.sv", "channel_seq_pkg.sv", "channel_agent_pkg.sv",
        "mcdf_tb_env_pkg.sv", "rtl.f", "mcdf_tb_test_pkg.sv", "tb_top.sv",
    ]
    positions = [text.index(name) for name in order]
    assert positions == sorted(positions)
    assert not (output / "source_index.json").exists()
    before = {p: p.read_bytes() for p in written}
    index = list_testbench_sources(bench, output, testplan=project / "testplan.yaml")
    assert set(index["files"]) == {p.relative_to(output).as_posix() for p in written}
    assert index["pending"] == {"tests": [], "covergroups": []}
    assert len(index["tests"]) == 5
    for case in index["tests"].values():
        lines = (output / case["file"]).read_text().splitlines()
        for role in ("test", "vseq"):
            assert lines[case[role]["line"] - 1].startswith(f"class {case[role]['name']} extends ")
    assert len(index["covergroups"]) == 3
    for group in index["covergroups"].values():
        lines = (project / group["fill"]).read_text().splitlines()
        assert group["points"]
        for point in group["points"].values():
            for entry in point["bins"].values():
                assert entry["symbol"] in lines[entry["line"] - 1]
    assert not (output / "source_index.json").exists()
    assert before == {p: p.read_bytes() for p in written}

    # A query reads the selected build even after a different plan has been proposed.
    case = next(iter(index["tests"].values()))
    source = output / case["file"]
    source.write_text(source.read_text().replace("\n", "\n\n", 1))
    new = list_testbench_sources(bench, output)
    assert new["tests"] != index["tests"]

    stale = output / "source_index.json"
    stale.write_text(json.dumps({"generator": "ucuvmgen"}))
    generate_tb(bench, output)
    assert not stale.exists()
    stale.write_text("{}")
    generate_tb(bench, output)
    assert stale.read_text() == "{}"
