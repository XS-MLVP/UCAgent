#coding=utf-8
"""Formal verification checkers for the Formal workflow example.

Each Checker class implements a ``do_check(timeout, **kwargs)`` method that
returns ``(success: bool, result: object)``.

Classes are ordered by pipeline stage:

Infrastructure
--------------
FormalStageContext          — shared mtime-cached data (log / doc / checker.sv)
IterationTracker           — tracks verification iterations and convergence

Checker → Stage mapping
-----------------------
EnvSyntaxChecker            — Stage 4  : pyslang syntax validation of checker.sv
WrapperTimingChecker        — Stage 4  : wrapper.sv has clk / rst_n
PropertyStructureChecker    — Stage 5  : SVA properties match spec CK-* entries
ScriptGenerationChecker     — Stage 6  : TCL keyword check + formal execution
EnvironmentAnalysisChecker  — Stage 7  : validates 07_env_analysis.md completeness
                                         (also emits TT/FALSE diagnostic report)
CoverageAnalysisChecker     — Stage 8  : COI coverage from fanin.rep
CounterexampleTestgenChecker— Stage 9  : counterexample Python test file validation
BugReportConsistencyChecker — Stage 10 : bug_report.md covers all RTL_BUG entries
StaticFormalBugLinkageChecker— Stage 11: links static-analysis bugs to formal results

Design principles:
- RTL bug classification is document-driven: current failing assertions must agree with
  the analysis in .formal_records.yaml.
- Log parsing is centralised in ``parse_avis_log()`` (``formal_tools.py``)
  and cached via ``FormalStageContext`` across checkers in the same stage.
- All return values use ``self._pass(msg)`` / ``self._fail(err, details, suggestion)``
  helpers for consistency.  Complex results use ``return True/False, dict``.
- Parsing and execution logic lives in ``formal_tools.py`` — checkers only
  orchestrate validation.
"""

import json
import os
import re
import time
from pathlib import Path
from fractions import Fraction

from ucagent import Checker
from ucagent.util.log import info, warning


# Shared utilities – single source of truth
from formal.skills.lib.formal_paths import FormalPaths
from formal.skills.lib.formal_tools import (
    valid_sva_body,
    extract_property_code,
    assertion_links,
    extract_property_details,
    run_formal_verification,
    generate_bug_report_doc,
    extract_static_bugs,
    summarize_execution,
    extract_python_test_functions,
    analyze_signal_coverage_usage,
    FormalStageContext,
    log_filename,
    parse_coverage,
    required_script_commands,
    load_records,
    get_all_ck_from_records,
    proof_dependencies,
    analysis_entry_numbers,
    verify_bug_report,
    proof_property_names,
    update_records_sva_body,
    save_records,
    auto_scaffold_analysis_entries,
    auto_scaffold_bug_entries,
    generate_planning_doc,
    generate_env_analysis_doc,
    generate_basic_info_doc,
    generate_summary_doc,
    render_formal_environment,
    get_primary_clock_reset,
    validate_extra_config_against_design,
)

class BaseFormalChecker(Checker):
    """Base class for formal verification checkers."""
    def __init__(self, dut_name, **kwargs):
        super().__init__()
        self.dut_name = dut_name
        self.accepted_ratio_threshold = float(kwargs.get("accepted_ratio_threshold", 100.0))
        if not 0 <= self.accepted_ratio_threshold <= 100:
            raise ValueError("accepted_ratio_threshold must be between 0 and 100")
        self.paths = FormalPaths(dut=dut_name, out="formal_test")

    def set_workspace(self, workspace):
        """Use this checker's workspace and resolved output independently of other run sessions."""
        cfg = getattr(self, "cfg", None)
        values = cfg.get_value("_temp_cfg", {}) if cfg else {}
        self.paths = FormalPaths(workspace=os.path.abspath(workspace), dut=self.dut_name, out=values.get("OUT"))
        return super().set_workspace(workspace)

    def _pass(self, msg: str) -> tuple[bool, str]:
        return True, msg

    def _fail(self, err: str, details: str = "", suggestion: str = "") -> tuple[bool, dict]:
        return False, {"error": err, "details": details, "suggestion": suggestion}

    def _read_records(self):
        """Report malformed YAML before checking individual stage requirements."""
        try:
            return load_records(self.paths.records_yaml), None
        except (OSError, ValueError) as error:
            return None, self._fail("Cannot read .formal_records.yaml", str(error),
                                    "Correct the indicated file or field and rerun Check.")

    def _ensure_tcl_executed(self, timeout, *, require_existing=False):
        """Re-render current records and reuse a proof only for identical inputs and evidence."""
        try:
            render_formal_environment(self.paths, load_records(self.paths.records_yaml))
        except (OSError, ValueError) as error:
            return {"success": False, "error": str(error)}
        return run_formal_verification(self.paths.tcl, timeout, paths=self.paths, reuse=True,
                                       require_existing=require_existing,
                                       on_start=lambda worker: self.set_check_process(worker, timeout))


class PlanningStructureChecker(BaseFormalChecker):
    """Validates YAML-backed planning data and renders the planning doc."""

    def do_check(self, timeout=0, **kwargs) -> tuple[bool, object]:
        """Validate planning fields in .formal_records.yaml and render the planning markdown."""
        records, failure = self._read_records()
        if failure:
            return failure
        if not records or not records.planning:
            return self._fail(
                "❌ planning data missing in .formal_records.yaml",
                suggestion="Fill planning in .formal_records.yaml using ReplaceStringInFile.",
            )

        planning = records.planning
        errors = []
        if not str(planning.get("project_overview", "")).strip():
            errors.append("project_overview is empty")
        if not (planning.get("verification_scope", {}) or {}).get("included"):
            errors.append("verification_scope.included is empty")
        if not planning.get("strategy"):
            errors.append("strategy is empty")
        if not planning.get("deliverables"):
            errors.append("deliverables is empty")
        if not planning.get("risks"):
            errors.append("risks is empty")

        if errors:
            return self._fail(
                f"❌ planning validation failed ({len(errors)} issues)",
                details="\n".join(f"  - {e}" for e in errors),
            )

        if not generate_planning_doc(records, self.paths.planning):
            return self._fail(f"Could not render {os.path.basename(self.paths.planning)}",
                              suggestion="Check planning fields and the report path, then rerun Check.")
        info(f"Auto-generated planning doc: {self.paths.planning}")
        return self._pass("✅ Planning section is complete and rendered.")


