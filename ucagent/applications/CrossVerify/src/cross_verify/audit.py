"""Generic cross-module audit, optional topology fallback, baseline alignment, and per-target supplements."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, StringConstraints, model_validator
from typing_extensions import Annotated

from ucagent import PreparationOptions
from ucagent.core.plugins import load_plugin

from .paths import direct_path
from .topology import Contract, InstancePair, Topology, decompose
from .waveform_tool import WaveformQuerySpec, evaluate_waveform_query

MAX_FINDINGS = 12
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]

AUDIT_OPTIONAL_INPUTS = {
    "inputs/topology.json": (
        "Optional accepted topology decomposition (for example from an upstream SoC/module decomposition workflow). "
        "When omitted, CrossVerify elaborates the top RTL internally with pyslang as a fallback."
    ),
}
AUDIT_BUNDLES = {
    "inputs/peer_a": "Accepted ut_project bundle for instance_a (docs/, env/, tests/, results/)",
    "inputs/peer_b": "Accepted ut_project bundle for instance_b (docs/, env/, tests/, results/)",
}
SUPPLEMENT_PATHS = {
    "peer_a": "output/supplements/peer_a.md",
    "peer_b": "output/supplements/peer_b.md",
}


class AuditPreparation(PreparationOptions):
    """Select an adjacent instance pair and optional elaboration overrides for cross-module audit."""

    pair_id: str | None = Field(
        default=None,
        description="Exact pair_id from topology.json instance_pairs. Auto-inferred from peer bundles when unambiguous.",
    )
    filelist: str | None = Field(default=None, description="Optional workspace-relative filelist path.")
    include_dirs: list[str] = Field(default_factory=list, description="Optional workspace-relative include directories.")
    defines: list[str] = Field(default_factory=list, description="Optional preprocessor macro definitions (NAME or NAME=VAL).")
    param_overrides: dict[str, str] = Field(default_factory=dict, description="Optional top-level parameter overrides.")


class LinkCitation(Contract):
    source_instance: Short
    source_port: Short
    target_instance: Short
    target_port: Short


class SourceCitation(Contract):
    side: Literal["peer_a", "peer_b", "top"]
    path: Short = Field(description="Path relative to inputs/<side>/ (or top workspace for side='top').")
    line: int = Field(ge=1)
    excerpt: Annotated[str, StringConstraints(min_length=1, max_length=600)]


class WaveformCitation(Contract):
    query: WaveformQuerySpec
    expected_metrics: dict[str, Any] = Field(
        default_factory=dict,
        description="Subset of scalar metrics from InspectCrossWaveform to verify on deterministic replay "
                    "(e.g. matched_edges, max_consecutive_edges, first_match_tick).",
    )


class IntegrationChecklistItem(Contract):
    instances: list[Short] = Field(min_length=2, max_length=16)
    preconditions: Text
    trigger_sequence: Text
    observed_signals: list[Short] = Field(min_length=1, max_length=32)
    pass_criteria: Text


class ProposedFinding(Contract):
    title: Short
    category: Literal[
        "env_assumption_gap",
        "config_or_param_mismatch",
        "protocol_or_spec_conflict",
        "failure_reachability",
        "top_structural_defect",
        "integration_only",
    ]
    target_side: Literal["peer_a", "peer_b"]
    hypothesis: Text
    objective: Text
    stimulus_plan: Text
    expected_oracle: Text
    cited_requirements: list[Short] = Field(default_factory=list, max_length=16)
    link_citations: list[LinkCitation] = Field(default_factory=list, max_length=32)
    source_citations: list[SourceCitation] = Field(min_length=1, max_length=32)
    waveform_citations: list[WaveformCitation] = Field(default_factory=list, max_length=16)
    recommended_action: Literal[
        "dispatch_incremental_ut",
        "static_config_exclude",
        "dispatch_single_formal",
        "defer_to_it",
        "clarify_spec",
    ]
    static_tie_port: Short | None = Field(
        default=None,
        description="Required when recommended_action='static_config_exclude': target port proven tied constant in topology.",
    )
    integration_item: IntegrationChecklistItem | None = Field(
        default=None,
        description="Required when recommended_action='defer_to_it' or category in ('integration_only', 'top_structural_defect').",
    )

    @model_validator(mode="after")
    def check_action_rules(self):
        if self.category in ("integration_only", "top_structural_defect") and self.recommended_action != "defer_to_it":
            raise ValueError(f"category={self.category!r} must use recommended_action='defer_to_it'")
        if self.category == "top_structural_defect":
            has_top_cite = any(c.side == "top" for c in self.source_citations)
            if not has_top_cite and not self.link_citations:
                raise ValueError(
                    "category='top_structural_defect' must anchor to at least one side='top' source_citation or verified link_citation"
                )
        if self.recommended_action == "static_config_exclude" and not self.static_tie_port:
            raise ValueError("static_config_exclude requires static_tie_port")
        if self.recommended_action == "defer_to_it" and self.integration_item is None:
            raise ValueError("defer_to_it requires an integration_item checklist entry")
        return self


class CrossAuditReview(Contract):
    """Agent-authored cross-module audit review for one connected instance pair."""

    pair_id: Short
    summary: Text
    findings: list[ProposedFinding] = Field(default_factory=list, max_length=MAX_FINDINGS)

    @model_validator(mode="after")
    def unique_titles(self):
        titles = [item.title for item in self.findings]
        if len(set(titles)) != len(titles):
            raise ValueError("Combine duplicate finding titles")
        return self


def fingerprint(value) -> str:
    """Deterministic SHA-256 over canonical JSON."""
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False, ensure_ascii=False).encode("utf-8")).hexdigest()


def resolve_topology(
    workspace: Path,
    top: str,
    *,
    filelist: str | None = None,
    include_dirs: list[str] | None = None,
    defines: list[str] | None = None,
    param_overrides: dict[str, str] | None = None,
) -> tuple[Topology, str, Literal["external_input", "pyslang_fallback"]]:
    """Use optional upstream inputs/topology.json (verified against RTL) or fall back to internal pyslang elaboration."""
    workspace = Path(workspace).resolve()
    ext_path = workspace / "inputs/topology.json"
    if ext_path.exists():
        raw_topo = direct_path(workspace, "inputs/topology.json").read_bytes()
        topology = Topology.model_validate_json(raw_topo)
        fresh = decompose(
            workspace,
            top,
            filelist=filelist,
            include_dirs=include_dirs or [],
            defines=defines if defines is not None else topology.defines,
            param_overrides=param_overrides if param_overrides is not None else topology.param_overrides,
        )
        if topology != fresh:
            raise ValueError("inputs/topology.json differs from current RTL elaboration; refresh upstream decomposition")
        return topology, sha256(raw_topo).hexdigest(), "external_input"

    fresh = decompose(
        workspace,
        top,
        filelist=filelist,
        include_dirs=include_dirs or [],
        defines=defines or [],
        param_overrides=param_overrides or {},
    )
    return fresh, fingerprint(fresh.model_dump()), "pyslang_fallback"


def load_peer_summary(workspace: Path, side: str) -> tuple[dict[str, Any], str]:
    """Load peer UT metadata from docs/cross-evidence.json or fall back to standard accepted ToffeeUT artifacts."""
    bundle_root = direct_path(workspace, f"inputs/{side}")
    ev_path = bundle_root / "docs/cross-evidence.json"
    if ev_path.is_file():
        load_plugin("toffee-ut", check_dependencies=False)
        from toffee_ut.cross.contracts import CrossEvidence

        raw = direct_path(bundle_root, "docs/cross-evidence.json").read_bytes()
        ev = CrossEvidence.model_validate_json(raw)
        summary = {
            "source": "cross_evidence",
            "dut": ev.dut,
            "run": ev.run,
            "seed": ev.seed,
            "rtl_files": dict(ev.rtl_files),
            "cases": {
                nodeid: {
                    "status": c.status,
                    "waveforms": dict(c.waveforms),
                }
                for nodeid, c in ev.cases.items()
            },
        }
        return summary, sha256(raw).hexdigest()

    # Fallback: read standard accepted ToffeeUT archive without requiring export_cross_evidence=true!
    dut = None
    run_rel = None
    seed = 1
    delivery_path = bundle_root / "docs/delivery-summary.json"
    if delivery_path.is_file():
        ds = json.loads(direct_path(bundle_root, "docs/delivery-summary.json").read_bytes())
        if isinstance(ds, dict):
            run_rel = ds.get("run")
            if isinstance(ds.get("requested_seed"), int):
                seed = ds["requested_seed"]
    ws_path = bundle_root / "workspace.json"
    if ws_path.is_file():
        ws_meta = json.loads(direct_path(bundle_root, "workspace.json").read_bytes())
        duts_map = ws_meta.get("duts") if isinstance(ws_meta, dict) else None
        if isinstance(duts_map, dict) and len(duts_map) == 1:
            dut = next(iter(duts_map))
    snap_path = bundle_root / "results/input_snapshot/snapshot-manifest.json"
    rtl_files: dict[str, str] = {}
    if snap_path.is_file():
        snap = json.loads(direct_path(bundle_root, "results/input_snapshot/snapshot-manifest.json").read_bytes())
        if isinstance(snap, dict):
            dut = dut or snap.get("dut")
            if isinstance(snap.get("rtl"), dict):
                rtl_files = {str(k): str(v) for k, v in snap["rtl"].items()}
    if not run_rel and dut:
        runs_idx = bundle_root / f"results/{dut}-runs.json"
        if runs_idx.is_file():
            rstate = json.loads(direct_path(bundle_root, f"results/{dut}-runs.json").read_bytes())
            full = (rstate.get("full") or rstate.get("latest") or {}) if isinstance(rstate, dict) else {}
            run_rel = full.get("run")
            if isinstance(full.get("seed"), int):
                seed = full["seed"]
    if not run_rel:
        for cand in sorted((bundle_root / "results").glob("*-runs.json")) if (bundle_root / "results").is_dir() else ():
            rstate = json.loads(cand.read_bytes())
            full = (rstate.get("full") or rstate.get("latest") or {}) if isinstance(rstate, dict) else {}
            if full.get("run"):
                run_rel = full["run"]
                dut = dut or cand.name.removesuffix("-runs.json")
                if isinstance(full.get("seed"), int):
                    seed = full["seed"]
                break

    if not dut or not run_rel:
        raise ValueError(
            f"inputs/{side}: missing docs/cross-evidence.json and could not infer DUT/run from standard ToffeeUT archive"
        )

    cases: dict[str, dict[str, Any]] = {}
    cases_path = bundle_root / f"{run_rel}/cases.json"
    if cases_path.is_file():
        raw_cases = json.loads(direct_path(bundle_root, f"{run_rel}/cases.json").read_bytes())
        for nodeid, row in sorted((raw_cases.get("cases") or {}).items()):
            if not isinstance(row, dict):
                continue
            waves: dict[str, str] = {}
            for wf in row.get("waveforms") or ():
                rel = wf.get("path") if isinstance(wf, dict) else None
                if isinstance(rel, str):
                    wf_file = bundle_root / rel
                    if wf_file.is_file() and not wf_file.is_symlink():
                        waves[rel] = sha256(wf_file.read_bytes()).hexdigest()
            cases[str(nodeid)] = {"status": str(row.get("status", "UNKNOWN")), "waveforms": waves}

    summary = {
        "source": "standard_ut_archive",
        "dut": str(dut),
        "run": str(run_rel),
        "seed": int(seed),
        "rtl_files": rtl_files,
        "cases": cases,
    }
    return summary, fingerprint(summary)


def resolve_pair_and_peers(
    workspace: Path,
    topology: Topology,
    pair_id: str | None,
) -> tuple[InstancePair, dict[str, dict[str, Any]]]:
    """Resolve the connected pair and map peer_a/peer_b to instances regardless of mount order."""
    if not topology.instance_pairs:
        raise ValueError(f"Top {topology.top} has no inter-instance links to audit")

    sum_a, sha_a = load_peer_summary(workspace, "peer_a")
    sum_b, sha_b = load_peer_summary(workspace, "peer_b")
    dut_a, dut_b = sum_a["dut"], sum_b["dut"]

    def _orientation(p: InstancePair) -> tuple[tuple[str, str], tuple[str, str]] | None:
        if dut_a == p.module_a and dut_b == p.module_b:
            return (p.instance_a, p.module_a), (p.instance_b, p.module_b)
        if dut_a == p.module_b and dut_b == p.module_a:
            return (p.instance_b, p.module_b), (p.instance_a, p.module_a)
        return None

    if pair_id is not None:
        matches = [p for p in topology.instance_pairs if p.pair_id == pair_id]
        if len(matches) != 1:
            available = [p.pair_id for p in topology.instance_pairs]
            raise ValueError(f"Unknown pair_id {pair_id!r}; available pairs: {available}")
        pair = matches[0]
        orient = _orientation(pair)
        if orient is None:
            raise ValueError(
                f"Mounted peer DUTs (peer_a={dut_a!r}, peer_b={dut_b!r}) do not match "
                f"pair {pair.pair_id!r} modules ({pair.module_a!r}, {pair.module_b!r})"
            )
    else:
        candidates = [(p, _orientation(p)) for p in topology.instance_pairs]
        matched = [(p, o) for p, o in candidates if o is not None]
        if len(matched) == 1:
            pair, orient = matched[0]
        elif not matched:
            available = [(p.pair_id, p.module_a, p.module_b) for p in topology.instance_pairs]
            raise ValueError(
                f"Mounted peer DUTs (peer_a={dut_a!r}, peer_b={dut_b!r}) match no pair in topology: {available}"
            )
        else:
            available = [p.pair_id for p, _ in matched]
            raise ValueError(f"Multiple instance pairs match mounted peers; specify pair_id from {available}")

    (inst_a, mod_a), (inst_b, mod_b) = orient
    align_a = audit_peer_baseline_alignment(workspace, "peer_a", topology, sum_a)
    align_b = audit_peer_baseline_alignment(workspace, "peer_b", topology, sum_b)
    peers = {
        "peer_a": {"instance": inst_a, "module": mod_a, "summary": sum_a, "sha256": sha_a, "alignment": align_a},
        "peer_b": {"instance": inst_b, "module": mod_b, "summary": sum_b, "sha256": sha_b, "alignment": align_b},
    }
    return pair, peers


def audit_peer_baseline_alignment(workspace: Path, side: str, topology: Topology, peer_summary=None) -> dict[str, Any]:
    """Compare a peer UT's frozen input_snapshot (or peer summary) RTL digests against current top RTL files."""
    bundle_root = direct_path(workspace, f"inputs/{side}")
    snap_manifest = bundle_root / "results/input_snapshot/snapshot-manifest.json"
    source_kind = "cross_evidence"
    peer_rtl: dict[str, str] = {}

    if snap_manifest.is_file():
        raw = json.loads(direct_path(bundle_root, "results/input_snapshot/snapshot-manifest.json").read_bytes())
        if isinstance(raw, dict) and isinstance(raw.get("rtl"), dict):
            peer_rtl = {str(k): str(v) for k, v in raw["rtl"].items()}
            source_kind = "input_snapshot"
    elif isinstance(peer_summary, dict) and peer_summary.get("rtl_files"):
        peer_rtl = dict(peer_summary["rtl_files"])
        source_kind = str(peer_summary.get("source") or "cross_evidence")
    elif peer_summary is not None and getattr(peer_summary, "rtl_files", None):
        peer_rtl = dict(peer_summary.rtl_files)

    if not peer_rtl:
        return {
            "source": "absent",
            "status": "snapshot_absent",
            "aligned_files": [],
            "drifted_files": [],
            "unmatched_files": [],
        }

    top_by_name: dict[str, list[str]] = {}
    for top_rel in topology.rtl_files:
        top_by_name.setdefault(Path(top_rel).name, []).append(top_rel)

    aligned: list[dict[str, str]] = []
    drifted: list[dict[str, str]] = []
    unmatched: list[str] = []

    for peer_rel, peer_sha in sorted(peer_rtl.items()):
        top_rel = peer_rel if peer_rel in topology.rtl_files else None
        if top_rel is None:
            by_name = top_by_name.get(Path(peer_rel).name, [])
            if len(by_name) == 1:
                top_rel = by_name[0]
        if top_rel is None:
            unmatched.append(peer_rel)
            continue
        top_sha = topology.rtl_files[top_rel]
        row = {
            "peer_path": peer_rel,
            "top_path": top_rel,
            "peer_sha256": peer_sha,
            "top_sha256": top_sha,
        }
        if peer_sha == top_sha:
            aligned.append(row)
        else:
            drifted.append(row)

    status = "rtl_drift_detected" if drifted else ("aligned" if aligned else "unmatched")
    return {
        "source": source_kind,
        "status": status,
        "aligned_files": aligned,
        "drifted_files": drifted,
        "unmatched_files": unmatched,
    }


