"""Tests for generic multi-module pyslang topology extraction."""

from pathlib import Path

import pytest

from cross_verify.topology import decompose

REPO_ROOT = Path(__file__).resolve().parents[4]


def test_decompose_real_uart_16550_without_wrappers():
    """Real multi-module SV subsystem elaborates cleanly with renamed ports, slices, and glue."""
    topo = decompose(REPO_ROOT / "examples/uart_16550", "uart_16550")
    assert topo.top == "uart_16550"
    assert len(topo.rtl_files) == 6
    inst_map = {inst.instance_path: inst for inst in topo.instances}
    assert set(inst_map) == {"uart_16550.control", "uart_16550.tx_channel", "uart_16550.rx_channel"}

    # Renamed port connection and bit slice are preserved accurately.
    tx_ports = {p.port: p for p in inst_map["uart_16550.tx_channel"].ports}
    assert tx_ports["PWDATA"].binding_kind == "slice"
    assert tx_ports["PWDATA"].net == "PWDATA"
    assert tx_ports["PWDATA"].slice == "[7:0]"
    assert tx_ports["tx_fifo_push"].net == "tx_fifo_we"

    # Top-level combinational loopback mux is captured as glue_logic and combinational_glue edges.
    assert len(topo.glue_logic) == 2
    pairs = {pair.pair_id: pair for pair in topo.instance_pairs}
    assert set(pairs) == {"control__rx_channel", "control__tx_channel", "rx_channel__tx_channel"}

    ctl_tx = pairs["control__tx_channel"]
    assert ctl_tx.direct_link_count == 7
    assert ctl_tx.clock_domain_status == "same_clock"
    assert ctl_tx.shared_clocks == ["PCLK"]
    assert "bidirectional_signals" in ctl_tx.risk_flags
    assert "multi_sink_fanout" in ctl_tx.risk_flags
    assert "PWDATA" in ctl_tx.shared_top_inputs

    rx_tx = pairs["rx_channel__tx_channel"]
    assert rx_tx.direct_link_count == 0
    assert rx_tx.transformed_link_count == 1
    assert "has_combinational_glue" in rx_tx.risk_flags
    assert rx_tx.links[0].path_kind == "combinational_glue"
    assert rx_tx.links[0].requires_alignment_review is True


def test_decompose_detects_cdc_and_intermediary_module_paths(tmp_path):
    """Distinct procedural clocks trigger possible_cdc and A->M->B hops are recorded as intermediary_paths."""
    (tmp_path / "src_mod.sv").write_text(
        """module src_mod(input logic clk_a, output logic [7:0] d_out);
  always @(posedge clk_a) d_out <= d_out + 1;
endmodule
""",
        encoding="utf-8",
    )
    (tmp_path / "mid_fifo.sv").write_text(
        """module mid_fifo(input logic clk_a, input logic clk_b, input logic [7:0] in_d, output logic [7:0] out_d);
  logic [7:0] stage;
  always @(posedge clk_a) stage <= in_d;
  always @(posedge clk_b) out_d <= stage;
endmodule
""",
        encoding="utf-8",
    )
    (tmp_path / "dst_mod.sv").write_text(
        """module dst_mod(input logic clk_b, input logic [7:0] d_in, output logic flag);
  always @(posedge clk_b) flag <= ^d_in;
endmodule
""",
        encoding="utf-8",
    )
    (tmp_path / "sys_top.sv").write_text(
        """module sys_top(input logic clk_a, input logic clk_b, output logic flag);
  logic [7:0] w1, w2;
  src_mod u_src(.clk_a(clk_a), .d_out(w1));
  mid_fifo u_mid(.clk_a(clk_a), .clk_b(clk_b), .in_d(w1), .out_d(w2));
  dst_mod u_dst(.clk_b(clk_b), .d_in(w2), .flag(flag));
endmodule
""",
        encoding="utf-8",
    )
    topo = decompose(tmp_path, "sys_top")
    assert len(topo.intermediary_paths) == 1
    hop = topo.intermediary_paths[0]
    assert (hop.source_instance, hop.intermediary_instance, hop.target_instance) == (
        "sys_top.u_src",
        "sys_top.u_mid",
        "sys_top.u_dst",
    )
    pairs = {p.pair_id: p for p in topo.instance_pairs}
    assert pairs["u_mid__u_src"].clock_domain_status == "multi_clock_or_cdc"
    assert "possible_cdc" in pairs["u_mid__u_src"].risk_flags


def test_decompose_parameters_constant_ties_and_generate(tmp_path):
    """Parameter overrides, port-literal ties, top-assign ties, slices and generate blocks work generically."""
    (tmp_path / "sub_a.sv").write_text(
        """module sub_a #(parameter int W = 8) (
  input logic clk,
  input logic [1:0] mode,
  output logic [W-1:0] bus_out
);
  assign bus_out = {W{mode[0]}};
endmodule
""",
        encoding="utf-8",
    )
    (tmp_path / "sub_b.sv").write_text(
        """module sub_b #(parameter int W = 8) (
  input logic clk,
  input logic cfg_en,
  input logic [W-1:0] bus_in,
  output logic done
);
  assign done = cfg_en & bus_in[0];
endmodule
""",
        encoding="utf-8",
    )
    (tmp_path / "top_sys.sv").write_text(
        """module top_sys #(parameter int USE_B = 1) (
  input logic clk,
  output logic done
);
  logic [15:0] wide_bus;
  logic tied_zero;
  assign tied_zero = 1'b0;

  sub_a #(.W(16)) u_a (
    .clk(clk),
    .mode(2'b01),
    .bus_out(wide_bus)
  );

  generate
    if (USE_B) begin : gen_b
      sub_b #(.W(8)) u_b (
        .clk(clk),
        .cfg_en(tied_zero),
        .bus_in(wide_bus[7:0]),
        .done(done)
      );
    end
  endgenerate
endmodule
""",
        encoding="utf-8",
    )

    topo = decompose(tmp_path, "top_sys")
    insts = {i.instance_name: i for i in topo.instances}
    assert set(insts) == {"u_a", "u_b"}
    assert insts["u_a"].parameters["W"].value == "16"
    assert insts["u_a"].parameters["W"].is_overridden is True

    ties = {(t.instance_path, t.port, t.source): t.constant_value for t in topo.constant_ties}
    assert ("top_sys.u_a", "mode", "port_literal") in ties
    assert ("top_sys.u_b", "cfg_en", "top_assign") in ties

    assert len(topo.instance_pairs) == 1
    pair = topo.instance_pairs[0]
    assert "has_parameter_override" in pair.risk_flags
    assert "has_constant_tie" in pair.risk_flags
    assert "has_transformed_connection" in pair.risk_flags
    assert pair.links[0].path_kind == "bit_slice_or_concat"
    assert pair.links[0].target_slice == "[7:0]"


def test_decompose_rejects_escaping_filelist(tmp_path):
    (tmp_path / "filelist.txt").write_text("../outside.sv\n", encoding="utf-8")
    with pytest.raises(ValueError, match="escapes workspace"):
        decompose(tmp_path, "Top")