class BasicInfoStructureChecker(BaseFormalChecker):
    """Validates YAML-backed basic info data and renders the basic info doc."""

    def do_check(self, timeout=0, **kwargs) -> tuple[bool, object]:
        """Validate basic_info fields in .formal_records.yaml and render the basic info markdown."""
        records, failure = self._read_records()
        if failure:
            return failure
        if not records or not records.basic_info:
            return self._fail(
                "❌ basic_info data missing in .formal_records.yaml",
                suggestion="Fill basic_info in .formal_records.yaml using ReplaceStringInFile.",
            )

        basic_info = records.basic_info
        errors = []
        mapping_keys = ("ports", "clock_reset", "architecture", "special_units", "env_config_notes")
        for key in mapping_keys:
            if not isinstance(basic_info.get(key), dict):
                errors.append(f"basic_info.{key} must be a mapping")
        if not isinstance(basic_info.get("parameters"), list):
            errors.append("basic_info.parameters must be a list of parameter mappings")
        list_keys = ("core_functions", "correctness_requirements", "parameter_impact")
        for key in list_keys:
            if not isinstance(basic_info.get(key), list):
                errors.append(f"basic_info.{key} must be a list")
            elif any(not isinstance(item, str) for item in basic_info[key]):
                errors.append(f"basic_info.{key} items must be strings")
        if errors:
            return self._fail("Incomplete basic_info in .formal_records.yaml", "\n".join(errors),
                              "Fill the listed mappings using the current stage field list, then retry Check.")
        if not str(basic_info.get("module_type", "")).strip():
            errors.append("module_type is empty")
        if not (basic_info.get("ports", {}) or {}).get("inputs"):
            errors.append("ports.inputs is empty")
        if not (basic_info.get("ports", {}) or {}).get("outputs"):
            errors.append("ports.outputs is empty")
        if type(basic_info.get("is_top")) is not bool:
            errors.append("is_top must be a boolean")
        if not str(basic_info.get("design_type", "")).strip() or not str(basic_info.get("conclusion", "")).strip():
            errors.append("design_type and conclusion must be nonempty strings")
        for direction in ("inputs", "outputs"):
            ports = basic_info["ports"].get(direction)
            if not isinstance(ports, list) or any(
                    not isinstance(port, dict) or any(not str(port.get(field, "")).strip()
                    for field in ("name", "width", "signal_type", "desc")) for port in ports):
                errors.append(f"ports.{direction} must be a list of complete port mappings")
        for key in ("ascii_diagram", "datapath", "control_logic"):
            if not isinstance(basic_info["architecture"].get(key), str) or not basic_info["architecture"][key].strip():
                errors.append(f"architecture.{key} must be a nonempty string")
        for kind in ("arithmetic", "storage"):
            units = basic_info["special_units"].get(kind)
            if not isinstance(units, list) or any(
                    not isinstance(item, dict) or not str(item.get("unit_type", "")).strip()
                    or type(item.get("exists")) is not bool or not isinstance(item.get("note"), str)
                    for item in units):
                errors.append(f"special_units.{kind} must be a list of unit_type/exists/note mappings")
        notes = basic_info["env_config_notes"]
        for key in ("clock_constraints", "input_constraints"):
            if not isinstance(notes.get(key), list) or any(not isinstance(item, str) for item in notes[key]):
                errors.append(f"env_config_notes.{key} must be a string list")
        if not isinstance(notes.get("reset_sequence"), str):
            errors.append("env_config_notes.reset_sequence must be a string")
        clock_reset = basic_info["clock_reset"]
        if type(clock_reset.get("clock_count")) is not int or not isinstance(clock_reset.get("clock_signal"), str):
            errors.append("clock_reset.clock_count and clock_signal must be provided")
        if any(not isinstance(clock_reset.get(key), str) for key in
               ("clock_type", "cdc_note", "reset_signal", "reset_type", "reset_init_state")):
            errors.append("clock_reset clock_type/cdc_note/reset_signal/reset_type/reset_init_state must be strings")
        for index, parameter in enumerate(basic_info["parameters"]):
            if not isinstance(parameter, dict) or any(not str(parameter.get(key, "")).strip()
                    for key in ("name", "default", "range", "desc")):
                errors.append(f"parameters[{index}] must contain name/default/range/desc")
        errors.extend(validate_extra_config_against_design(records))
        if not basic_info.get("core_functions"):
            errors.append("core_functions is empty")
        if not basic_info.get("correctness_requirements"):
            errors.append("correctness_requirements is empty")

        if errors:
            return self._fail(
                f"❌ basic_info validation failed ({len(errors)} issues)",
                details="\n".join(f"  - {e}" for e in errors),
            )

        if not generate_basic_info_doc(records, self.paths.basic_info):
            return self._fail(f"Could not render {os.path.basename(self.paths.basic_info)}",
                              suggestion="Check basic_info field types in .formal_records.yaml and output permissions, then retry Check.")
        info(f"Auto-generated basic info doc: {self.paths.basic_info}")
        return self._pass("✅ Basic info section is complete and rendered.")