def _verify_source_citation(workspace: Path, citation: SourceCitation) -> dict[str, Any]:
    if citation.side == "top":
        path = direct_path(workspace, citation.path)
    else:
        bundle_root = direct_path(workspace, f"inputs/{citation.side}")
        path = direct_path(bundle_root, citation.path)
    if not path.is_file():
        raise ValueError(f"Cited source does not exist: {citation.side}:{citation.path}")
    raw = path.read_bytes()
    lines = raw.decode("utf-8").splitlines()
    if citation.line > len(lines):
        raise ValueError(f"{citation.side}:{citation.path}:{citation.line} exceeds file length ({len(lines)})")
    actual_line = lines[citation.line - 1].strip()
    if actual_line != citation.excerpt.strip():
        raise ValueError(
            f"{citation.side}:{citation.path}:{citation.line} excerpt mismatch: "
            f"cited {citation.excerpt.strip()!r}, actual {actual_line!r}"
        )
    return {
        "side": citation.side,
        "path": citation.path,
        "line": citation.line,
        "excerpt": actual_line,
        "file_sha256": sha256(raw).hexdigest(),
    }


def _verify_waveform_citation(workspace: Path, citation: WaveformCitation) -> dict[str, Any]:
    measured = evaluate_waveform_query(workspace, citation.query)
    for key, expected in citation.expected_metrics.items():
        if key not in measured:
            raise ValueError(f"Waveform citation expected_metrics key {key!r} not returned by action={citation.query.action}")
        if measured[key] != expected:
            raise ValueError(
                f"Waveform citation replay mismatch on {key}: claimed {expected!r}, measured {measured[key]!r}"
            )
    return {"query": citation.query.model_dump(), "measured": measured}


