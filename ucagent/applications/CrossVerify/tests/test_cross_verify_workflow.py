"""End-to-end tests for the focused CrossVerify workflow, fallback topology, per-target supplements, and reconciliation."""

import json
from pathlib import Path
import shutil

import pytest
import yaml

from cross_verify.checkers import CrossVerifyChecker
from cross_verify.audit import (
    CrossAuditReview,
    audit_peer_baseline_alignment,
    evaluate_audit,
    load_peer_summary,
    merge_supplements,
    resolve_pair_and_peers,
)
from cross_verify.plugin import get_plugin
from cross_verify.reconcile import audit_formal_records, reconcile_audit
from cross_verify.topology import decompose
from cross_verify.waveform_tool import InspectCrossWaveform, WaveformQuerySpec, evaluate_waveform_query, parse_predicate_signals
from ucagent.core.plugins import load_plugin, validate_plugin
from ucagent.core.task.contracts import WorkflowRunResult
from ucagent.core.task.result import sha256_file
from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.runtime.workflow_evidence import WorkflowEvidence
from ucagent.runtime.workspace_preparation import PreparationJob
from ucagent.util.config import Config

REPO_ROOT = Path(__file__).resolve().parents[4]
UART_SRC = REPO_ROOT / "examples/uart_16550"


def test_plugin_contract_and_waveform_tool_schema():
    plugin = validate_plugin(get_plugin(), check_dependencies=False)
    assert plugin.name == "cross-verify"
    assert [w.name for w in plugin.workflows] == ["audit"]
    assert plugin.default_workflow == "audit"

    wf = plugin.workflows[0]
    assert set(wf.inputs) == set()
    assert set(wf.optional_inputs) == {"inputs/topology.json"}
    assert set(wf.input_bundles) == {"inputs/peer_a", "inputs/peer_b"}
    assert set(wf.outputs) == {
        "output/topology.json",
        "output/audit.json",
        "output/supplements/peer_a.md",
        "output/supplements/peer_b.md",
    }

    schema = to_mcp_tool(InspectCrossWaveform()).parameters
    assert schema["additionalProperties"] is False

    _, sigs = parse_predicate_signals("tx_busy == 1 and LCR != prev(LCR)")
    assert sigs == ["tx_busy", "LCR"]

    with pytest.raises(ValueError, match="prev"):
        parse_predicate_signals("__import__('os').system('id')")

    merged = merge_supplements(
        "uart_tx",
        [
            "---\ndoc_role: verification_supplement\n---\n\n## XQ-1: Pair A\n",
            "---\ndoc_role: verification_supplement\n---\n\n## XQ-2: Pair B\n",
        ],
    )
    assert "doc_role: verification_supplement" in merged
    assert "merged_sources: 2" in merged
    assert "## XQ-1: Pair A" in merged and "## XQ-2: Pair B" in merged


def _archive_workspace_dir(history_root: Path, task_id: str, client_id: str, workspace: Path, workflow: str):
    """Archive all canonical files under workspace into a Master accepted/ snapshot."""
    accepted = history_root / "task_history" / task_id / client_id / "accepted"
    artifacts = []
    for path in sorted(workspace.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(workspace).as_posix()
        if any(part.startswith(".") for part in Path(rel).parts) or rel.startswith("guide_doc/"):
            continue
        dst = accepted / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dst)
        artifacts.append({"path": rel, "size": dst.stat().st_size, "sha256": sha256_file(dst)})
    receipt = WorkflowRunResult(
        task_id=task_id,
        workflow=workflow,
        client_id=client_id,
        workspace_id=f"ws-{task_id}",
        status="succeeded",
        artifacts=artifacts,
    )
    (accepted / "receipt.json").write_text(receipt.model_dump_json(), encoding="utf-8")