class FormalSpecJsonChecker(BaseFormalChecker):

    """Validates the spec structure in .formal_records.yaml."""

    def __init__(self, dut_name, check_level="ck", **kwargs):
        super().__init__(dut_name, **kwargs)
        self._counts = {"fg": 0, "fc": 0, "ck": 0}
        self._check_level = check_level.lower() if check_level else "ck"

    def do_check(self, timeout=0, **kwargs) -> tuple[bool, object]:
        """Validates the formal specification structure and content."""
        records_path = self.paths.records_yaml
        if not os.path.exists(records_path):
            return self._fail(
                f"❌ .formal_records.yaml not found at {records_path}",
                suggestion="Restore .formal_records.yaml and fill spec.function_groups per guide_doc/functions_and_checks.md.",
            )

        records, failure = self._read_records()
        if failure:
            return failure
        if not records or not records.spec:
            return self._fail(
                "❌ Spec structure missing in .formal_records.yaml",
                suggestion="Add spec.function_groups to .formal_records.yaml per guide_doc/functions_and_checks.md.",
            )

        groups = records.spec.function_groups
        if not groups:
            return self._fail("❌ spec.function_groups is empty. Define at least one function group (FG).")

        errors = []
        fg_ids, fc_ids = set(), set()
        fc_count = 0
        ck_count = 0

        for fg in groups:
            fg_id = fg.id
            if not fg_id:
                errors.append("A function group is missing 'id' field.")
                continue
            if not fg_id.startswith("FG-") or not fg_id[3:].strip():
                errors.append(f"{fg_id}: Use FG- followed by a group name.")
            if fg_id in fg_ids:
                errors.append(f"Duplicate FG id '{fg_id}'. Use a unique id for each group.")
            fg_ids.add(fg_id)

            functions = fg.functions

            # FC-level checks (fc and ck levels)
            if self._check_level in ("fc", "ck"):
                if not functions:
                    errors.append(f"{fg_id}: No functions (FC) defined.")
                    continue

            for fc in functions:
                fc_id = fc.id
                if not fc_id:
                    errors.append(f"{fg_id}: A function is missing 'id' field.")
                    continue
                if self._check_level in ("fc", "ck"):
                    if not fc_id.startswith("FC-") or not fc_id[3:].strip():
                        errors.append(f"{fg_id}: Use FC- followed by a function name for '{fc_id}'.")
                    if fc_id in fc_ids:
                        errors.append(f"{fg_id}: Duplicate FC id '{fc_id}'. Use a unique id for each function.")
                    fc_ids.add(fc_id)
                fc_count += 1

                ck_count += len(fc.check_points)
                if self._check_level == "ck":
                    if not fc.check_points:
                        errors.append(f"{fc_id}: No check_points (CK) defined.")
                    for ck in fc.check_points:
                        required_group = {"assume": "FG-API", "cover": "FG-COVERAGE"}.get(ck.style.lower())
                        if required_group and fg_id != required_group:
                            errors.append(f"{ck.id}: Place {ck.style} checkpoints in {required_group}.")

        if self._check_level == "ck":
            try:
                proof_property_names(records)
            except ValueError as error:
                errors.append(str(error))

        for required in ("FG-API", "FG-COVERAGE"):
            if required not in fg_ids:
                errors.append(f"Add the required '{required}' group to spec.function_groups in .formal_records.yaml.")

        self._counts = {"fg": len(fg_ids), "fc": fc_count, "ck": ck_count}

        if errors:
            return self._fail(
                f"❌ Spec structure validation failed ({len(errors)} issues)",
                details="\n".join(f"  - {e}" for e in errors),
            )

        # Auto-generate Spec Markdown doc only at ck level (final sub-stage)
        if self._check_level == "ck":
            from formal.skills.lib.formal_tools import generate_spec_doc
            if not generate_spec_doc(records, self.paths.spec):
                return self._fail(f"Could not render {os.path.basename(self.paths.spec)}",
                                  suggestion="Check spec.function_groups and output permissions, then retry Check.")

        level_label = {"fg": "FG", "fc": "FG+FC", "ck": "FG+FC+CK"}[self._check_level]
        return self._pass(
            f"Spec structure valid ({level_label}): {len(fg_ids)} FG, {fc_count} FC, {ck_count} CK"
        )


    def get_template_data(self):
        return {
            "COUNT_FG": f"[FG:{self._counts['fg']}]" if self._counts["fg"] else "",
            "COUNT_FC": f"[FC:{self._counts['fc']}]" if self._counts["fc"] else "",
            "COUNT_CK": f"[CK:{self._counts['ck']}]" if self._counts["ck"] else "",
        }



class PropertyStructureChecker(BaseFormalChecker):
    """Validates the consistency of SVA property structure with the specification document."""

    # Temporal operators that must NOT appear in Comb-style properties
    _TEMPORAL_OPS = (
        '@(posedge', '@(negedge', '##', '$past', '$rose', '$fell',
        '$changed', '$stable',  # $stable is temporal in Comb context
        '|=>', 's_eventually',
    )

    def do_check(self, timeout=0, **kwargs) -> tuple[bool, object]:
        """Validates that SVA properties are defined in YAML and then renders SV files."""
        records_path = self.paths.records_yaml
        if not os.path.exists(records_path):
            return self._fail(f"Records file {records_path} not found.")

        records, failure = self._read_records()
        if failure:
            return failure
        if not records or not records.spec:
            return self._fail("No spec found in records.")

        errors = []
        ck_count = 0
        implemented_count = 0

        for fg in records.spec.function_groups:
            for fc_item in fg.functions:
                for ck in fc_item.check_points:
                    ck_count += 1
                    body = ck.sva_body or ""
                    if valid_sva_body(body):
                        implemented_count += 1
                    else:
                        errors.append(f"Missing or placeholder SVA implementation in YAML for '{ck.id}'")


        if errors:
            return self._fail(
                f"❌ SVA Implementation incomplete ({implemented_count}/{ck_count} implemented)",
                details="\n".join(f"  - {e}" for e in errors),
                suggestion="Fill each check_points[].sva_body in .formal_records.yaml per guide_doc/sva_property.md."
            )

        if not ck_count:
            return self._fail("No check points in .formal_records.yaml; complete the specification first.")
        try:
            render_formal_environment(self.paths, records)
        except (OSError, ValueError) as e:
            return self._fail(f"Error during rendering: {e}", suggestion="Check the DUT module header and .formal_records.yaml, then retry Check.")

        return self._pass(
            f"✅ All {ck_count} SVA properties implemented in YAML and rendered to SV files."
        )

    def get_template_data(self):
        return {}