def _verify_links(pair: InstancePair, link_citations: list[LinkCitation]) -> list[dict[str, Any]]:
    valid = {
        (e.source_instance, e.source_port, e.target_instance, e.target_port): e
        for e in pair.links
    }
    verified = []
    for cite in link_citations:
        key = (cite.source_instance, cite.source_port, cite.target_instance, cite.target_port)
        edge = valid.get(key)
        if edge is None:
            raise ValueError(f"Cited link {key} does not exist in topology pair {pair.pair_id}")
        verified.append(edge.model_dump())
    return verified


def render_target_supplement_markdown(audit_doc: dict[str, Any], side: Literal["peer_a", "peer_b"]) -> str:
    """Render per-target verification_supplement Markdown containing ONLY dispatchable findings for `side`."""
    peer_info = audit_doc["peers"][side]
    dispatchable = [
        item for item in audit_doc.get("findings", [])
        if item.get("target_side") == side and item.get("verification_request")
    ]
    lines = [
        "---",
        "doc_role: verification_supplement",
        f"top: {audit_doc['top']}",
        f"pair_id: {audit_doc['pair']['pair_id']}",
        f"target_side: {side}",
        f"target_instance: {peer_info['instance']}",
        f"target_dut: {peer_info['dut']}",
        f"dispatchable_count: {len(dispatchable)}",
        "---",
        "",
        f"# Cross-Module Audit Supplement for `{peer_info['dut']}` ({peer_info['instance']})",
        "",
        f"Source pair: `{audit_doc['pair']['pair_id']}` in top `{audit_doc['top']}`.",
        "This document is a `verification_supplement` derived from cross-module audit of adjacent UT baselines.",
        "Use it to add incremental scenarios, hazards, and targeted tests in `toffee-ut:incremental`.",
        "It does **not** override the DUT's authoritative specification: cite a confirmed authoritative requirement",
        "when reporting `confirmed_rtl_defect`, or report `spec_ambiguity` with exact FST evidence when behavior is underspecified.",
        "",
    ]
    if not dispatchable:
        lines.append(f"No dispatchable incremental UT findings target `{peer_info['dut']}` (`{side}`) for this pair.")
        lines.append("")
        return "\n".join(lines)

    for item in dispatchable:
        req = item["verification_request"]
        lines.extend([
            f"## {item['finding_id']}: {item['title']}",
            "",
            f"- **Finding ID**: `{item['finding_id']}`",
            f"- **Category**: `{item['category']}`",
            f"- **Target**: `{req['target_instance']}` (`{req['target_dut']}`)",
            f"- **Peer**: `{req['peer_instance']}` (`{req['peer_dut']}`)",
            f"- **Hypothesis**: {item['hypothesis']}",
            f"- **Objective**: {item['objective']}",
            f"- **Stimulus Plan**: {item['stimulus_plan']}",
            f"- **Expected Oracle**: {item['expected_oracle']}",
        ])
        if item.get("cited_requirements"):
            lines.append(f"- **Cited Authoritative Requirements**: {', '.join(item['cited_requirements'])}")
        if req.get("parameter_overrides"):
            lines.append(f"- **Top Parameter Overrides**: `{json.dumps(req['parameter_overrides'], sort_keys=True)}`")
        if item.get("verified_links"):
            link_strs = [
                f"`{e['source_instance']}.{e['source_port']} -> {e['target_instance']}.{e['target_port']}` ({e['path_kind']})"
                for e in item["verified_links"]
            ]
            lines.append(f"- **Verified Topology Links**: {'; '.join(link_strs)}")
        if item.get("verified_waveforms"):
            lines.append("- **Replayed Peer Waveform Evidence**:")
            for wf in item["verified_waveforms"]:
                q = wf["query"]
                m = wf["measured"]
                summary = {k: m[k] for k in ("total_edges", "matched_edges", "max_consecutive_edges") if k in m}
                lines.append(f"  - `{q['side']}` `{q['nodeid']}` action=`{q['action']}` summary=`{json.dumps(summary, sort_keys=True)}`")
        lines.append("")
    return "\n".join(lines)