def _stage_and_run_module_ut(
    workspace: Path,
    dut: str,
    rtl_files: list[str],
    requirement_text: str,
    env_code: str,
    test_code: str,
    *,
    seed: int = 17,
):
    """Build and run a real Picker+Verilator ToffeeUT baseline for one uart_16550 submodule."""
    load_plugin("toffee-ut")
    from toffee_ut.cross.evidence import export_cross_evidence, publish_input_snapshot
    from toffee_ut.simulation.dut_build import build_dut
    from toffee_ut.simulation.pytest_runner import run_tests
    from toffee_ut.tools import UTProject
    from toffee_ut.workspace.layout import project_layout
    from toffee_ut.workspace.project_setup import scaffold
    from ucagent.core.agent.configuration import resolve_task_configuration

    dut_dir = workspace / dut
    dut_dir.mkdir(parents=True)
    for fname in rtl_files:
        shutil.copyfile(UART_SRC / fname, dut_dir / fname)
    (dut_dir / "README.md").write_text(f"# {dut}\n\n{requirement_text}\n", encoding="utf-8")

    cfg = resolve_task_configuration(workspace, dut, applications=["toffee-ut:ut"]).cfg
    inv = UTProject(workspace=str(workspace), dut=dut, project="ut_project", cfg=cfg).invoke({"action": "inspect"})
    assert inv["ok"], inv

    scaffold(workspace, dut)
    layout = project_layout(workspace, dut)
    root = layout["root"]
    shutil.copyfile(REPO_ROOT / "examples/ToffeeUT/fixtures.py", root / "conftest.py")
    meta = root / "workspace.json"
    reg = json.loads(meta.read_text(encoding="utf-8"))
    reg["duts"][dut]["environment"] = "conftest.py"
    meta.write_text(json.dumps(reg, indent=2) + "\n", encoding="utf-8")

    (root / "env").mkdir(parents=True, exist_ok=True)
    (root / "env/driver.py").write_text(env_code, encoding="utf-8")
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / f"tests/test_{dut}.py").write_text(test_code, encoding="utf-8")

    spec = {
        "kind": "design",
        "dut": dut,
        "behavior_groups": [{"id": "FG-MAIN", "behavior": requirement_text, "source": f"{dut}/README.md",
                             "responsibility": dut, "requirements": ["REQ-01"]}],
        "checkpoints": [{"id": "CK-01", "requirement": "REQ-01", "stimulus": "Directed",
                         "observation": "Public outputs", "comparison": requirement_text}],
        "requirements": [{"id": "REQ-01", "statement": requirement_text,
                          "precondition": "Active clock and reset released.",
                          "observation": "DUT outputs", "timing": "At PCLK posedge",
                          "source": f"{dut}/README.md", "basis": "confirmed"}],
    }
    (root / layout["design_spec"]).write_text(
        f"# {dut} design\n\n```yaml\n{yaml.safe_dump(spec, sort_keys=False)}```\n", encoding="utf-8"
    )

    main_rtl = f"{dut}/{rtl_files[0]}"
    extra = [f"{dut}/{f}" for f in rtl_files[1:]]
    built = build_dut(workspace, dut, "ut_project", main_rtl, filelist=extra, simulator="verilator")
    assert built["ok"], built
    run_res = run_tests(workspace, dut, "ut_project", seed=seed, line_coverage_required=False)
    assert run_res.get("ok") or run_res.get("run"), run_res
    publish_input_snapshot(workspace, "ut_project", dut)
    evidence = export_cross_evidence(workspace, "ut_project", dut, seed=seed)
    return evidence


@pytest.mark.skipif(shutil.which("picker") is None or shutil.which("verilator") is None,
                    reason="Real Picker and Verilator required for end-to-end uart_16550 test")
