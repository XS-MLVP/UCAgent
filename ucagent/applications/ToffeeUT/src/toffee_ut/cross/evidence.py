"""Protocol-agnostic export of verified ToffeeUT baselines, input snapshots, and captures."""

from __future__ import annotations

import json
from pathlib import Path
import shutil

from ..simulation.build_receipts import identities_match_run, selected_wrapper, validate_package_receipts
from ..simulation.pytest_runner import current_run
from ..workspace.layout import project_layout
from ..workspace.paths import digest, direct_path, local_path, write_json
from .contracts import BuildSummary, CaseSummary, CrossEvidence

RTL_SUFFIXES = (".v", ".sv", ".vh", ".svh")
INPUT_SNAPSHOT_DIR = "results/input_snapshot"


def portable_sources(sources: dict[str, str]) -> dict[str, str]:
    """Exclude native compiled packages under dut/ so derived tasks rebuild cleanly."""
    return {name: value for name, value in sources.items() if not name.startswith("dut/")}


def publish_input_snapshot(workspace, project: str, dut: str) -> dict:
    """Copy inventoried RTL and specification inputs into ut_project/results/input_snapshot/.

    Storing a lightweight verbatim copy inside ut_project/results/ makes every Master
    accepted/ archive self-contained for downstream line-by-line RTL and Spec diffing
    without affecting source_identity().
    """
    workspace = Path(workspace).resolve()
    proj_root = local_path(workspace, project, allow_root=True)
    inv_path = direct_path(local_path(proj_root, "results/input_inventory.json"))
    inventory = json.loads(inv_path.read_bytes())

    snap_root = proj_root / INPUT_SNAPSHOT_DIR
    if snap_root.exists():
        shutil.rmtree(snap_root)
    snap_root.mkdir(parents=True, exist_ok=True)

    manifest = {"schema_version": 1, "dut": dut, "rtl": {}, "documents": {}}
    for section in ("rtl", "documents"):
        entries = inventory.get(section) or {}
        if not isinstance(entries, dict):
            continue
        for rel, expected_sha in sorted(entries.items()):
            src = direct_path(local_path(workspace, rel))
            if not src.is_file():
                continue
            actual_sha = digest(src)
            if isinstance(expected_sha, str) and len(expected_sha) == 64 and actual_sha != expected_sha:
                raise ValueError(f"Input {rel} changed before snapshot export (expected {expected_sha}, got {actual_sha})")
            dst = local_path(snap_root, rel)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            manifest[section][rel] = actual_sha

    write_json(snap_root / "snapshot-manifest.json", manifest)
    return manifest


def inspect_verified_build(workspace, project: str, dut: str, *, expected_options: dict | None = None) -> BuildSummary:
    """Validate and extract the exact verified Picker build options for this DUT."""
    layout = project_layout(workspace, dut, project)
    evidence = validate_package_receipts(workspace, layout, expected_options=expected_options)
    receipts = evidence.get("receipts") or []
    if not receipts:
        raise ValueError(f"{dut}: missing verified native build receipt")
    row = receipts[0]
    receipt_path = direct_path(local_path(Path(workspace) / project, row["path"]))
    record = json.loads(receipt_path.read_bytes())
    opts = record["options"]
    return BuildSummary(
        simulator=str(opts["simulator"]),
        source_file=str(opts["source_file"]),
        top=str(opts["top"]),
        export_name=str(opts["export_name"]),
        filelist=[str(x) for x in opts.get("filelist") or []],
        rtl_defines=[str(x) for x in opts.get("rtl_defines") or []],
        include_dirs=[str(x) for x in opts.get("include_dirs") or []],
        timing=bool(opts.get("timing", False)),
        receipt_path=row["path"],
        receipt_sha256=row["sha256"],
    )


def export_cross_evidence(workspace, project: str, dut: str, *, seed=None) -> CrossEvidence:
    """Publish a protocol-agnostic summary and self-contained input snapshot for a completed full UT run."""
    workspace = Path(workspace).resolve()
    layout = project_layout(workspace, dut, project)
    build = inspect_verified_build(workspace, project, dut)
    checked = current_run(workspace, project, dut, full=True, seed=seed)
    record = checked["record"]
    wrapper = selected_wrapper(layout)
    sources = portable_sources(record["source_after"])

    rtl_files = {
        key.removeprefix("workspace:"): value
        for key, value in sorted(sources.items())
        if key.startswith("workspace:") and key.lower().endswith(RTL_SUFFIXES)
    }
    if not rtl_files:
        raise ValueError(f"{dut}: no recorded RTL files found in run {record['run']}")

    spec_files = sorted(k for k in sources if k.startswith("docs/spec/"))
    env_files = sorted(k for k in sources if k.startswith("env/"))
    test_files = sorted(k for k in sources if k.startswith("tests/"))

    cases: dict[str, CaseSummary] = {}
    passing_nodes: list[str] = []
    failing_nodes: list[str] = []
    proj_root = workspace / project

    for node, case in sorted(checked["cases"]["cases"].items()):
        status = case["status"]
        selftest = bool(case.get("selftest", False))
        waves: dict[str, str] = {}
        if not selftest and case.get("waveforms"):
            if not identities_match_run(case.get("native_duts"), checked, wrapper):
                raise ValueError(f"{node}: missing matching native build in run {record['run']}")
            for wf in case["waveforms"]:
                rel = wf.get("path")
                if not isinstance(rel, str) or not rel.startswith(record["run"] + "/"):
                    continue
                wf_path = direct_path(local_path(proj_root, rel))
                if wf_path.is_file():
                    waves[rel] = digest(wf_path)
        cases[node] = CaseSummary(nodeid=node, status=status, selftest=selftest, waveforms=waves)
        if status == "PASS":
            passing_nodes.append(node)
        elif status in ("FAIL", "ERROR"):
            failing_nodes.append(node)

    summary_path = proj_root / "docs/delivery-summary.json"
    summary_sha = digest(direct_path(summary_path)) if summary_path.is_file() else None

    result = CrossEvidence(
        dut=dut,
        run=record["run"],
        seed=record["seed"],
        build=build,
        rtl_files=rtl_files,
        sources=sources,
        spec_files=spec_files,
        env_files=env_files,
        test_files=test_files,
        cases=cases,
        passing_nodes=passing_nodes,
        failing_nodes=failing_nodes,
        delivery_summary_sha256=summary_sha,
    )
    target = direct_path(local_path(workspace, f"{project}/docs/cross-evidence.json"))
    write_json(target, result.model_dump())
    publish_input_snapshot(workspace, project, dut)
    return result