# =============================================================================
# Script Generation Checker  (Stage 6)
# =============================================================================

class ScriptGenerationChecker(BaseFormalChecker):
    """Integrated checker for the script_generation stage."""
    def do_check(self, timeout=300, **kwargs) -> tuple[bool, object]:
        """Validates the formal verification script (TCL)."""
        records, failure = self._read_records()
        if failure:
            return failure
        if not records:
            return self._fail("❌ .formal_records.yaml not found", suggestion="Run previous stages first.")

        try:
            render_formal_environment(self.paths, records)
        except (OSError, ValueError) as e:
            return self._fail(f"❌ Failed to render formal environment: {e}",
                              suggestion="Check the DUT module header and basic_info/spec/extra_config.tcl in .formal_records.yaml.")

        # --- Step 1: TCL keyword check ---
        info("📝 Step 1/2: Checking TCL script keywords...")
        tcl_path = self.paths.tcl
        if not os.path.exists(tcl_path):
            return self._fail(f"TCL script not found: {tcl_path}")

        with open(tcl_path, 'r', encoding='utf-8') as f:
            tcl_content = f.read()

        clock_cfg, reset_cfg = get_primary_clock_reset(records)
        required_cmds = ["read_design", "prove"]
        if clock_cfg.get("signal"):
            required_cmds.append("def_clk")
        if reset_cfg.get("signal"):
            required_cmds.append("def_rst")
        missing = [k for k in required_cmds if k not in tcl_content]
        if missing:
            return self._fail(
                f"❌ Step 1/2 Failed: TCL script missing required commands: {missing}",
                details=f"Please add the missing commands to {tcl_path}",
            )
        info("✅ Step 1/2 Passed: TCL script keywords OK")

        # --- Step 2: Execute formal verification ---
        info("🚀 Step 2/2: Executing TCL script and validating...")
        res = run_formal_verification(tcl_path, timeout,
                                      on_start=lambda w: self.set_check_process(w, timeout),
                                      paths=self.paths)

        if not res["success"]:
            err = res.get("error", "Unknown error")
            return self._fail(
                "❌ Step 2/2 Failed: FormalMC execution did not produce results",
                details=f"{err}\n{summarize_execution(res.get('stdout', ''), res.get('stderr', ''))}",
                suggestion="Please check the TCL script, checker.sv, and wrapper.sv for syntax errors",
            )

        # Blackbox check
        if res.get("blackbox_count", 0) > 0:
            return self._fail(
                f"Design contains {res['blackbox_count']} blackboxes which is not allowed for complete formal verification.",
                details="Please modify your formal TCL script to ensure all RTL files are correctly included.",
            )

        # Log result analysis
        parsed = res.get("parsed_log") or {}
        failed_count = len(parsed.get("false", [])) + len(parsed.get("cover_fail", []))
        if failed_count > 0:
            return self._pass(
                f"✅ Script generation checks passed. "
                f"Verification completed, but {failed_count} properties failed. "
                f"The next stage will involve analyzing these failures."
            )

        if parsed.get("trivially_true"):
            return self._pass(f"Verification produced {len(parsed['trivially_true'])} TRIVIALLY_TRUE properties for analysis.")
        return self._pass("✅ Script generation checks passed. All properties passed.")



