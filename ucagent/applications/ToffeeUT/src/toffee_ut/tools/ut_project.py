"""The UTProject tool and its project-operation arguments."""
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr
import yaml

from ucagent import UCTool

from ..verification_report.summary import summarize
from ..failure_review.report_documents import export_case
from ..simulation.native_coverage import configured_thresholds
from ..workspace.layout import project_layout
from ..workspace.paths import local_path, write_json
from ..workspace.project_setup import check_layout, has_layout, inspect_inputs, scaffold
from ..verification_report.rendering import SUMMARY_JSON
from ..simulation.run_state import read_run_state
from ..simulation.pytest_runner import configured_seed
from ..workspace.spec_sources import capture_source_documents, record_source_documents
from ..checkers.rules import PHASE_MODULE
from ..checkers.project_audit import StageCheckContext
from ..workspace.write_permissions import require_writable


class ProjectArgs(BaseModel):
    """Select a deterministic operation on the active UT project."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["inspect", "scaffold", "audit", "summary", "runs", "export_case"] = Field(description="Inspect inputs, initialize a project, audit a phase, derive the summary, view full/delta runs, or publish one CASE.")
    report: str | None = Field(default=None, description="For export_case: project-relative docs/bugs/open/BUG-…-CASE-…-description/report.md. For read-only rechecks, closed is also allowed; omit markdown.")
    markdown: str | None = Field(default=None, min_length=1, max_length=80000,
                                 description="For a new export_case: complete KMH report with its kind: issue block. Omit to recheck an already published CASE in place.")
    phase: Literal[*PHASE_MODULE] = Field(default="tests", description="The project or stage evidence to validate.")


class UTProject(UCTool):
    """Create and inspect project artifacts without requiring a generation Skill."""

    name: str = "UTProject"
    description: str = "Inspect inputs, initialize a Toffee project, audit and summarize full evidence, view pending delta results, or publish one self-contained CASE."
    args_schema: type[BaseModel] = ProjectArgs
    workspace: str
    project: str
    dut: str
    cfg: Any
    _source_documents: dict = PrivateAttr(default_factory=dict)

    def __init__(self, **data):
        """Capture configured sources before the model can write task artifacts."""
        super().__init__(**data)
        action = ("Publish CASE originals with UTProject(action='export_case', report=..., markdown=...). "
                  "Use ReviewUTCase for review and follow-up changes; preserve accepted originals.")
        self.managed_artifacts = {(Path(self.project) / "docs/bugs" / state).as_posix(): action for state in ("open", "closed")}
        self.managed_artifacts[(Path(self.project) / "results").as_posix()] = (
            "Use RunToffee for test results, UTProject for project records and ReviewUTCase for CASE reviews.")
        self._source_documents = capture_source_documents(
            self.workspace, self.dut, self.project, self.cfg.get_value("runtime_options.ut_documents", None))

    def _run(self, action, phase="tests", run_manager=None, report=None, markdown=None):
        """Dispatch a fixed operation under the configured workspace write policy."""
        try:
            args = ProjectArgs(action=action, phase=phase, report=report, markdown=markdown)
            if (args.report is not None) != (action == "export_case") or (args.markdown is not None and action != "export_case"):
                raise ValueError("Provide report and optional markdown only for action=export_case")
            if args.action == "audit":
                return StageCheckContext.from_config(self.workspace, self.project, self.dut, args.phase, self.cfg).check()
            if args.action == "runs":
                state = read_run_state(self.workspace, self.project, self.dut)
                rows = sorted(state['delta'].values(), key=lambda row: (-row['order'], row['nodeid']))
                attempts = sorted(state['case_attempts'].values(), key=lambda row: (-row['order'], row['nodeid']))
                return {"ok": True, "full_run": state["full"]["run"] if state["full"] else None,
                         "comparison_run": state["previous_full"]["run"] if state.get("previous_full") else None,
                         "latest_attempt": state["latest"], "delta_count": len(rows),
                         "delta": [{key: row[key] for key in ("nodeid", "run", "status", "result", "seed")}
                                   for row in rows[:30]],
                         "case_attempts": [{key: row[key] for key in ("nodeid", "run", "status", "seed")}
                                           for row in attempts[:30]]}
            if action == "export_case":
                return export_case(self.workspace, self.project, self.dut, args.report, args.markdown,
                                   authorize=lambda paths, **flags: require_writable(self.workspace, self.cfg, paths, **flags))
            if action == "scaffold":
                return {"ok": True, **scaffold(self.workspace, self.dut, self.project,
                                               self.cfg.get_value("runtime_options.ut_dut_package", None),
                                               authorize=lambda paths: require_writable(self.workspace, self.cfg, paths))}
            root = local_path(self.workspace, self.project, allow_root=True)
            candidates = ([root / "results/input_inventory.json"] if action == "inspect"
                          else [root / "docs/README.md", root / SUMMARY_JSON])
            require_writable(self.workspace, self.cfg, candidates)
            if action == "inspect":
                if has_layout(root):
                    check_layout(root)
                data = inspect_inputs(self.workspace, self.dut, self.project,
                                      self.cfg.get_value("runtime_options.ut_documents", None),
                                      self.cfg.get_value("runtime_options.ut_rtl_dirs", None),
                                      self.cfg.get_value("runtime_options.ut_document_mode", "auto"))
                record_source_documents(self.workspace, self.dut, self.project, self._source_documents)
                write_json(root / "results/input_inventory.json", data)
                return {"ok": True, **data}
            data = summarize(self.workspace, self.dut, self.project,
                              line_coverage_required=self.cfg.get_value("runtime_options.ut_line_coverage", None),
                              thresholds=configured_thresholds(self.cfg),
                              seed=configured_seed(self.cfg))
            return {"ok": True, "status": data["status"], "run": data["run"], "tests": data["tests"],
                    "report": f"{self.project}/docs/README.md", "machine_report": f"{self.project}/{SUMMARY_JSON}",
                    "problems": data["problems"],
                    "issue_problems": data["issue_problems"][:12],
                    "unclassified_failures": data["unclassified_failures"][:12],
                    "missing_scenarios": data["missing_scenarios"][:12],
                    "matrix_gaps": data["matrix_gaps"][:12], "targeted_conflicts": data["targeted_conflicts"][:12],
                    "unconfirmed_requirements": data["unconfirmed_requirements"][:12],
                    "scope_exclusions": data["scope_exclusions"][:12], "issues_total": len(data["issues"])}
        except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as error:
            return {"ok": False, "error_code": "UT_PROJECT_ERROR", "error": str(error)[:2000],
                    "next_action": "Check the named path or project setting, then retry this operation."}