def test_end_to_end_uart_16550_dynamic_lcr_cross_verify(tmp_path):
    """Real unmodified uart_16550: 1-workflow audit (with pyslang fallback) -> incremental UT -> deterministic reconcile."""
    load_plugin("toffee-ut")
    from toffee_ut.checkers.link import ToffeeUTLinkChecker
    from toffee_ut.simulation.dut_build import build_dut
    from toffee_ut.simulation.pytest_runner import current_run, run_tests
    from toffee_ut.workflows.incremental import get_workflow as get_inc_workflow

    history_root = tmp_path / "master_db"
    evidence_store = WorkflowEvidence(history_root)

    # 1. Independent UT for uart_register_file (dynamically changes LCR via APB while tx_busy == 1)
    ctl_ws = tmp_path / "task1_control"
    ctl_env = """from toffee import ClockCycles, FallingEdge

async def apb_write(dut, addr, data):
    await FallingEdge(dut.PCLK)
    dut.PSEL.value = 1
    dut.PWRITE.value = 1
    dut.PENABLE.value = 0
    dut.PADDR.value = addr
    dut.PWDATA.value = data
    await ClockCycles(dut.PCLK, 1)
    await FallingEdge(dut.PCLK)
    dut.PENABLE.value = 1
    for _ in range(8):
        await ClockCycles(dut.PCLK, 1)
        if dut.PREADY.value:
            break
    await FallingEdge(dut.PCLK)
    dut.PSEL.value = 0
    dut.PENABLE.value = 0
    dut.PWRITE.value = 0
    await ClockCycles(dut.PCLK, 1)
"""
    ctl_test = """import pytest
from toffee import ClockCycles, Execution, FallingEdge, XCommClockBackend
from env.driver import apb_write

CATEGORIES = ("main",)

@pytest.mark.asyncio
@pytest.mark.scenario("S1")
async def test_dynamic_lcr_during_tx_busy(native_dut, verify):
    dut = native_dut
    for pin in (dut.PRESETn, dut.PSEL, dut.PENABLE, dut.PWRITE, dut.PADDR, dut.PWDATA,
                dut.tx_busy, dut.tx_fifo_empty, dut.tx_fifo_full):
        pin.AsImmWrite()
    dut.InitClock("PCLK")
    async with Execution(XCommClockBackend(dut)):
        dut.PRESETn.value = 0
        dut.PSEL.value = 0
        dut.PENABLE.value = 0
        dut.PWRITE.value = 0
        dut.tx_busy.value = 0
        dut.tx_fifo_empty.value = 1
        dut.tx_fifo_full.value = 0
        await ClockCycles(dut.PCLK, 2)
        await FallingEdge(dut.PCLK)
        dut.PRESETn.value = 1
        await ClockCycles(dut.PCLK, 1)
        await apb_write(dut, 0x3, 0x03)
        verify(dut.LCR.value, 0x03, "main")
        await FallingEdge(dut.PCLK)
        dut.tx_busy.value = 1
        await ClockCycles(dut.PCLK, 1)
        await apb_write(dut, 0x3, 0x00)
        verify(dut.LCR.value, 0x00, "main")
        await ClockCycles(dut.PCLK, 2)
"""
    ctl_ev = _stage_and_run_module_ut(
        ctl_ws,
        "uart_register_file",
        ["uart_register_file.sv"],
        "APB writes to LCR (addr 0x3) update LCR output immediately regardless of tx_busy.",
        ctl_env,
        ctl_test,
    )
    assert ctl_ev.passing_nodes == ["tests/test_uart_register_file.py::test_dynamic_lcr_during_tx_busy"]
    _archive_workspace_dir(history_root, "task-1", "c1", ctl_ws, "toffee-ut:ut")

    # 2. Independent UT for uart_tx (holds LCR constant at 8N1=0x03 during frame transmission -> passes!)
    tx_ws = tmp_path / "task2_tx"
    tx_env = """from toffee import ClockCycles, Execution, FallingEdge, XCommClockBackend

async def send_and_capture_bits(dut, byte_val, initial_lcr, *, mutate_lcr_at=None, new_lcr=0x00):
    for pin in (dut.PRESETn, dut.enable, dut.tx_fifo_push, dut.LCR, dut.PWDATA):
        pin.AsImmWrite()
    dut.InitClock("PCLK")
    async with Execution(XCommClockBackend(dut)):
        dut.PRESETn.value = 0
        dut.tx_fifo_push.value = 0
        dut.PWDATA.value = 0
        dut.LCR.value = initial_lcr
        dut.enable.value = 1
        await ClockCycles(dut.PCLK, 2)
        await FallingEdge(dut.PCLK)
        dut.PRESETn.value = 1
        dut.PWDATA.value = byte_val
        dut.tx_fifo_push.value = 1
        await ClockCycles(dut.PCLK, 1)
        await FallingEdge(dut.PCLK)
        dut.tx_fifo_push.value = 0
        samples = []
        for cycle in range(180):
            if mutate_lcr_at is not None and cycle == mutate_lcr_at:
                await FallingEdge(dut.PCLK)
                dut.LCR.value = new_lcr
            await ClockCycles(dut.PCLK, 1)
            samples.append((int(dut.busy.value), int(dut.TXD.value)))
            if cycle > 20 and int(dut.busy.value) == 0:
                break
        return samples
"""
    tx_test = """import pytest
from env.driver import send_and_capture_bits

CATEGORIES = ("main",)

@pytest.mark.asyncio
@pytest.mark.scenario("S1")
async def test_static_8n1_frame(native_dut, verify):
    # Isolated UT holds LCR=0x03 (8N1) constant for the whole frame (10 bit-times * 16 cycles = ~160 cycles)
    samples = await send_and_capture_bits(native_dut, 0xA5, 0x03)
    busy_cycles = sum(1 for busy, _ in samples if busy == 1)
    verify(busy_cycles >= 155, True, "main")
"""
    tx_ev = _stage_and_run_module_ut(
        tx_ws,
        "uart_tx",
        ["uart_tx.sv", "uart_tx_fifo.sv"],
        "An active 8N1 UART TX frame initiated with LCR=0x03 must transmit all 8 data bits (~160 busy cycles).",
        tx_env,
        tx_test,
    )
    assert tx_ev.passing_nodes == ["tests/test_uart_tx.py::test_static_8n1_frame"]
    _archive_workspace_dir(history_root, "task-2", "c2", tx_ws, "toffee-ut:ut")

    # 3. Prepare cross-verify:audit WITHOUT inputs/topology.json (exercises pyslang fallback + pair auto-inference!)
    plugin = get_plugin()
    audit_wf = plugin.workflows[0]
    bundle_a = evidence_store.bundle("task-1", "c1", prefix="ut_project", include=["docs/*", "env/*", "tests/*", "results/*"])
    bundle_b = evidence_store.bundle("task-2", "c2", prefix="ut_project", include=["docs/*", "env/*", "tests/*", "results/*"])

    audit_ws = tmp_path / "task3_audit"
    prep_job = PreparationJob(
        audit_wf,
        UART_SRC,
        audit_ws,
        "uart_16550",
        {},  # omit pair_id to verify unique auto-inference from peer_a & peer_b bundles!
        input_bundles=[("inputs/peer_a", *bundle_a), ("inputs/peer_b", *bundle_b)],
    )
    prep_job.execute()
    assert prep_job.error is None, prep_job.error

    audit_cfg = Config({
        "write_dirs": ["output/topology.json", "output/review.json", "output/audit.json", "output/supplements"],
        "un_write_dirs": ["inputs"],
    })

    # Stage 1: prepare_topology (internal pyslang fallback + baseline snapshot RTL alignment)
    topo_checker = CrossVerifyChecker("topology", "uart_16550", audit_cfg)
    topo_checker.set_workspace(str(audit_ws))
    ok_t, topo_out = topo_checker.do_check(is_complete=True)
    assert ok_t, topo_out
    assert topo_out["topology_source"] == "pyslang_fallback"
    assert topo_out["selected_pair_id"] == "control__tx_channel"
    assert topo_out["peer_a"]["baseline_alignment"] == "aligned"
    assert topo_out["peer_b"]["baseline_alignment"] == "aligned"
    assert (audit_ws / "output/topology.json").is_file()

    # Verify baseline RTL drift detection catches a modified top RTL relative to peer input_snapshot
    drifted_topo = decompose(audit_ws, "uart_16550")
    drifted_topo = drifted_topo.model_copy(
        update={"rtl_files": {**drifted_topo.rtl_files, "uart_tx.sv": "0" * 64}}
    )
    drift_res = audit_peer_baseline_alignment(audit_ws, "peer_b", drifted_topo)
    assert drift_res["source"] == "input_snapshot"
    assert drift_res["status"] == "rtl_drift_detected"
    assert drift_res["drifted_files"][0]["top_path"] == "uart_tx.sv"

    # Verify order-independent peer mounting (peer_a=uart_tx, peer_b=uart_register_file) AND standard UT archive fallback (no cross-evidence.json)!
    swapped_ws = tmp_path / "task3_swapped_std"
    shutil.copytree(UART_SRC, swapped_ws)
    shutil.copytree(tx_ws / "ut_project", swapped_ws / "inputs/peer_a")
    shutil.copytree(ctl_ws / "ut_project", swapped_ws / "inputs/peer_b")
    # Remove cross-evidence.json from BOTH peers to verify standard ToffeeUT archive fallback!
    (swapped_ws / "inputs/peer_a/docs/cross-evidence.json").unlink()
    (swapped_ws / "inputs/peer_b/docs/cross-evidence.json").unlink()
    swapped_topo = decompose(swapped_ws, "uart_16550")
    swapped_pair, swapped_peers = resolve_pair_and_peers(swapped_ws, swapped_topo, None)
    assert swapped_pair.pair_id == "control__tx_channel"
    assert swapped_peers["peer_a"]["instance"] == "uart_16550.tx_channel"
    assert swapped_peers["peer_a"]["summary"]["source"] == "standard_ut_archive"
    assert swapped_peers["peer_b"]["instance"] == "uart_16550.control"
    assert swapped_peers["peer_b"]["summary"]["source"] == "standard_ut_archive"
    std_wf = evaluate_waveform_query(
        swapped_ws,
        WaveformQuerySpec(
            side="peer_b",
            nodeid="tests/test_uart_register_file.py::test_dynamic_lcr_during_tx_busy",
            action="predicate_stats",
            clock="PCLK",
            predicate="tx_busy == 1 and LCR != prev(LCR)",
        ),
    )
    assert std_wf["matched_edges"] >= 1

    # Also verify optional external inputs/topology.json path validates cleanly
    (audit_ws / "inputs/topology.json").write_bytes((audit_ws / "output/topology.json").read_bytes())
    ok_ext, ext_out = topo_checker.do_check(is_complete=True)
    assert ok_ext, ext_out
    assert ext_out["topology_source"] == "external_input"
    (audit_ws / "inputs/topology.json").unlink()

    # Verify InspectCrossWaveform works directly on BOTH real peer FST captures!
    q_ctl = WaveformQuerySpec(
        side="peer_a",
        nodeid="tests/test_uart_register_file.py::test_dynamic_lcr_during_tx_busy",
        action="predicate_stats",
        clock="PCLK",
        predicate="tx_busy == 1 and LCR != prev(LCR)",
    )
    res_ctl = evaluate_waveform_query(audit_ws, q_ctl)
    assert res_ctl["matched_edges"] >= 1, res_ctl

    q_tx = WaveformQuerySpec(
        side="peer_b",
        nodeid="tests/test_uart_tx.py::test_static_8n1_frame",
        action="value_profile",
        clock="PCLK",
        signals=["LCR"],
    )
    res_tx = evaluate_waveform_query(audit_ws, q_tx)
    assert res_tx["profiles"]["LCR"]["changes"] == 0, res_tx

    # Stage 2: audit_pair — write agent review (1 blind-spot on peer_b + 1 top_structural_defect)
    review = {
        "pair_id": "control__tx_channel",
        "summary": "uart_register_file mutates LCR while tx_busy=1, while uart_tx UT holds LCR constant at 0x03.",
        "findings": [
            {
                "title": "Mid-frame LCR change truncates active uart_tx transmission",
                "category": "config_or_param_mismatch",
                "target_side": "peer_b",
                "hypothesis": "uart_tx reads LCR live in BIT4..BIT6 without latching; changing LCR from 0x03 to 0x00 while busy truncates the 8-bit frame.",
                "objective": "Test uart_tx when LCR changes from 0x03 (8N1) to 0x00 (5N1) mid-frame while busy==1.",
                "stimulus_plan": "Start transmitting 0xA5 with LCR=0x03, then switch LCR to 0x00 at cycle 40 while busy==1.",
                "expected_oracle": "Active 8N1 frame should still transmit all 8 data bits (~160 busy cycles) per REQ-01.",
                "cited_requirements": ["REQ-01"],
                "link_citations": [
                    {
                        "source_instance": "uart_16550.control",
                        "source_port": "LCR",
                        "target_instance": "uart_16550.tx_channel",
                        "target_port": "LCR",
                    }
                ],
                "source_citations": [
                    {
                        "side": "peer_b",
                        "path": "env/driver.py",
                        "line": 11,
                        "excerpt": "dut.LCR.value = initial_lcr",
                    }
                ],
                "waveform_citations": [
                    {
                        "query": q_ctl.model_dump(),
                        "expected_metrics": {"matched_edges": res_ctl["matched_edges"]},
                    },
                    {
                        "query": q_tx.model_dump(),
                        "expected_metrics": {"total_edges": res_tx["total_edges"]},
                    },
                ],
                "recommended_action": "dispatch_incremental_ut",
            },
            {
                "title": "Top-level loopback mux cuts off internal TXDout->RXDin serial path",
                "category": "top_structural_defect",
                "target_side": "peer_a",
                "hypothesis": "Top-level combinational loopback mux drives RXDin from TXD (forced 1'b1 when loopback=1) instead of TXDout.",
                "objective": "Confirm top-level loopback wiring cuts off internal TX->RX serial loopback.",
                "stimulus_plan": "Enable loopback bit in MCR and send a byte through TX.",
                "expected_oracle": "RXDin receives TXDout while external TXD remains idle high.",
                "source_citations": [
                    {
                        "side": "top",
                        "path": "uart_16550.sv",
                        "line": 164,
                        "excerpt": "assign RXDin = loopback ? TXD : RXD;",
                    }
                ],
                "recommended_action": "defer_to_it",
                "integration_item": {
                    "instances": ["uart_16550.control", "uart_16550.tx_channel"],
                    "preconditions": "MCR.loopback asserted in uart_16550 top.",
                    "trigger_sequence": "Push byte into TX FIFO while loopback=1.",
                    "observed_signals": ["TXD", "RXDin", "TXDout"],
                    "pass_criteria": "Top-level loopback routes TXDout to RXDin without leaking to TXD.",
                },
            },
        ],
    }
    (audit_ws / "output").mkdir(parents=True, exist_ok=True)
    (audit_ws / "output/review.json").write_text(json.dumps(review, indent=2), encoding="utf-8")

    # Anti-fabrication test 1: tampering expected_metrics MUST fail checker!
    bad_review = json.loads(json.dumps(review))
    bad_review["findings"][0]["waveform_citations"][0]["expected_metrics"]["matched_edges"] = 999
    with pytest.raises(ValueError, match="Waveform citation replay mismatch"):
        evaluate_audit(audit_ws, "uart_16550", CrossAuditReview.model_validate(bad_review))

    # Anti-fabrication test 2: top_structural_defect without side='top' or link_citations MUST fail validation!
    bad_struct = json.loads(json.dumps(review))
    bad_struct["findings"][1]["source_citations"] = [
        {"side": "peer_a", "path": "env/driver.py", "line": 3, "excerpt": "async def apb_write(dut, addr, data):"}
    ]
    with pytest.raises(ValueError, match="top_structural_defect"):
        CrossAuditReview.model_validate(bad_struct)

    audit_checker = CrossVerifyChecker("audit", "uart_16550", audit_cfg)
    audit_checker.set_workspace(str(audit_ws))
    ok, audit_summary = audit_checker.do_check(is_complete=True)
    assert ok, audit_summary
    assert audit_summary["decision"] == "dispatch"
    assert audit_summary["top_structural_defect_count"] == 1
    assert audit_summary["pillar_counts"] == {
        "missed_blind_spots": 1,
        "failure_triage": 0,
        "top_structural_defects": 1,
        "deferred_it": 0,
    }
    assert audit_summary["supplements"]["peer_a"]["finding_count"] == 0
    assert audit_summary["supplements"]["peer_b"]["finding_count"] == 1
    assert audit_summary["it_checklist_count"] == 1
    finding_id = audit_summary["dispatchable_finding_ids"][0]

    # Per-target supplement isolation check
    supp_a = (audit_ws / "output/supplements/peer_a.md").read_text(encoding="utf-8")
    supp_b = (audit_ws / "output/supplements/peer_b.md").read_text(encoding="utf-8")
    assert "dispatchable_count: 0" in supp_a and finding_id not in supp_a
    assert "doc_role: verification_supplement" in supp_b and finding_id in supp_b
    _archive_workspace_dir(history_root, "task-3", "c3", audit_ws, "cross-verify:audit")

    # 4. Execute generic 4-stage Diff-Driven toffee-ut:incremental on uart_tx consuming ONLY peer_b.md!
    inc_wf = get_inc_workflow(Path(load_plugin("toffee-ut").plugin.root))
    supp_b_art = evidence_store.artifact("task-3", "c3", "output/supplements/peer_b.md")
    baseline_tx = evidence_store.bundle("task-2", "c2", prefix="ut_project", exclude=["dut/*"])
    inc_ws = tmp_path / "task4_incremental"
    inc_job = PreparationJob(
        inc_wf,
        tx_ws / "uart_tx",
        inc_ws,
        "uart_tx",
        {},
        inputs=[("inputs/extra_spec.md", *supp_b_art)],
        input_bundles=[("inputs/baseline", *baseline_tx)],
    )
    inc_job.execute()
    assert inc_job.error is None, inc_job.error

    inc_cfg = Config({"write_dirs": ["ut_project"], "un_write_dirs": ["inputs", "uart_tx"]})

    # Stage 1: diff_and_impact
    diff_checker = ToffeeUTLinkChecker("diff", "uart_tx", inc_cfg)
    diff_checker.set_workspace(str(inc_ws))
    ok_d0, d0 = diff_checker.do_check()
    assert not ok_d0 and d0["error_code"] == "UT_INCREMENTAL_IMPACT_PLAN_MISSING"
    diff_sha = d0["diff_report_sha256"]

    impact_plan = {
        "diff_report_sha256": diff_sha,
        "summary": "Add mid-frame LCR mutation scenario from verification_supplement inputs/extra_spec.md.",
        "affected_requirements": ["REQ-01"],
        "new_scenarios_or_hazards": ["S-MID-FRAME-LCR"],
        "planned_env_changes": [],
        "planned_test_changes": [
            {
                "target": "tests/test_uart_tx.py::test_mid_frame_lcr_mutation",
                "action": "add",
                "reason": "Exercise dynamic LCR mutation during active TX frame.",
                "linked_diff_paths": ["inputs/extra_spec.md"],
            }
        ],
    }
    (inc_ws / "ut_project/docs/impact-plan.json").write_text(json.dumps(impact_plan, indent=2), encoding="utf-8")
    ok_d1, d1 = diff_checker.do_check(is_complete=True)
    assert ok_d1, d1
    assert d1["has_supplement_doc_changes"] is True and d1["has_rtl_changes"] is False

    # Stage 2: update_contracts
    (inc_ws / "ut_project/docs/spec/verification/uart_tx.md").parent.mkdir(parents=True, exist_ok=True)
    (inc_ws / "ut_project/docs/spec/verification/uart_tx.md").write_text(
        "# uart_tx verification\n\n```yaml\n"
        + yaml.safe_dump({
            "kind": "verification",
            "dut": "uart_tx",
            "scenarios": [
                {"id": "S1", "requirement": "REQ-01"},
                {"id": "S-MID-FRAME-LCR", "requirement": "REQ-01", "source": "inputs/extra_spec.md"},
            ],
        }, sort_keys=False)
        + "```\n",
        encoding="utf-8",
    )
    contract_checker = ToffeeUTLinkChecker("contracts", "uart_tx", inc_cfg)
    contract_checker.set_workspace(str(inc_ws))
    ok_c, c_out = contract_checker.do_check(is_complete=True)
    assert ok_c, c_out
    assert "S-MID-FRAME-LCR" in c_out["added_scenarios"]

    # Stage 3: implement_and_verify
    inc_built = build_dut(inc_ws, "uart_tx", "ut_project", "uart_tx/uart_tx.sv",
                          filelist=["uart_tx/uart_tx_fifo.sv"], simulator="verilator")
    assert inc_built["ok"], inc_built
    existing_tx_test = (inc_ws / "ut_project/tests/test_uart_tx.py").read_text(encoding="utf-8")
    (inc_ws / "ut_project/tests/test_uart_tx.py").write_text(
        existing_tx_test
        + """

@pytest.mark.asyncio
@pytest.mark.scenario("S-MID-FRAME-LCR")
async def test_mid_frame_lcr_mutation(native_dut, verify):
    # Start 8N1 frame (LCR=0x03), switch LCR to 5N1 (0x00) at cycle 40 while busy==1
    samples = await send_and_capture_bits(native_dut, 0xA5, 0x03, mutate_lcr_at=40, new_lcr=0x00)
    busy_cycles = sum(1 for busy, _ in samples if busy == 1)
    verify(busy_cycles >= 155, True, "main")
""",
        encoding="utf-8",
    )

    run_tests(inc_ws, "uart_tx", "ut_project", seed=17, line_coverage_required=False)
    full_run = current_run(inc_ws, "ut_project", "uart_tx", full=True, seed=17)
    assert full_run["cases"]["cases"]["tests/test_uart_tx.py::test_static_8n1_frame"]["status"] == "PASS"
    assert full_run["cases"]["cases"]["tests/test_uart_tx.py::test_mid_frame_lcr_mutation"]["status"] == "FAIL"

    run_tests(
        inc_ws,
        "uart_tx",
        "ut_project",
        targets=["tests/test_uart_tx.py::test_mid_frame_lcr_mutation"],
        seed=17,
        line_coverage_required=False,
    )
    replay_run = current_run(inc_ws, "ut_project", "uart_tx", seed=17)
    assert replay_run["cases"]["cases"]["tests/test_uart_tx.py::test_mid_frame_lcr_mutation"]["status"] == "FAIL"

    verify_checker = ToffeeUTLinkChecker("verify", "uart_tx", inc_cfg)
    verify_checker.set_workspace(str(inc_ws))
    ok_v, v_out = verify_checker.do_check(is_complete=True)
    assert ok_v, v_out
    assert v_out["added_nodes"] == ["tests/test_uart_tx.py::test_mid_frame_lcr_mutation"]

    # Stage 4: triage_and_publish
    inc_case = full_run["cases"]["cases"]["tests/test_uart_tx.py::test_mid_frame_lcr_mutation"]
    inc_fst = inc_ws / "ut_project" / inc_case["waveforms"][0]["path"]
    from toffee_ut.waveforms.query import WaveQuery, read_waveform_capture
    cat = read_waveform_capture(inc_fst, WaveQuery(signal_limit=200), cache_metadata=False)
    end_tick = cat["end_time"]

    pub_checker = ToffeeUTLinkChecker("publish", "uart_tx", inc_cfg)
    pub_checker.set_workspace(str(inc_ws))

    # Guard 1: fabricated requirement ID MUST be rejected!
    bad_req_assessment = {
        "diff_report_sha256": diff_sha,
        "verdict": "confirmed_rtl_defect",
        "executed_target_nodes": ["tests/test_uart_tx.py::test_mid_frame_lcr_mutation"],
        "rationale": "Claims unrecorded requirement.",
        "independent_requirement": "REQ-NONEXISTENT",
        "first_deviation": {
            "run": full_run["record"]["run"],
            "nodeid": "tests/test_uart_tx.py::test_mid_frame_lcr_mutation",
            "signal": "busy",
            "tick": end_tick,
            "expected": "1",
            "actual": "0",
        },
    }
    (inc_ws / "ut_project/docs/incremental-assessment.json").write_text(json.dumps(bad_req_assessment), encoding="utf-8")
    ok_bad, err_bad = pub_checker.do_check(is_complete=True)
    assert not ok_bad and "REQ-NONEXISTENT" in err_bad["error"]

    # Guard 2: fabricated actual signal value contradicting the real FST at end_tick MUST be rejected!
    bad_wave_assessment = {
        **bad_req_assessment,
        "independent_requirement": "REQ-01",
        "first_deviation": {
            **bad_req_assessment["first_deviation"],
            "actual": "1 (fabricated contradiction of busy=0 at end_tick)",
        },
    }
    (inc_ws / "ut_project/docs/incremental-assessment.json").write_text(json.dumps(bad_wave_assessment), encoding="utf-8")
    ok_bad2, err_bad2 = pub_checker.do_check(is_complete=True)
    assert not ok_bad2 and "disagrees with FST" in err_bad2["error"]

    # Honest assessment passes and surfaces extra_spec_sha256!
    assessment = {
        "diff_report_sha256": diff_sha,
        "verdict": "confirmed_rtl_defect",
        "executed_target_nodes": ["tests/test_uart_tx.py::test_mid_frame_lcr_mutation"],
        "rationale": "uart_tx reads LCR combinational input directly during BIT4..BIT6 instead of latching it on IDLE->START; switching LCR from 0x03 to 0x00 mid-frame truncates the 8-bit frame after BIT4.",
        "independent_requirement": "REQ-01",
        "first_deviation": {
            "run": full_run["record"]["run"],
            "nodeid": "tests/test_uart_tx.py::test_mid_frame_lcr_mutation",
            "signal": "busy",
            "tick": end_tick,
            "expected": "1 (transmitting remaining bits of 8N1 frame)",
            "actual": "0 (frame terminated early as 5N1)",
        },
        "item_verdicts": [
            {
                "ref": finding_id,
                "nodes": ["tests/test_uart_tx.py::test_mid_frame_lcr_mutation"],
                "verdict": "confirmed_rtl_defect",
                "summary": "Mid-frame LCR mutation truncated 8N1 transmission.",
            }
        ],
        "remaining_questions": ["Verify whether system software/firmware permits LCR writes during active TX."],
    }
    (inc_ws / "ut_project/docs/incremental-assessment.json").write_text(json.dumps(assessment, indent=2), encoding="utf-8")

    ok, inc_out = pub_checker.do_check(is_complete=True)
    assert ok, inc_out
    assert inc_out["verdict"] == "confirmed_rtl_defect"
    assert inc_out["extra_spec_sha256"] == json.loads((audit_ws / "output/audit.json").read_bytes())["supplements"]["peer_b"]["sha256"]
    assert inc_out["confirmed_requirement"]["id"] == "REQ-01"
    assert inc_out["verified_first_deviation"]["observed_bits"] == "0"
    assert inc_out["next_baseline_ready"] is True

    # 5. Deterministic zero-LLM reconciliation via cross_verify.reconcile!
    rec = reconcile_audit(
        audit_ws / "output/audit.json",
        incremental_results=[inc_ws / "ut_project"],
    )
    assert rec["incremental_audits"]["peer_b"]["archive_verified"] is True
    assert rec["incremental_audits"]["peer_b"]["local_defect_status"] == "confirmed_rtl_defect"
    assert rec["incremental_audits"]["peer_b"]["configuration_reachability"] == "unresolved"
    assert len(rec["top_structural_defects"]) == 1
    assert rec["minimal_it_checklist"][0]["priority"] == "high_structural_defect"
    by_id = {row["finding_id"]: row for row in rec["finding_statuses"]}
    assert by_id[finding_id]["local_defect_status"] == "confirmed_rtl_defect"
    assert by_id[finding_id]["verdict_granularity"] == "per_finding"
    assert by_id[finding_id]["configuration_reachability"] == "unresolved"
    assert len(rec["minimal_it_checklist"]) == 2  # 1 top_structural_defect + 1 incremental joint-reachability item

    # Anti-spoofing: forged item_verdict claiming PASS on a failing node MUST fail reconciliation!
    forged_iv_res = tmp_path / "forged-item-verdict.json"
    forged_iv_data = json.loads((inc_ws / "ut_project/docs/incremental-result.json").read_bytes())
    forged_iv_data["assessment"]["item_verdicts"][0]["verdict"] = "no_violation_observed"
    forged_iv_res.write_text(json.dumps(forged_iv_data), encoding="utf-8")
    with pytest.raises(ValueError, match="item_verdicts"):
        reconcile_audit(audit_ws / "output/audit.json", incremental_results={"peer_b": forged_iv_res})

    # Anti-spoofing: mismatched extra_spec_sha256 MUST fail reconciliation
    tampered_res = tmp_path / "tampered-incremental-result.json"
    tampered_data = json.loads((inc_ws / "ut_project/docs/incremental-result.json").read_bytes())
    tampered_data["extra_spec_sha256"] = "f" * 64
    tampered_res.write_text(json.dumps(tampered_data), encoding="utf-8")
    with pytest.raises(ValueError, match="extra_spec_sha256"):
        reconcile_audit(audit_ws / "output/audit.json", incremental_results={"peer_b": tampered_res})

    # 6. Formal RQ2 strong-invariant gate (anti-false-exclusion) inside deterministic reconciler!
    formal_dir = tmp_path / "formal_audit_case"
    formal_dir.mkdir()
    entry_stub = {"target_instance": "uart_16550.tx_channel"}

    # 6a. TRIVIALLY_TRUE must stay unresolved
    (formal_dir / ".formal_records.yaml").write_text(
        yaml.safe_dump({"run_results": {"P_INV": {"status": "TRIVIALLY_TRUE"}}}), encoding="utf-8"
    )
    reach, audit = audit_formal_records(formal_dir, entry_stub, "P_INV")
    assert reach == "unresolved" and audit["vacuous"] is True

    # 6b. Unverified external assumption must stay unresolved
    (formal_dir / ".formal_records.yaml").write_text(
        yaml.safe_dump({
            "run_results": {
                "P_INV": {
                    "status": "PROVEN",
                    "vacuous": False,
                    "assumptions": [{"name": "A_EXT", "verified_basis": "manual_guess"}],
                }
            }
        }),
        encoding="utf-8",
    )
    reach, audit = audit_formal_records(formal_dir, entry_stub, "P_INV")
    assert reach == "unresolved" and audit["unverified_assumption_count"] == 1

    # 6c. PROVEN + non-vacuous + structural/no external assumptions allows scoped exclusion without closing root cause
    (formal_dir / ".formal_records.yaml").write_text(
        yaml.safe_dump({
            "run_results": {
                "P_INV": {
                    "status": "PROVEN",
                    "vacuous": False,
                    "assumptions": [{"name": "A_TIE", "verified_basis": "constant_tie"}],
                }
            }
        }),
        encoding="utf-8",
    )
    reach, audit = audit_formal_records(formal_dir, entry_stub, "P_INV")
    assert reach == "excluded_in_target_config" and audit["root_cause_closed"] is False
    rec_formal = reconcile_audit(
        audit_ws / "output/audit.json",
        incremental_results=[inc_ws / "ut_project"],
        formal_records={finding_id: (formal_dir, "P_INV")},
    )
    by_id_formal = {row["finding_id"]: row for row in rec_formal["finding_statuses"]}
    assert by_id_formal[finding_id]["configuration_reachability"] == "excluded_in_target_config"
    assert rec_formal["formal_audits"][finding_id]["root_cause_closed"] is False