class EnvironmentAnalysisChecker(BaseFormalChecker):
    """Validates the environment analysis document against log results."""

    VALID_TT_ROOT_CAUSES = {"ASSUME_TOO_STRONG", "SIGNAL_CONSTANT", "WRAPPER_ERROR", "DESIGN_EXPECTED"}

    def __init__(self, dut_name, accepted_ratio_threshold=50.0, **kwargs):
        super().__init__(dut_name, accepted_ratio_threshold=accepted_ratio_threshold, **kwargs)

    @classmethod
    def validate_analysis(cls, records, log, checker_content, threshold):
        """Validate the current classifications and retain resolved entries for the audit trail."""
        analysis = records.analysis
        if not analysis:
            if log["trivially_true"] or log["false"] or log["cover_fail"]:
                return ["Missing analysis in .formal_records.yaml. Recheck the environment analysis."]
            return []
        errors = []
        for prefix, entries, labels in (
            ("TT", analysis.tt_entries, set(log["trivially_true"])),
            ("FA", analysis.fa_entries, set(log["false"] + log["cover_fail"])),
        ):
            try:
                analysis_entry_numbers(entries, prefix)
            except ValueError as error:
                errors.append(str(error))
            missing = labels.difference(e.prop_name for e in entries)
            if missing:
                errors.append(f"Missing {prefix} analysis for {', '.join(sorted(missing)[:10])}")
            for entry in entries:
                label = entry.prop_name
                if not entry.analysis.strip() or "[LLM-TODO" in entry.analysis:
                    errors.append(f"{entry.id} {label}: fill analysis with the evidence and reason")
                if label in labels:
                    if (entry.proof_id != records.run_results.proof_id or
                            entry.sva_code != extract_property_code(checker_content, label)):
                        errors.append(f"{entry.id} {label}: proof changed. Recheck the environment analysis.")
                if prefix == "TT":
                    if entry.root_cause not in cls.VALID_TT_ROOT_CAUSES:
                        errors.append(f"{entry.id} {label}: set root_cause per guide_doc/env_analysis.md")
                    required = "ACCEPTED" if label in labels else "FIXED"
                    if entry.action != required:
                        errors.append(f"{entry.id} {label}: current proof requires action {required}")
                else:
                    expected = ("RTL_BUG" if label in log["false"] else
                                "COVER_EXPECTED_FAIL" if label in log["cover_fail"] else "ENV_FIXED")
                    if entry.resolution != expected:
                        errors.append(f"{entry.id} {label}: justify {expected} or correct the environment and rerun the proof")
                    kind = "cover" if label.startswith("C_") else "assert"
                    if entry.prop_type != kind:
                        errors.append(f"{entry.id} {label}: set prop_type to {kind}")
        count = sum(e.action == "ACCEPTED" for e in analysis.tt_entries)
        total = len(analysis.tt_entries)
        if count * 100 > threshold * total:
            errors.append(f"TRIVIALLY_TRUE ACCEPTED ratio {count}/{total} exceeds {threshold:g}%. "
                          "Review the constraints and rerun the proof.")
        return errors

    def do_check(self, timeout=300, **kwargs) -> tuple:
        """Validates the formal environment analysis report."""
        result = self._ensure_tcl_executed(timeout)
        if not result["success"]:
            return self._fail("Formal verification failed", result["error"],
                              "Check the selected RTL and SVA properties, then rerun Check.")
        records_path = self.paths.records_yaml
        records, failure = self._read_records()
        if failure:
            return failure
        if not records or not records.run_results:
            return self._fail("Missing proof results in .formal_records.yaml",
                              suggestion="Check the current proof and rerun Check.")
        run_res = records.run_results
        log_result_dict = result["parsed_log"]
        tt_props = log_result_dict["trivially_true"]
        false_props = log_result_dict["false"]
        cover_fail = log_result_dict["cover_fail"]
        checker_path = self.paths.checker

        info(f"🔍 Analysis data loaded from YAML (Timestamp: {run_res.timestamp})")

        # Step 2: Convergence Check
        history = run_res.iteration_history
        conv_msg = ""
        if len(history) >= 2:
            prev, curr = history[-2], history[-1]
            prev_fail = prev.fail_count + prev.cover_fail
            curr_fail = curr.fail_count + curr.cover_fail
            prev_pass = prev.pass_count + prev.cover_pass
            curr_pass = curr.pass_count + curr.cover_pass
            
            if curr_pass < prev_pass:
                conv_msg += f"⚠️  REGRESSION: Pass count decreased ({prev_pass} → {curr_pass}).\n"
            if curr_fail > prev_fail:
                conv_msg += f"⚠️  DEGRADATION: Fail count increased ({prev_fail} → {curr_fail}).\n"
            if curr_fail >= prev_fail and len(history) >= 3:
                # Basic stagnation check
                p2_fail = history[-3].fail_count + history[-3].cover_fail
                if p2_fail <= prev_fail:
                    conv_msg += "⚠️  STAGNATION: Fail count has not decreased for 3 iterations.\n"

        try:
            checker_content = Path(checker_path).read_text(encoding="utf-8")
            if auto_scaffold_analysis_entries(records, log_result_dict, checker_content):
                save_records(records_path, records)
            errors = self.validate_analysis(records, log_result_dict, checker_content, self.accepted_ratio_threshold)
        except (OSError, ValueError) as error:
            return self._fail("Cannot verify analysis in .formal_records.yaml", str(error),
                              "Correct the indicated entries using guide_doc/env_analysis.md and rerun Check.")
        tt_entries = {e.prop_name: e.model_dump() for e in records.analysis.tt_entries}
        fa_entries = {e.prop_name: e.model_dump() for e in records.analysis.fa_entries}
        warnings = []
        # --- 6f: Convergence warnings ---
        if conv_msg:
            warnings.append(conv_msg)

        # Build report
        report = {
            "log_summary": {
                "assert_pass": len(log_result_dict["pass"]),
                "assert_trivially_true": len(tt_props),
                "assert_fail": len(false_props),
                "cover_pass": len(log_result_dict["cover_pass"]),
                "cover_fail": len(cover_fail),
            },
            "doc_summary": {
                "tt_entries": len(tt_entries),
                "fa_entries": len(fa_entries),
                "rtl_bug_count": sum(1 for e in fa_entries.values()
                                     if (e.get("resolution") or "").strip().upper() == "RTL_BUG"),
            },
            "iteration": len(history),
        }

        if warnings:
            report["warnings"] = warnings

        if errors:
            report["errors"] = errors
            report["error"] = (
                f"❌ Environment analysis validation failed ({len(errors)} issues)\n\n"
                + "\n\n".join(errors)
            )
            return False, report

        if not generate_env_analysis_doc(records, log_result_dict, self.paths.analysis):
            return self._fail(f"Could not render {os.path.basename(self.paths.analysis)}",
                              suggestion="Check analysis entries and the report path, then rerun Check.")

        # Build summary
        tt_fixed = sum(1 for e in tt_entries.values()
                       if (e.get("action") or "").strip().upper() == "FIXED")
        tt_accepted = sum(1 for e in tt_entries.values()
                          if (e.get("action") or "").strip().upper() == "ACCEPTED")
        fa_rtl_bug = sum(1 for e in fa_entries.values()
                         if (e.get("resolution") or "").strip().upper() == "RTL_BUG")
        fa_env_fixed = sum(1 for e in fa_entries.values()
                           if (e.get("resolution") or "").strip().upper() == "ENV_FIXED")
        fa_env_pending = sum(1 for e in fa_entries.values()
                             if (e.get("resolution") or "").strip().upper() == "ENV_PENDING")
        fa_cover_expected = sum(1 for e in fa_entries.values()
                                if (e.get("resolution") or "").strip().upper() == "COVER_EXPECTED_FAIL")

        report["message"] = (
            f"✅ Environment analysis validation passed (iteration #{len(history)})\n"
            f"  TRIVIALLY_TRUE: {len(tt_entries)} analyzed "
            f"({tt_fixed} fixed, {tt_accepted} accepted)\n"
            f"  FALSE: {len(fa_entries)} analyzed "
            f"({fa_rtl_bug} RTL_BUG, "
            f"{fa_env_fixed} ENV_FIXED, {fa_env_pending} ENV_PENDING, "
            f"{fa_cover_expected} COVER_EXPECTED_FAIL)"
        )
        if warnings:
            report["message"] += "\n  " + "\n  ".join(warnings)

        return True, report




