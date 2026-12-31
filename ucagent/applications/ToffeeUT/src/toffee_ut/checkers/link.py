"""Deterministic 4-stage gates for generic Diff-Driven incremental UT."""

from pathlib import Path

from ucagent import Checker

from ..incremental.lifecycle import (
    PROJECT,
    run_diff_and_impact,
    run_implement_and_verify,
    run_triage_and_publish,
    run_update_contracts,
)


class ToffeeUTLinkChecker(Checker):
    """Enforce Diff-scoped spec, AST/helper, env, changed-RTL coverage, regression, and FST deviation gates."""

    def __init__(self, phase, dut, cfg=None, project=None):
        super().__init__()
        if phase not in ("diff", "contracts", "verify", "publish"):
            raise ValueError(f"Unknown incremental check phase: {phase}")
        self.phase, self.dut, self.cfg = phase, dut, cfg
        if project:
            self.project = str(project)
        elif cfg is not None and isinstance(cfg.get_value("_temp_cfg", None), dict):
            self.project = str(cfg.get_value("_temp_cfg", {}).get("OUT") or PROJECT)
        else:
            self.project = PROJECT

    def do_check(self, is_complete=False, **kwargs):
        """Audit the current incremental UT stage against the immutable inputs/baseline/ snapshot."""
        try:
            root = Path(self.workspace).resolve()
            if self.phase == "diff":
                return run_diff_and_impact(root, self.dut, project=self.project, is_complete=is_complete)
            if self.phase == "contracts":
                return True, run_update_contracts(root, self.dut, project=self.project)
            if self.phase == "verify":
                return True, run_implement_and_verify(root, self.dut, project=self.project)
            return True, run_triage_and_publish(root, self.dut, project=self.project)
        except (OSError, ValueError, ImportError, KeyError, TypeError) as error:
            return False, {
                "error_code": "UT_INCREMENTAL_" + self.phase.upper(),
                "error": str(error)[:1200],
                "next_action": f"Inspect {self.project}/docs/diff-report.json and guide_doc/ut_cross.md; "
                               "preserve immutable baseline requirements/tests unless backed by real diffs.",
            }
