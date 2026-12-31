"""The UTProject tool and its project-operation arguments."""
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr
import yaml

from ucagent import UCTool

from ..verification_report.summary import summarize
from ..failure_review.report_documents import export_case
from ..simulation.functional_coverage import functional_gaps
from ..simulation.native_coverage import configured_thresholds
from ..simulation.dut_build import BuildInputError, check_build_inventory
from .build_toffee_dut import registered_build_options
from ..simulation.waveform import Observations
from ..waveforms.readers import configured_readers, reader_scope
from ..workspace.layout import project_layout
from ..workspace.pdf_documents import extract_pdfs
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
    action: Literal["inspect", "scaffold", "audit", "summary", "runs", "export_case", "focus_wave", "api", "lemmas"] = Field(description="Inspect inputs, initialize a project, audit a phase, derive the summary, view runs, publish one CASE, focus the viewer, query the installed Toffee API, or inspect constraint lemma cards.")
    lemma_ids: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = Field(
        default=None, min_length=1, max_length=10,
        description='For lemmas only: up to ten lemma IDs (such as ["L-HS-HOLD-01"]) to expand full structured cards. Omit for the loaded index and unloaded pack suggestions.')
    lemma_view: Literal['candidates', 'all'] | None = Field(
        default=None, description='For the lemmas index: candidates screens by RTL and profile; all rechecks every loaded layer, including static. Omit to respect configured layers without screening.')
    skill: str | None = Field(
        default=None, pattern='^[a-z][a-z0-9-]{0,63}$',
        description='For lemmas only: read a bundled SKILL.md exposed by an installed lemma/spec extension package (such as "uca-lemma-soc" or "uca-lemma-riscv-spec").')
    symbols: list[Annotated[str, Field(min_length=1, max_length=80)]] | None = Field(
        default=None, min_length=1, max_length=6,
        description='For api only: up to six public names such as ["Bundle.bind", "Bundle.sample"]. Omit for the topic index.')
    topic: str | None = Field(default=None, pattern='^[a-z][a-z0-9-]{0,47}$',
        description='For api only: select a name from references. Use index for the official Toffee skill and its source map, or ports for the Bundle guide. Omit both topic and symbols to list available references.')
    section: str | None = Field(default=None, min_length=1, max_length=160,
        description='For api with a guide topic, or lemmas with a skill: use a heading or section ID from sections.')
    observation_id: str | None = Field(default=None, description='For focus_wave only: create a viewer link at this WaveInfo observation in the current task.')
    report: str | None = Field(default=None, description="For export_case: project-relative docs/bugs/open/BUG-…-CASE-…-description/report.md. For read-only rechecks, closed is also allowed; omit markdown.")
    markdown: str | None = Field(default=None, min_length=1, max_length=80000,
                                 description="For a new export_case: complete KMH report with its kind: issue block. Omit to recheck an already published CASE in place.")
    phase: Literal[*PHASE_MODULE] = Field(default="tests", description="The project or stage evidence to validate.")