# =============================================================================
# Coverage Analysis  (Stage 8)
# =============================================================================

def _meets_coverage(coi, threshold):
    """Compare measured counts directly, including when the displayed percent is rounded."""
    nets = coi["nets"]
    return 100 * nets["covered"] >= Fraction(str(threshold)) * nets["total"]


class CoverageAnalysisChecker(BaseFormalChecker):
    """Coverage analysis checker for the coverage_analysis_and_optimization stage."""

    def __init__(self, dut_name, **kwargs):
        super().__init__(dut_name, **kwargs)
        self.coi_threshold = float(kwargs.get("coi_threshold", 100.0))
        if not 0 <= self.coi_threshold <= 100:
            raise ValueError("coi_threshold must be between 0 and 100")

    def do_check(self, timeout=300, **kwargs) -> tuple[bool, object]:
        """Check measured Nets coverage against the configured threshold."""
        result = self._ensure_tcl_executed(timeout)
        if not result["success"]:
            return self._fail("Formal verification failed", result["error"],
                              "Check the selected RTL and SVA properties, then rerun Check.")
        try:
            coi = parse_coverage(self.paths.tests)
        except (OSError, ValueError) as error:
            return self._fail("Invalid or missing avis/fanin.rep", str(error),
                              "Regenerate the COI report for the current design and rerun Check.")

        nets = coi["nets"]
        overall_pct = coi["overall_pct"]
        uncovered = coi["uncovered"]
        all_ok = _meets_coverage(coi, self.coi_threshold)

        report = {
            "Threshold": f">= {self.coi_threshold:g}%",
            "Overall COI Pct": f"{overall_pct:.4f}%",
            "Uncovered Signal Count": len(uncovered),
            "Uncovered Signals (First 30)": uncovered[:30],
        }

        for key in ("nets", "dffs"):
            if key in coi:
                metric = coi[key]
                report[f"{key.title()} COI"] = f"{metric['pct']:.4f}% ({metric['covered']}/{metric['total']})"

        if all_ok:
            return True, {
                "message": f"✅ COI coverage reached threshold: {overall_pct:.1f}%",
                "report": report
            }
        else:
            issues = [
                f"Insufficient COI: {nets['covered']}/{nets['total']} Nets covered, need >= {self.coi_threshold:g}%\n"
                f"  → Check the 'FormalMC' output to find which logic is not influenced by assertions.\n"
                f"  → Typically, you should write assertions monitoring the uncovered signals, or trace to find unused logic."
            ]
            if uncovered:
                signal_list = "\n".join(f"    - {s}" for s in uncovered[:20])
                issues.append(
                    f"Uncovered signals ({len(uncovered)} total, showing first 20):\n"
                    f"{signal_list}\n"
                    f"  → Write assert/cover properties that reference these signals to increase COI.\n"
                    f"  → If a signal is genuinely unreachable from the checker module ports, mark it as [UNREACHABLE] in the spec."
                )

            # Check if RTL_BUG exists — provide context but do NOT auto-bypass
            try:
                ctx = FormalStageContext.get_or_create(self)
                rtl_bugs = ctx.get_rtl_bug_properties(self.paths.analysis)
                if rtl_bugs:
                    issues.append(
                        f"ℹ️  Note: {len(rtl_bugs)} RTL_BUG(s) confirmed in env analysis ({', '.join(rtl_bugs[:5])}).\n"
                        f"  COI is a structural metric and is NOT affected by property pass/fail status.\n"
                        f"  If coverage is still low, add assertions referencing the uncovered signals listed above."
                    )
            except Exception:
                pass  # Don't let context lookup failure block the checker

            # Add property count context to help LLM understand the current state
            try:
                checker_path = self.paths.checker
                if os.path.exists(checker_path):
                    ctx = FormalStageContext.get_or_create(self)
                    checker_content = ctx.get_checker_content(checker_path)
                    n_assert = len(re.findall(r'\bassert\s+property\b', checker_content))
                    n_cover  = len(re.findall(r'\bcover\s+property\b', checker_content))
                    n_assume = len(re.findall(r'\bassume\s+property\b', checker_content))
                    report["property_counts"] = {
                        "assert": n_assert, "cover": n_cover, "assume": n_assume
                    }
                    # Check if uncovered signals only appear in cover but not assert
                    if uncovered:
                        issues.extend(analyze_signal_coverage_usage(checker_content, uncovered))
            except Exception:
                pass

            return False, {
                "error": "\n".join(issues),
                "report": report,
                "suggestion": f"View complete list of uncovered signals: {self.paths.fanin}"
            }



# =============================================================================
# Counterexample Python Test Generation Checker
# =============================================================================

def _classified_defects(checker, timeout):
    """Read current classifications only after matching them against the latest proof."""
    proof = checker._ensure_tcl_executed(timeout, require_existing=True)
    if not proof["success"]:
        raise ValueError(proof["error"])
    records = load_records(checker.paths.records_yaml)
    if not records or not records.run_results:
        raise ValueError("Missing proof results in .formal_records.yaml")
    log = proof["parsed_log"]
    errors = EnvironmentAnalysisChecker.validate_analysis(
        records, log, Path(checker.paths.checker).read_text(encoding="utf-8"), checker.accepted_ratio_threshold)
    if errors:
        raise ValueError("\n".join(errors[:10]))
    return records, log["false"], log