def merge_supplements(target_dut: str, supplement_texts: list[str]) -> str:
    """Combine multiple per-pair verification_supplement documents for the same target DUT into one Markdown file."""
    bodies: list[str] = []
    source_hashes: list[str] = []
    for raw in supplement_texts:
        text = raw.strip()
        if not text:
            continue
        source_hashes.append(sha256(raw.encode("utf-8")).hexdigest()[:16])
        if text.startswith("---"):
            parts = text.split("---", 2)
            if len(parts) == 3:
                text = parts[2].strip()
        bodies.append(text)

    header = [
        "---",
        "doc_role: verification_supplement",
        f"target_dut: {target_dut}",
        f"merged_sources: {len(bodies)}",
        f"source_digests: {json.dumps(source_hashes)}",
        "---",
        "",
        f"# Merged Cross-Module Audit Supplement for `{target_dut}`",
        "",
        "Aggregated `verification_supplement` across multiple adjacent cross-module pairs.",
        "Authoritative specification precedence still applies.",
        "",
    ]
    return "\n".join(header) + "\n\n---\n\n".join(bodies) + "\n"


def evaluate_audit(
    workspace: Path,
    top: str,
    review: CrossAuditReview,
    *,
    filelist: str | None = None,
    include_dirs: list[str] | None = None,
    defines: list[str] | None = None,
    param_overrides: dict[str, str] | None = None,
) -> tuple[dict[str, Any], dict[Literal["peer_a", "peer_b"], str]]:
    """Verify topology (external or pyslang fallback), audit citations & waveforms, and build per-target supplements."""
    workspace = Path(workspace).resolve()
    topology, topo_sha, topo_source = resolve_topology(
        workspace,
        top,
        filelist=filelist,
        include_dirs=include_dirs,
        defines=defines,
        param_overrides=param_overrides,
    )

    pair, peers = resolve_pair_and_peers(workspace, topology, review.pair_id)
    inst_by_path = {inst.instance_path: inst for inst in topology.instances}

    verified_findings = []
    requests_by_id: dict[str, dict[str, Any]] = {}
    initial_checklist: list[dict[str, Any]] = []
    top_structural_defects: list[dict[str, Any]] = []
    pillar_summary: dict[str, list[str]] = {
        "missed_blind_spots": [],
        "failure_triage": [],
        "top_structural_defects": [],
        "deferred_it": [],
    }

    for item in review.findings:
        verified_links = _verify_links(pair, item.link_citations)
        verified_sources = [_verify_source_citation(workspace, cite) for cite in item.source_citations]
        verified_waves = [_verify_waveform_citation(workspace, cite) for cite in item.waveform_citations]

        target_info = peers[item.target_side]
        peer_side = "peer_b" if item.target_side == "peer_a" else "peer_a"
        peer_info = peers[peer_side]

        static_tie_proof = None
        if item.recommended_action == "static_config_exclude":
            ties = [
                t for t in topology.constant_ties
                if t.instance_path == target_info["instance"] and t.port == item.static_tie_port
            ]
            if not ties:
                raise ValueError(
                    f"Finding {item.title!r}: port {target_info['instance']}.{item.static_tie_port} "
                    f"is not proven constant-tied in topology.json"
                )
            static_tie_proof = ties[0].model_dump()

        body = {
            "pair_id": pair.pair_id,
            "title": item.title,
            "category": item.category,
            "target_side": item.target_side,
            "target_instance": target_info["instance"],
            "target_dut": target_info["module"],
            "peer_instance": peer_info["instance"],
            "peer_dut": peer_info["module"],
            "hypothesis": item.hypothesis,
            "objective": item.objective,
            "stimulus_plan": item.stimulus_plan,
            "expected_oracle": item.expected_oracle,
            "cited_requirements": item.cited_requirements,
            "recommended_action": item.recommended_action,
            "verified_links": verified_links,
            "verified_sources": verified_sources,
            "verified_waveforms": verified_waves,
            "static_tie_proof": static_tie_proof,
            "integration_item": item.integration_item.model_dump() if item.integration_item else None,
        }
        finding_id = "XF-" + fingerprint(body)[:32]

        request_payload = None
        if item.recommended_action == "dispatch_incremental_ut":
            target_inst = inst_by_path[target_info["instance"]]
            overrides = {
                name: pinfo.value
                for name, pinfo in target_inst.parameters.items()
                if pinfo.is_overridden
            }
            request_payload = {
                "finding_id": finding_id,
                "category": item.category,
                "top": top,
                "topology_sha256": topo_sha,
                "target_side": item.target_side,
                "target_instance": target_info["instance"],
                "target_dut": target_info["module"],
                "target_evidence_sha256": target_info["sha256"],
                "target_run": target_info["summary"]["run"],
                "peer_instance": peer_info["instance"],
                "peer_dut": peer_info["module"],
                "peer_evidence_sha256": peer_info["sha256"],
                "hypothesis": item.hypothesis,
                "objective": item.objective,
                "stimulus_plan": item.stimulus_plan,
                "expected_oracle": item.expected_oracle,
                "cited_requirements": item.cited_requirements,
                "parameter_overrides": overrides,
                "configuration_reachability": "unresolved",
            }
            requests_by_id[finding_id] = request_payload

        if item.category == "top_structural_defect":
            pillar_summary["top_structural_defects"].append(finding_id)
        elif item.category == "failure_reachability":
            pillar_summary["failure_triage"].append(finding_id)
        elif item.category == "integration_only":
            pillar_summary["deferred_it"].append(finding_id)
        else:
            pillar_summary["missed_blind_spots"].append(finding_id)

        if item.integration_item is not None:
            priority = "high_structural_defect" if item.category == "top_structural_defect" else "standard_it"
            entry = {
                "finding_id": finding_id,
                "category": item.category,
                "priority": priority,
                "title": item.title,
                **item.integration_item.model_dump(),
            }
            initial_checklist.append(entry)
            if item.category == "top_structural_defect":
                top_structural_defects.append({
                    "finding_id": finding_id,
                    "title": item.title,
                    "hypothesis": item.hypothesis,
                    "top_sources": [s for s in verified_sources if s["side"] == "top"],
                    "verified_links": verified_links,
                    "integration_item": item.integration_item.model_dump(),
                })

        verified_findings.append({
            "finding_id": finding_id,
            **body,
            "verification_request": request_payload,
            "configuration_reachability": (
                "excluded_in_target_config" if static_tie_proof is not None else "unresolved"
            ),
        })

    initial_checklist.sort(key=lambda row: 0 if row.get("priority") == "high_structural_defect" else 1)

    audit_doc: dict[str, Any] = {
        "schema_version": 3,
        "top": top,
        "topology_source": topo_source,
        "topology_sha256": topo_sha,
        "pair": pair.model_dump(),
        "peers": {
            "peer_a": {
                "instance": peers["peer_a"]["instance"],
                "dut": peers["peer_a"]["module"],
                "run": peers["peer_a"]["summary"]["run"],
                "evidence_source": peers["peer_a"]["summary"]["source"],
                "evidence_sha256": peers["peer_a"]["sha256"],
                "baseline_alignment": peers["peer_a"]["alignment"],
            },
            "peer_b": {
                "instance": peers["peer_b"]["instance"],
                "dut": peers["peer_b"]["module"],
                "run": peers["peer_b"]["summary"]["run"],
                "evidence_source": peers["peer_b"]["summary"]["source"],
                "evidence_sha256": peers["peer_b"]["sha256"],
                "baseline_alignment": peers["peer_b"]["alignment"],
            },
        },
        "review": review.model_dump(),
        "findings": verified_findings,
        "pillar_summary": pillar_summary,
        "top_structural_defects": top_structural_defects,
        "dispatchable_finding_ids": sorted(requests_by_id),
        "decision": "dispatch" if requests_by_id else "no_dispatch",
        "minimal_it_checklist": initial_checklist,
    }

    supplements_text: dict[Literal["peer_a", "peer_b"], str] = {
        "peer_a": render_target_supplement_markdown(audit_doc, "peer_a"),
        "peer_b": render_target_supplement_markdown(audit_doc, "peer_b"),
    }
    audit_doc["supplements"] = {
        side: {
            "path": SUPPLEMENT_PATHS[side],
            "target_instance": audit_doc["peers"][side]["instance"],
            "target_dut": audit_doc["peers"][side]["dut"],
            "finding_ids": [
                item["finding_id"]
                for item in verified_findings
                if item["target_side"] == side and item.get("verification_request")
            ],
            "sha256": sha256(supplements_text[side].encode("utf-8")).hexdigest(),
        }
        for side in ("peer_a", "peer_b")
    }
    return audit_doc, supplements_text