class UTProject(UCTool):
    """Create and inspect project artifacts without requiring a generation Skill."""

    name: str = "UTProject"
    budget_category: str = Field(default="inspect", exclude=True)
    description: str = 'Query installed Toffee signatures, guides and examples (action="api"), inspect constraint lemmas (action="lemmas"), inspect inputs, scaffold, audit, summarize, view runs or publish a CASE.'
    args_schema: type[BaseModel] = ProjectArgs
    workspace: str
    project: str
    dut: str
    cfg: Any
    observations: Observations = Field(default_factory=Observations, exclude=True)
    _source_documents: dict = PrivateAttr(default_factory=dict)

    def __init__(self, **data):
        """Capture configured sources before the model can write task artifacts."""
        super().__init__(**data)
        action = ("Publish CASE originals with UTProject(action='export_case', report=..., markdown=...). "
                  "Use ReviewUTCase for review and follow-up changes; preserve accepted originals.")
        self.managed_artifacts = {(Path(self.project) / "docs/bugs" / state).as_posix(): action for state in ("open", "closed")}
        self.managed_artifacts["README.md"] = (
            "Use UTProject(action='scaffold') to maintain the generated workspace navigation page.")
        self.managed_artifacts[(Path(self.project) / "results").as_posix()] = (
            "Use RunToffee for test results, UTProject for project records and ReviewUTCase for CASE reviews.")
        self._source_documents = capture_source_documents(
            self.workspace, self.dut, self.project, self.cfg.get_value("runtime_options.ut_documents", None))

    def _run(self, action, phase="tests", run_manager=None, report=None, markdown=None, observation_id=None,
             symbols=None, topic=None, section=None, lemma_ids=None, skill=None, lemma_view=None):
        """Dispatch a fixed operation under the configured workspace write policy."""
        try:
            args = ProjectArgs(action=action, phase=phase, report=report, markdown=markdown, observation_id=observation_id,
                               symbols=symbols, topic=topic, section=section, lemma_ids=lemma_ids, skill=skill, lemma_view=lemma_view)
            if lemma_view is not None and (action != 'lemmas' or lemma_ids is not None or skill is not None):
                raise ValueError('Provide lemma_view only for the action=lemmas index.')
            if section is not None and not ((action == 'api' and topic) or (action == 'lemmas' and skill)):
                raise ValueError('Provide section only with action=api + topic or action=lemmas + skill')
            if (symbols is not None or topic is not None) and action != 'api':
                raise ValueError('Provide symbols and topic only for action=api')
            if (lemma_ids is not None or skill is not None) and action != 'lemmas':
                raise ValueError('Provide lemma_ids or skill only for action=lemmas')
            if lemma_ids is not None and skill is not None:
                raise ValueError('Provide either lemma_ids or skill for action=lemmas, not both')
            if (args.report is not None) != (action == "export_case") or (args.markdown is not None and action != "export_case"):
                raise ValueError("Provide report and optional markdown only for action=export_case")
            if (args.observation_id is not None) != (action == 'focus_wave'):
                raise ValueError('Provide observation_id only for action=focus_wave')
            if action == 'lemmas':
                from ..lemmas import query_lemmas, query_package_skill, screening_inputs

                if args.skill is not None:
                    return query_package_skill(args.skill, section=args.section)

                get = self.cfg.get_value
                auto_hint = get('runtime_options.ut_lemma_auto_hint', True)
                candidates = args.lemma_view == 'candidates'
                signal_text, design = '', {}
                if not args.lemma_ids and (auto_hint or candidates):
                    inventory = inspect_inputs(self.workspace, self.dut, self.project,
                                               get('runtime_options.ut_documents', None),
                                               get('runtime_options.ut_rtl_dirs', None))
                    signal_text, design = screening_inputs(self.workspace, self.dut, inventory)
                return query_lemmas(get('runtime_options.ut_lemma_packs', None),
                                     extra_paths=get('runtime_options.ut_lemma_pack_paths', None),
                                     lemma_ids=args.lemma_ids, signal_text=signal_text, auto_hint=auto_hint,
                                     layers=None if args.lemma_view == 'all' else get('runtime_options.ut_lemma_layers', None),
                                     candidates=candidates, profile=design.get('profile'), option='ut_lemma_packs')
            if action == 'api':
                from .toffee_api import query_api
                return query_api(Path(self.workspace).resolve(), local_path(self.workspace, self.project, allow_root=True),
                                 args.symbols, args.topic, args.section)
            if action == 'focus_wave':
                from ..simulation.waveform import WaveArgs, inspect_waveform, viewer_focus
                from ..workspace.paths import direct_path, file_revision
                from ucagent.util.waveform_viewer import (WAVEFORM_METADATA_LOCK, build_waveform_metadata,
                                                         build_waveform_viewer_url, write_waveform_metadata)

                observation = self.observations.get(args.observation_id)
                sample = observation.sample
                at = sample['at_time']
                query = WaveArgs(test_case_name=sample['nodeid'], run=observation.run, waveform=sample['waveform'],
                                 signal_groups=sample['signal_groups'], begin_time=at, end_time=at + 1)
                with reader_scope(configured_readers(self.cfg)):
                    result = inspect_waveform(self.workspace, self.project, self.dut, query)
                root = Path(self.workspace).resolve()
                path = direct_path(local_path(root, (Path(self.project) / result['waveform']).as_posix()))
                if result['timeline'][0]['values'] != sample['values'] or list(file_revision(path)) != observation.revision:
                    raise ValueError('观察已不适用，请重新查询实际录制。')
                meta, payload, _ = build_waveform_metadata(root, path.relative_to(root).as_posix(),
                                                           test_case=sample['nodeid'], test_dir=root / self.project / 'tests')
                payload.update(viewer_focus(sample))
                with WAVEFORM_METADATA_LOCK:
                    target = direct_path(local_path(root, meta))
                    require_writable(root, self.cfg, [target])
                    if target.exists():
                        raise ValueError(f'{meta} 已有查看配置，请从工作区打开并定位到时间 {at}。')
                    write_waveform_metadata(root, meta, payload, write_dirs=self.cfg.get_value('write_dirs', []),
                                            un_write_dirs=self.cfg.get_value('un_write_dirs', []))
                return {'ok': True, 'url': build_waveform_viewer_url(meta), 'at_time': at, 'waveform': result['waveform']}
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
                with reader_scope(configured_readers(self.cfg)):
                    return export_case(self.workspace, self.project, self.dut, args.report, args.markdown,
                                       observations=self.observations,
                                       authorize=lambda paths, **flags: require_writable(self.workspace, self.cfg, paths, **flags))
            if action == "scaffold":
                return {"ok": True, **scaffold(self.workspace, self.dut, self.project,
                                               self.cfg.get_value("runtime_options.ut_dut_package", None),
                                               authorize=lambda paths: require_writable(self.workspace, self.cfg, paths))}
            root = local_path(self.workspace, self.project, allow_root=True)
            candidates = ([root / "results/input_inventory.json"] if action == "inspect"
                          else [root / "docs/Report.md", root / SUMMARY_JSON])
            require_writable(self.workspace, self.cfg, candidates)
            if action == "inspect":
                if has_layout(root):
                    check_layout(root)
                data = inspect_inputs(self.workspace, self.dut, self.project,
                                      self.cfg.get_value("runtime_options.ut_documents", None),
                                      self.cfg.get_value("runtime_options.ut_rtl_dirs", None),
                                      self.cfg.get_value("runtime_options.ut_document_mode", "auto"))
                data.update(check_build_inventory(self.workspace, root, registered_build_options(self.cfg), data,
                                                  self.cfg.get_value("runtime_options.ut_rtl_dirs", None)))
                extract_pdfs(self.workspace, root, data, self._source_documents,
                             authorize=lambda paths: require_writable(self.workspace, self.cfg, paths))
                record_source_documents(self.workspace, self.dut, self.project, self._source_documents,
                                        pdf_text=data.get("pdf_text"))
                write_json(root / "results/input_inventory.json", data)
                return {"ok": True, **data}
            with reader_scope(configured_readers(self.cfg)):
                ctx = StageCheckContext.from_config(self.workspace, self.project, self.dut, 'summary', self.cfg)
                data = summarize(self.workspace, self.dut, self.project,
                                 lemma_catalog=ctx.lemma_catalog,
                                 documents=self.cfg.get_value('runtime_options.ut_documents', None),
                                 rtl_dirs=self.cfg.get_value('runtime_options.ut_rtl_dirs', None),
                                 document_mode=self.cfg.get_value('runtime_options.ut_document_mode', None),
                                 line_coverage_required=self.cfg.get_value("runtime_options.ut_line_coverage", None),
                                 thresholds=configured_thresholds(self.cfg), seed=configured_seed(self.cfg))
            coverage = data['functional_coverage']
            return {"ok": True, "status": data["status"], "run": data["run"], "tests": data["tests"],
                    "report": f"{self.project}/docs/Report.md", "machine_report": f"{self.project}/{SUMMARY_JSON}",
                    "problems": data["problems"],
                    "specification_issues": data["specification_issues"][:12],
                    "tier_summary": data['tier_summary'],
                    "lemma_results": {key: row['status'] for key, row in data.get('lemma_results', {}).items()},
                    "weak_assertions": {node: hits[:2] for node, hits in list(data['weak_assertions'].items())[:12]},
                    "weak_assertions_total": len(data['weak_assertions']),
                    "functional_coverage_state": coverage['state'],
                    **functional_gaps(coverage),
                    "issue_problems": data["issue_problems"][:12],
                    "case_counts": data['case_counts'], "progress": data['progress'], "rca_warnings": data['rca_warnings'][:12],
                    "checkpoints_for_review": data['checkpoints_for_review'][:12],
                    "unclassified_failures": data["unclassified_failures"][:12],
                    "missing_scenarios": data["missing_scenarios"][:12],
                    "matrix_gaps": data["matrix_gaps"][:12], "targeted_conflicts": data["targeted_conflicts"][:12],
                    "unconfirmed_requirements": data["unconfirmed_requirements"][:12],
                    "scope_exclusions": data["scope_exclusions"][:12], "issues_total": len(data["issues"])}
        except BuildInputError as error:
            return {"ok": False, **error.diagnostic}
        except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as error:
            return {"ok": False, "error_code": "UT_PROJECT_ERROR", "error": str(error)[:2000],
                    "next_action": "Check the named path or project setting, then retry this operation."}