class CounterexampleTestgenChecker(BaseFormalChecker):
    """Validate the structure of the tests for current RTL defects."""

    def do_check(self, timeout=0, **kwargs) -> tuple[bool, object]:
        """Check exact, unique test names and executable assertions and cleanup in each test."""
        try:
            _, defects, _ = _classified_defects(self, timeout)
        except (ValueError, OSError) as error:
            return self._fail("Check the current proof and .formal_records.yaml", str(error),
                              "Update the environment analysis for this DUT and rerun Check.")
        path = Path(self.paths.test_file)
        try:
            if not defects:
                lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
                if not any(line.lstrip("# ").strip() for line in lines) or any(not line.startswith("#") for line in lines):
                    raise ValueError("Leave only a comment explaining why no counterexample tests are required.")
                return self._pass("No RTL_BUG properties to reproduce.")
            functions = extract_python_test_functions(str(path), paths=self.paths)
        except (OSError, SyntaxError, ValueError) as error:
            return self._fail(f"Invalid counterexample file: {path.name}", str(error),
                              f"Create or correct {path.name} following guide_doc/counterexample.md.")

        expected = {"test_cex_" + label.removeprefix("A_").lower() for label in defects}
        errors = []
        if len(expected) != len(defects):
            errors.append("Distinct assertions need distinct lowercase test names. Rename conflicting CK identifiers.")
        for name in sorted(expected - functions.keys()):
            errors.append(f"Missing test {name}")
        for name in sorted(functions.keys() - expected):
            errors.append(f"Unexpected test {name}")
        for name, evidence in functions.items():
            if not evidence["has_assert"]:
                errors.append(f"{name}: assert an actual dut output or its saved value inside try")
            if not evidence["has_finish"]:
                errors.append(f"{name}: call dut.Finish() in finally")
        if errors:
            return self._fail(f"Invalid counterexample tests in {path.name}", "\n".join(errors[:10]),
                              "Use one test per RTL_BUG as shown in guide_doc/counterexample.md.")
        return True, {"message": "Counterexample test structure checked", "rtl_bugs": defects,
                      "test_functions": list(functions)}


def _bug_report_errors(paths, records, defects):
    """Cross-check defect identities, specification hierarchy and selected physical RTL lines."""
    bugs = records.bugs or []
    errors = []
    if len({bug.id for bug in bugs}) != len(bugs):
        errors.append("Duplicate BG-FORMAL identifier")
    if len(bugs) != len(defects) or {bug.property for bug in bugs} != set(defects):
        errors.append("Report exactly one bug per current RTL_BUG: " + ", ".join(defects[:10]))
    links = assertion_links(records)
    sources, _ = proof_dependencies(paths)
    rtl_files = {file.relative_to(paths.workspace).as_posix() for file in sources}
    line_counts = {}
    for bug in bugs:
        if bug.proof_id != records.run_results.proof_id:
            errors.append(f"{bug.id}: proof changed. Recheck the bug report.")
        if not re.fullmatch(r"BG-FORMAL-[0-9]{3,}", bug.id):
            errors.append(f"Invalid BG-FORMAL identifier for {bug.property}")
        for key, value in bug.model_dump().items():
            if isinstance(value, str) and (not value.strip() or "[LLM-TODO" in value):
                errors.append(f"{bug.id}: fill {key}")
        for key in ("severity", "confidence"):
            if getattr(bug, key) not in {"HIGH", "MEDIUM", "LOW"}:
                errors.append(f"{bug.id}: set {key} to HIGH, MEDIUM or LOW")
        if links.get(bug.property) != (bug.ck_id, bug.fc_id, bug.fg_id):
            errors.append(f"{bug.id}: ck_id, fc_id and fg_id must match spec for {bug.property}")
        if bug.rtl_file not in rtl_files:
            errors.append(f"{bug.id}: rtl_file must name a selected RTL file relative to the workspace")
            continue
        if bug.rtl_file not in line_counts:
            with (Path(paths.workspace) / bug.rtl_file).open("rb") as source:
                line_counts[bug.rtl_file] = sum(1 for _ in source)
        if not 1 <= bug.rtl_line <= line_counts[bug.rtl_file]:
            errors.append(f"{bug.id}: rtl_line outside {bug.rtl_file} (1..{line_counts[bug.rtl_file]})")
    return errors


class BugReportConsistencyChecker(BaseFormalChecker):
    """Require a current, complete and reproducibly rendered bug report."""

    def do_check(self, timeout=0, **kwargs) -> tuple[bool, object]:
        """Validate bug entries against the current proof and publish only the checked report."""
        try:
            records, defects, _ = _classified_defects(self, timeout)
            if not defects:
                if records.bugs or os.path.lexists(self.paths.bug_report):
                    return self._fail("No current RTL_BUG, but previous findings remain",
                                      suggestion=f"Set bugs to [] and move the old {self.paths.bug_report} out of the output directory.")
                return self._pass("No RTL defects to report.")
            if auto_scaffold_bug_entries(records):
                save_records(self.paths.records_yaml, records)
            errors = _bug_report_errors(self.paths, records, defects)
        except (OSError, ValueError) as error:
            return self._fail("Cannot verify bugs in .formal_records.yaml", str(error),
                              "Check the proof, analysis, selected RTL and output directory, then rerun Check.")
        if errors:
            return self._fail("Incomplete or inconsistent bugs in .formal_records.yaml", "\n".join(errors[:10]),
                              "Correct the listed entries using guide_doc/bug_report.md and rerun Check.")
        if not generate_bug_report_doc(records, self.paths.bug_report):
            return self._fail(f"Could not render {self.paths.bug_report}",
                              suggestion="Check the bug fields and output directory, then rerun Check.")
        return True, {"message": "Bug report generated", "rtl_defects": defects}


def _verified_bug_report(checker, timeout):
    """Require the current analysis, exact defects and their published report."""
    records, defects, log = _classified_defects(checker, timeout)
    errors = _bug_report_errors(checker.paths, records, defects)
    if errors:
        raise ValueError("\n".join(errors[:10]))
    verify_bug_report(records, checker.paths.bug_report)
    return records, defects, log


