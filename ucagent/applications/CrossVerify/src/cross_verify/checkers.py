"""Deterministic CrossVerify checkers for the two-stage cross-verify:audit workflow."""

from __future__ import annotations

import json
from pathlib import Path

from ucagent import Checker
from ucagent.util.persistence import atomic_json

from .audit import (
    SUPPLEMENT_PATHS,
    AuditPreparation,
    CrossAuditReview,
    evaluate_audit,
    resolve_pair_and_peers,
    resolve_topology,
)
from .paths import direct_path, writable_path


def _load_prep_options(workspace: Path) -> AuditPreparation:
    path = workspace / ".ucagent/cross-verify-prep.json"
    if path.is_file():
        return AuditPreparation.model_validate_json(path.read_bytes())
    return AuditPreparation()


class CrossVerifyChecker(Checker):
    """Run deterministic topology verification/fallback and cross-module audit citation/waveform checks."""

    def __init__(self, phase, dut, cfg):
        super().__init__()
        if phase not in ("topology", "audit"):
            raise ValueError(f"Unknown CrossVerify phase: {phase}")
        self.phase, self.dut, self.cfg = phase, dut, cfg

    def do_check(self, is_complete=False, **kwargs):
        """Validate/elaborate topology, check baseline alignment, audit citations/waveforms, and publish supplements."""
        workspace = Path(self.workspace).resolve()
        try:
            prep = _load_prep_options(workspace)
            if self.phase == "topology":
                target = "output/topology.json"
                path = writable_path(workspace, target, self.cfg)
                topology, topo_sha, topo_source = resolve_topology(
                    workspace,
                    self.dut,
                    filelist=prep.filelist,
                    include_dirs=prep.include_dirs,
                    defines=prep.defines or None,
                    param_overrides=prep.param_overrides or None,
                )
                result = topology.model_dump()
                atomic_json(path, result)

                pair, peers = resolve_pair_and_peers(workspace, topology, prep.pair_id)

                return True, {
                    "artifact": target,
                    "topology_source": topo_source,
                    "topology_sha256": topo_sha,
                    "top": result["top"],
                    "selected_pair_id": pair.pair_id,
                    "peer_a": {
                        "instance": peers["peer_a"]["instance"],
                        "dut": peers["peer_a"]["module"],
                        "evidence_source": peers["peer_a"]["summary"]["source"],
                        "baseline_alignment": peers["peer_a"]["alignment"]["status"],
                    },
                    "peer_b": {
                        "instance": peers["peer_b"]["instance"],
                        "dut": peers["peer_b"]["module"],
                        "evidence_source": peers["peer_b"]["summary"]["source"],
                        "baseline_alignment": peers["peer_b"]["alignment"]["status"],
                    },
                    "instance_count": len(result["instances"]),
                    "constant_tie_count": len(result["constant_ties"]),
                    "glue_logic_count": len(result["glue_logic"]),
                }

            # phase == "audit"
            target = "output/audit.json"
            path = writable_path(workspace, target, self.cfg)
            review = CrossAuditReview.model_validate_json(direct_path(workspace, "output/review.json").read_bytes())
            if prep.pair_id and review.pair_id != prep.pair_id:
                raise ValueError(f"output/review.json pair_id {review.pair_id!r} differs from selected {prep.pair_id!r}")

            audit_doc, supplements_text = evaluate_audit(
                workspace,
                self.dut,
                review,
                filelist=prep.filelist,
                include_dirs=prep.include_dirs,
                defines=prep.defines or None,
                param_overrides=prep.param_overrides or None,
            )
            atomic_json(path, audit_doc)
            for side, rel in SUPPLEMENT_PATHS.items():
                sp = writable_path(workspace, rel, self.cfg)
                sp.parent.mkdir(parents=True, exist_ok=True)
                sp.write_text(supplements_text[side], encoding="utf-8")

            return True, {
                "artifact": target,
                "supplements": {
                    side: {
                        "path": meta["path"],
                        "target_dut": meta["target_dut"],
                        "finding_count": len(meta["finding_ids"]),
                    }
                    for side, meta in audit_doc["supplements"].items()
                },
                "pair_id": review.pair_id,
                "decision": audit_doc["decision"],
                "finding_count": len(audit_doc["findings"]),
                "pillar_counts": {k: len(v) for k, v in audit_doc["pillar_summary"].items()},
                "top_structural_defect_count": len(audit_doc["top_structural_defects"]),
                "dispatchable_finding_ids": audit_doc["dispatchable_finding_ids"],
                "it_checklist_count": len(audit_doc["minimal_it_checklist"]),
            }
        except (OSError, ValueError, ImportError, KeyError, TypeError, json.JSONDecodeError) as error:
            actions = {
                "topology": "Check top module name, optional inputs/topology.json, RTL filelist/includes, and mounted peer_a/peer_b bundles.",
                "audit": "Check output/review.json citations, InspectCrossWaveform metrics, and guide_doc/audit.md.",
            }
            return False, {
                "error_code": "CROSS_VERIFY_" + self.phase.upper(),
                "error": str(error)[:1200],
                "next_action": actions[self.phase],
            }