class FormalSummaryChecker(BaseFormalChecker):
    """Validates YAML-backed summary data and renders final summary markdown."""

    def __init__(self, dut_name, coi_threshold=90.0, **kwargs):
        super().__init__(dut_name, **kwargs)
        self.coi_threshold = float(coi_threshold)
        if not 0 <= self.coi_threshold <= 100:
            raise ValueError("coi_threshold must be between 0 and 100")

    def do_check(self, timeout=0, **kwargs) -> tuple[bool, object]:
        """Validate summary fields in .formal_records.yaml and render the final summary markdown."""
        records, failure = self._read_records()
        if failure:
            return failure
        if not records or not records.summary:
            return self._fail(
                "❌ summary data missing in .formal_records.yaml",
                suggestion="Fill summary in .formal_records.yaml using ReplaceStringInFile.",
            )

        summary = records.summary
        errors = []
        for key in ("stats_override", "stats", "coverage"):
            if key in summary:
                errors.append(f"Remove summary.{key}. Counts come from avis.log and avis/fanin.rep.")
        for key in ("core_function", "overall_result", "acceptance_conclusion"):
            if not isinstance(summary.get(key), str) or not summary[key].strip():
                errors.append(f"summary.{key} must be nonempty text")
        completeness = summary.get("completeness")
        for key in ("safety", "liveness", "cover"):
            value = completeness.get(key) if isinstance(completeness, dict) else None
            if not isinstance(value, str) or not value.strip():
                errors.append(f"summary.completeness.{key} must be nonempty text")
        assessment = summary.get("coi_assessment")
        notes = assessment.get("unreachable_notes") if isinstance(assessment, dict) else None
        if not isinstance(notes, list) or any(not isinstance(item, str) or not item.strip() for item in notes):
            errors.append("summary.coi_assessment.unreachable_notes must be a list of notes (or [])")
        severe = summary.get("severe_bugs")
        if not isinstance(severe, list):
            errors.append("summary.severe_bugs must be a list of high severity bugs (or [])")
        else:
            expected = {bug.id: bug.property for bug in records.bugs or [] if bug.severity == "HIGH"}
            for index, item in enumerate(severe):
                if not isinstance(item, dict) or any(
                    not isinstance(item.get(key), str) or not item[key].strip()
                    for key in ("bug_id", "bug_type", "desc", "checker_link")
                ):
                    errors.append(f"summary.severe_bugs[{index}] needs bug_id, bug_type, desc and checker_link")
                elif expected.pop(item["bug_id"], None) != item["checker_link"]:
                    errors.append(f"summary.severe_bugs[{index}] must link one HIGH bug to its failing property")
            if expected:
                errors.append("Missing HIGH bug(s) in summary.severe_bugs: " + ", ".join(sorted(expected)[:10]))
        if errors:
            return self._fail(
                "Invalid summary in .formal_records.yaml", "\n".join(errors[:10]),
                "Correct the listed fields using guide_doc/formal_summary.md and rerun Check.",
            )

        if not records.spec or not records.run_results:
            return self._fail("Missing proof results in .formal_records.yaml",
                              suggestion="Complete the proof and COI checks before generating the summary.")
        try:
            records, _, parsed_log = _verified_bug_report(self, timeout)
        except (OSError, ValueError) as error:
            return self._fail("Current proof, analysis and bug report are required for the summary", str(error),
                              "Recheck the proof, environment analysis and defect report for this DUT.")
        try:
            coverage = parse_coverage(self.paths.tests)
        except (OSError, ValueError) as error:
            return self._fail("Invalid or missing avis/fanin.rep", str(error),
                              "Regenerate and check the COI report before generating the summary.")
        if not _meets_coverage(coverage, self.coi_threshold):
            nets = coverage["nets"]
            return self._fail("Insufficient COI in avis/fanin.rep",
                              f"{nets['covered']}/{nets['total']} Nets covered, need >= {self.coi_threshold:g}%",
                              "Recheck coverage and the affected properties before generating the summary.")
        if not generate_summary_doc(records, self.paths.summary, parsed_log=parsed_log, coverage=coverage):
            return self._fail(f"Could not render {os.path.basename(self.paths.summary)}",
                              suggestion="Check summary fields and the report path, then rerun Check.")
        info(f"Auto-generated summary doc: {self.paths.summary}")
        return self._pass("✅ Summary section is complete and rendered.")



# =============================================================================
# Static Bug - Formal Bug Linkage Checker
# =============================================================================

class StaticFormalBugLinkageChecker(BaseFormalChecker):
    """Link a supplied static analysis to the current verified formal defect report."""

    def do_check(self, timeout=0, **kwargs) -> tuple[bool, object]:
        """Validate one complete link for each static finding against current formal evidence."""
        path = Path(self.paths.static_doc)
        try:
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Missing or invalid static analysis file: {path.name}")
            records, _, _ = _verified_bug_report(self, timeout)
            findings = extract_static_bugs(str(path), bug_ids={bug.id for bug in records.bugs or []})
        except (ValueError, OSError) as error:
            return self._fail(f"Cannot verify static links in {path.name}", str(error),
                              "Check the current proof and bug report, then give every <BG-STATIC-*> finding "
                              "one LINK-BUG tag following guide_doc/static_bug_linkage.md.")
        confirmed, false_positive = findings["confirmed"], findings["false_positive"]
        total = len(confirmed) + len(false_positive)
        return True, {
            "message": "Static findings checked against current formal defects",
            "statistics": {
                "Total Static Bugs": total,
                "Confirmed": len(confirmed),
                "False Positives": len(false_positive),
                "No Bug": len(findings["no_bug"]),
                "Confirmation Rate": f"{100 * len(confirmed) / total:.1f}%" if total else "N/A",
                "False Positive Rate": f"{100 * len(false_positive) / total:.1f}%" if total else "N/A",
            },
            "confirmed_bugs": confirmed,
            "false_positive_bugs": false_positive,
            "static_doc": str(path),
        }
