# -*- coding: utf-8 -*-
"""Formal verification tools for the Formal workflow example.
Merges utilities, parsing, execution and stage context.
"""
import ast
import os
import re
import shutil
import subprocess
import tempfile
import yaml
import time
import hashlib
import json
from fractions import Fraction
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Set, Union
import psutil
from pydantic import ValidationError

from ucagent.util.persistence import atomic_json
from ucagent.util.log import str_error, str_info, warning, info
from ucagent.util import diff_ops
from ucagent.util.markdown import ensure_markdown_heading_spacing
from .formal_paths import FormalPaths
from .inputs import formal_inputs, rtl_dependencies
from .models import (
    FormalRecords, CheckPoint, FunctionGroup, FunctionPoint, 
    AnalysisEntry, BugEntry, RunResults, IterationEntry, AnalysisData
)

__all__ = [
    "tool_display_name",
    "log_filename",
    "coverage_report_path",
    "build_formal_command",
    "required_script_commands",
    "parse_avis_log",
    "proof_property_names",
    "valid_sva_body",
    "extract_blackbox_count",
    "parse_coverage",
    "extract_rtl_bug_from_analysis_doc",
    "extract_python_test_functions",
    "run_formal_command_sync",
    "strip_prop_prefix",
    "extract_property_code",
    "extract_property_details",
    "extract_static_bugs",
    "analyze_signal_coverage_usage",
    "run_formal_verification",
    "summarize_execution",
    "backup_if_exists",
    "FormalStageContext",
    # YAML-based utilities
    "get_file_hash",
    "load_records",
    "save_records",
    "get_all_ck_from_records",
    "generate_spec_doc",
    "generate_planning_doc",
    "generate_basic_info_doc",
    "generate_env_analysis_doc",
    "generate_bug_report_doc",
    "generate_summary_doc",
    "get_primary_clock_reset",
    "set_nested_value",
    "append_nested_value",
    "incremental_merge_checker",
    "render_formal_environment",
    "auto_scaffold_analysis_entries",
    "prepare_analysis",
    "auto_scaffold_bug_entries",
    "assertion_links",
    "parse_signal_declaration",
    "whitebox_decl_to_input_decl",
    "build_whitebox_signal_context",
    "build_clock_reset_alias_context",
    "validate_extra_config_against_design",
    "STYLE_PREFIX_MAP",
]

# =============================================================================
# Tool Configuration (FormalMC)
# =============================================================================

def tool_display_name() -> str:
    return "FormalMC (华大九天)"

def log_filename() -> str:
    return "avis.log"

def coverage_report_path(tests_dir: str) -> str:
    return os.path.join(tests_dir, "avis", "fanin.rep")

def build_formal_command(tcl_path: str, exec_dir: str) -> List[str]:
    return ["FormalMC", "-f", tcl_path, "-override", "-work_dir", exec_dir]

def required_script_commands() -> List[str]:
    return ["read_design", "prove", "def_clk", "def_rst"]

# =============================================================================
# Shared Utilities
# =============================================================================

def backup_if_exists(filepath: str) -> None:
    if os.path.exists(filepath): shutil.copy2(filepath, filepath + ".bak")

def strip_prop_prefix(prop_name: str) -> str:
    for prefix in ("A_CK_", "M_CK_", "C_CK_", "CK_", "A_", "M_", "C_"):
        if prop_name.startswith(prefix): return prop_name[len(prefix):]
    return prop_name

def get_file_hash(filepath: str) -> str:
    if not os.path.exists(filepath): return ""
    sha256 = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(4096), b""): sha256.update(chunk)
    return sha256.hexdigest()

# =============================================================================
# Execution & Subprocess
# =============================================================================

def _terminate_process_tree(proc: subprocess.Popen, timeout: int = 5) -> None:
    try:
        parent = psutil.Process(proc.pid)
        children = parent.children(recursive=True)
        for child in children:
            try: child.terminate()
            except psutil.NoSuchProcess: pass
        try: parent.terminate()
        except psutil.NoSuchProcess: pass
        gone, alive = psutil.wait_procs(children + [parent], timeout=timeout)
        for p in alive:
            try: p.kill()
            except psutil.NoSuchProcess: pass
    except psutil.NoSuchProcess: pass
    except Exception:
        try: proc.kill()
        except Exception: pass

def run_formal_command_sync(cmd: List[str], exec_dir: str, timeout: int = 300, on_start=None) -> Tuple[bool, str, str, str]:
    stdout_log, stderr_log = "", ""
    try:
        worker = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=exec_dir)
        if on_start: on_start(worker)
        try: stdout_log, stderr_log = worker.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _terminate_process_tree(worker, timeout=5)
            stdout_log, stderr_log = worker.communicate()
            return False, stdout_log, stderr_log, f"Timeout after {timeout} seconds"
        if worker.returncode != 0: return False, stdout_log, stderr_log, f"Return code {worker.returncode}"
        return True, stdout_log, stderr_log, ""
    except FileNotFoundError: return False, "", "", f"Command '{cmd[0]}' not found"
    except Exception as e: return False, "", "", f"Execution error: {e}"

def update_records_run_results(records: FormalRecords, log_result: dict, log_path: str) -> None:
    stats = {"pass_count": len(log_result.get("pass", [])), "tt_count": len(log_result.get("trivially_true", [])), "fail_count": len(log_result.get("false", [])), "cover_pass_count": len(log_result.get("cover_pass", [])), "cover_fail_count": len(log_result.get("cover_fail", []))}
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    iteration = IterationEntry(timestamp=timestamp, pass_count=stats["pass_count"], fail_count=stats["fail_count"], tt_count=stats["tt_count"], cover_pass=stats["cover_pass_count"], cover_fail=stats["cover_fail_count"])
    if records.run_results:
        records.run_results.timestamp, records.run_results.log_hash, records.run_results.stats = timestamp, get_file_hash(log_path), stats
        records.run_results.failing_properties = log_result.get("false", []) + log_result.get("cover_fail", [])
        records.run_results.tt_properties = log_result.get("trivially_true", [])
        records.run_results.iteration_history.append(iteration)
    else:
        records.run_results = RunResults(timestamp=timestamp, log_hash=get_file_hash(log_path), stats=stats, failing_properties=log_result.get("false", []) + log_result.get("cover_fail", []), tt_properties=log_result.get("trivially_true", []), iteration_history=[iteration])

def valid_sva_body(body):
    """Reject empty or constant placeholders without rejecting genuine comparisons."""
    body = body or ""
    code = re.sub(r"//[^\n]*|/\*.*?\*/", "", body, flags=re.S)
    code = re.sub(r"\s+", "", code)
    return ("[LLM-TODO]" not in body and code.endswith(";") and
            code.rstrip(";()") != "" and not re.fullmatch(r"\(*1'[bB]1\)*;+", code))


def proof_dependencies(paths):
    """Separate source locations for bug reports from data-only proof inputs."""
    main, extra, _ = formal_inputs(paths.workspace, paths.dut)
    if not main:
        raise ValueError(f"Expected {paths.dut}.v or {paths.dut}.sv for formal verification")
    files = {Path(paths.workspace) / name for name in [main, *extra]}
    units = [path for path in files if path.suffix in {".v", ".sv"}]
    units.extend([Path(paths.checker), Path(paths.wrapper)])
    headers, images = rtl_dependencies(paths.rtl_dir, units, exec_dir=paths.tests)
    return files | headers, images


def proof_inputs(paths):
    """Fingerprint the design, headers and generated proof files for evidence reuse."""
    rtl, images = proof_dependencies(paths)
    files = [*sorted(rtl | images), Path(paths.tcl), Path(paths.checker), Path(paths.wrapper)]
    return {file.relative_to(paths.workspace).as_posix(): get_file_hash(file) for file in files}


def run_formal_verification(tcl_path: str, timeout: int = 300, on_start=None, records_path: str = None,
                            *, paths=None, reuse=False, require_existing=False) -> dict:
    """Accept only complete, conclusive evidence for the current generated proof and DUT."""
    exec_dir = os.path.dirname(tcl_path)
    records_path = records_path or os.path.join(os.path.dirname(exec_dir), ".formal_records.yaml")
    log_path = os.path.join(exec_dir, log_filename())
    stdout = stderr = ""

    def failure(reason):
        """Do not expose a partial set of properties as a successful proof."""
        return {"success": False, "error": reason, "log_path": log_path, "parsed_log": None,
                "has_results": False, "stdout": stdout, "stderr": stderr}

    try:
        records_hash = get_file_hash(records_path)
        records = load_records(records_path)
    except (OSError, ValueError) as error:
        return failure(str(error))
    if not records or not records.spec:
        return failure(f"Missing Formal specification in {records_path}")
    paths = paths or FormalPaths(dut=records.dut)
    if records.dut != paths.dut or os.path.abspath(paths.tcl) != os.path.abspath(tcl_path):
        return failure("The Formal script and records must belong to the current DUT")
    receipt = Path(paths.workspace) / ".ucagent/formal_run.json"
    try:
        proof_property_names(records)
        for group in records.spec.function_groups:
            for function in group.functions:
                for ck in function.check_points:
                    if not valid_sva_body(ck.sva_body):
                        return failure(f"Missing or placeholder SVA for {ck.id}")
        inputs = proof_inputs(paths)
        proof_id = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
        previous = json.loads(receipt.read_text(encoding="utf-8")) if (reuse or require_existing) and receipt.is_file() else None
        current = {"inputs": inputs, "log": get_file_hash(log_path), "coverage": get_file_hash(paths.fanin)}
        cached = bool(records.run_results and records.run_results.proof_id == proof_id and current["log"] and current["coverage"] and previous == current
                      and records.run_results.log_hash == current["log"])
        if require_existing and not cached:
            return failure("The current DUT, proof inputs, avis.log and avis/fanin.rep must match a completed run.")
        if not cached:
            receipt.unlink(missing_ok=True)
            # Move previous results aside before invoking FormalMC. A successful
            # exit alone does not guarantee a fresh log or coverage report.
            for name in (log_path, paths.fanin):
                if os.path.isfile(name):
                    os.replace(name, name + ".bak")
            success, stdout, stderr, error = run_formal_command_sync(
                build_formal_command(tcl_path, exec_dir), exec_dir, timeout, on_start)
            if not success:
                return failure(error)
            if not os.path.isfile(log_path):
                return failure("FormalMC did not generate a new avis.log")
            if inputs != proof_inputs(paths):
                return failure("Formal inputs changed during verification. Run Check again.")
        content = Path(log_path).read_text(encoding="utf-8", errors="replace")
        blackboxes = extract_blackbox_count(content)
        if blackboxes:
            return failure(f"Design contains {blackboxes} blackboxes. Check the selected RTL dependencies.")
        parsed = parse_avis_log(log_path, records=records)
        if not cached:
            update_records_run_results(records, parsed, log_path)
            records.run_results.proof_id = proof_id
            save_records(records_path, records, expected_hash=records_hash)
            atomic_json(receipt, {"inputs": inputs, "log": records.run_results.log_hash,
                                  "coverage": get_file_hash(paths.fanin)})
        return {"success": True, "error": None, "log_path": log_path, "parsed_log": parsed,
                "blackbox_count": 0, "has_results": True, "stdout": stdout, "stderr": stderr}
    except (OSError, ValueError) as error:
        return failure(str(error))


def summarize_execution(stdout: str, stderr: str, max_chars: int = 1500) -> str:
    def trunc(txt: str) -> str:
        if not txt or len(txt) <= max_chars: return txt
        return txt[:max_chars//2] + "\n\n... [TRUNCATED] ...\n\n" + txt[-max_chars//2:]
    res = []
    if stderr: res.append(f"--- STDERR ---\n{trunc(stderr)}")
    if stdout and "Return code" not in stdout: res.append(f"--- STDOUT ---\n{trunc(stdout)}")
    return "\n".join(res) if res else "(empty)"

# =============================================================================
# EDA Tool Parsing
# =============================================================================

def extract_blackbox_count(log_content: str) -> int:
    """Reject any positive blackbox count even if an earlier phase reported zero."""
    return max((int(n) for n in re.findall(r"blackboxes\s*:\s*(\d+)", log_content, re.I)), default=0)


def proof_property_names(records: FormalRecords) -> tuple[set[str], set[str]]:
    """Require unambiguous SVA property names and at least one correctness assertion."""
    expected, assumptions, properties = set(), set(), set()
    has_assertion = False
    for ck, style, _ in get_all_ck_from_records(records):
        if not re.fullmatch(r"CK-[a-zA-Z0-9_-]+", ck):
            raise ValueError(f"Invalid CK id '{ck}'. Use CK- followed by letters, numbers, hyphens or underscores.")
        if style.lower() not in STYLE_PREFIX_MAP:
            raise ValueError(f"Invalid style '{style}' for {ck}. Use Comb, Seq, Assume or Cover.")
        prop, label, kind = _ck_to_sv_names(ck, style)
        if prop in properties:
            raise ValueError(f"Duplicate property name '{prop}' for {ck}. Use distinct CK ids after replacing '-' with '_'.")
        properties.add(prop)
        name = f"{records.dut}_wrapper.u_checker.{label}"
        (assumptions if kind == "assume" else expected).add(name)
        has_assertion |= kind == "assert"
    if not has_assertion:
        raise ValueError("Add at least one Comb or Seq assertion to spec.function_groups in .formal_records.yaml.")
    return expected, assumptions


def parse_avis_log(log_path: str, *, records=None) -> Dict[str, list]:
    """Use the final FormalMC table, or its property events when no table was emitted."""
    content = Path(log_path).read_text(encoding="utf-8", errors="replace")
    rows = re.findall(r"^[ \t]*\d+[ \t]+([\w$.]+\.[\w$]+)[ \t]*:[ \t]*(\w+)", content, re.M)
    if not rows:
        rows = re.findall(r"Info-P016:\s*property\s+([\w$.]+)\s+is\s+(\w+)", content, re.I)
    if not rows:
        raise ValueError("No property results in avis.log")
    expected, assumptions = proof_property_names(records) if records else (set(), set())
    result = {"pass": [], "trivially_true": [], "false": [], "cover_pass": [], "cover_fail": []}
    seen = set()
    for name, status in rows:
        if name in assumptions:
            continue
        if records and name not in expected:
            raise ValueError(f"Unexpected property in avis.log: {name}")
        if name in seen:
            raise ValueError(f"Duplicate property in avis.log: {name}")
        seen.add(name)
        label = name.rsplit(".", 1)[-1]
        cover = label.startswith("C_")
        if status.upper() in {"PASS", "TRUE"}:
            key = "cover_pass" if cover else "pass"
        elif status.upper() in {"FAIL", "FALSE"}:
            key = "cover_fail" if cover else "false"
        elif not cover and status.upper() in {"TRIVT", "TRIVIALLY_TRUE"}:
            key = "trivially_true"
        else:
            raise ValueError(f"Inconclusive property in avis.log: {name} ({status})")
        result[key].append(label)
    if expected - seen:
        raise ValueError("Missing property results in avis.log: " + ", ".join(sorted(expected - seen)[:10]))
    return result


def parse_coverage(tests_dir: str) -> dict:
    """Validate each FormalMC metric and use the measured Nets ratio for the COI gate."""
    report = Path(coverage_report_path(tests_dir))
    metrics = {}
    uncovered = []
    for number, line in enumerate(report.read_text(encoding="utf-8").splitlines(), 1):
        if signal := re.match(r"^\s*-\s+(\S+)", line):
            uncovered.append(signal[1])
        header = re.match(r"^\s*(Input|Output|Dff|Net)s?\s*:\s*", line, re.IGNORECASE)
        if not header:
            continue
        key = header[1].lower() + "s"
        where = f"fanin.rep:{number} ({key})"
        if key in metrics:
            raise ValueError(f"{where}: duplicate coverage metric")
        values = re.fullmatch(r"(\d+)\s*/\s*(\d+)\s+(\d+(?:\.\d+)?)\s*%\s*", line[header.end():])
        if not values:
            raise ValueError(f"{where}: expected covered/total percentage%")
        covered, total = int(values[1]), int(values[2])
        if covered > total or (key == "nets" and total == 0):
            raise ValueError(f"{where}: invalid coverage counts {covered}/{total}")
        # Allow rounding at the precision printed by the tool. The rounded
        # display must never raise an actual ratio across the threshold.
        measured = Fraction(100 * covered, total) if total else Fraction(0)
        printed = Fraction(values[3])
        precision = len(values[3].partition(".")[2])
        if printed > 100 or abs(measured - printed) > Fraction(1, 2 * 10**precision):
            raise ValueError(f"{where}: {values[3]}% disagrees with {covered}/{total}")
        metrics[key] = {"covered": covered, "total": total, "pct": float(measured)}
    if "nets" not in metrics:
        raise ValueError("fanin.rep: missing Nets coverage")
    return {**metrics, "uncovered": uncovered, "overall_pct": metrics["nets"]["pct"]}


# =============================================================================
# Document & SV Parsing
# =============================================================================

def extract_rtl_bug_from_analysis_doc(analysis_path: str) -> List[Tuple[str, str]]:
    records = load_records(os.path.join(os.path.dirname(analysis_path), ".formal_records.yaml"))
    if not records or not records.analysis: return []
    res = [(e.id, e.prop_name) for e in records.analysis.fa_entries if e.resolution and e.resolution.upper() == "RTL_BUG"]
    res.sort(key=lambda x: str(x[0])); return res

class _CounterexampleBody:
    """Recognize reachable output observations in the documented pin-level test structure."""

    def __init__(self, outputs):
        self.outputs = outputs
        self.has_assert = False
        self.has_finish = False

    @staticmethod
    def _truth(expr):
        """Evaluate only literal conditions, never run the submitted test."""
        if isinstance(expr, ast.Constant):
            return bool(expr.value)
        if isinstance(expr, (ast.Tuple, ast.List, ast.Set)):
            return bool(expr.elts)
        if isinstance(expr, ast.BoolOp):
            short_circuit = isinstance(expr.op, ast.Or)
            flags = [_CounterexampleBody._truth(item) for item in expr.values]
            if short_circuit in flags:
                return short_circuit
            return None if None in flags else not short_circuit
        if (isinstance(expr, ast.Compare) and len(expr.ops) == 1 and isinstance(expr.left, ast.Constant)
                and isinstance(expr.comparators[0], ast.Constant) and isinstance(expr.ops[0], (ast.Eq, ast.NotEq))):
            return (expr.left.value == expr.comparators[0].value) == isinstance(expr.ops[0], ast.Eq)
        if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
            value = _CounterexampleBody._truth(expr.operand)
            return None if value is None else not value
        return None

    def _pin(self, expr):
        return (isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name)
                and expr.value.id == "dut" and expr.attr in self.outputs)

    def _observes(self, expr, values):
        """Track direct reads, local variables and expressions formed from those reads."""
        if isinstance(expr, ast.Name):
            return expr.id in values
        if isinstance(expr, ast.Attribute):
            return expr.attr == "value" and self._pin(expr.value)
        if isinstance(expr, ast.Subscript):
            return self._pin(expr.value) or self._observes(expr.value, values)
        if isinstance(expr, ast.Call):
            if isinstance(expr.func, ast.Attribute):
                return expr.func.attr == "S" and self._pin(expr.func.value)
            return (isinstance(expr.func, ast.Name) and expr.func.id in {"int", "bool", "abs"}
                    and len(expr.args) == 1 and self._observes(expr.args[0], values))
        if isinstance(expr, ast.IfExp):
            truth = self._truth(expr.test)
            return truth is not None and self._observes(expr.body if truth else expr.orelse, values)
        if isinstance(expr, ast.BoolOp) and self._truth(expr) is not None:
            return False
        if (isinstance(expr, ast.Compare) and len(expr.ops) == 1
                and ast.dump(expr.left) == ast.dump(expr.comparators[0])):
            return False
        if isinstance(expr, (ast.Compare, ast.BinOp, ast.BoolOp, ast.UnaryOp)):
            return any(self._observes(part, values) for part in ast.iter_child_nodes(expr))
        return False

    @staticmethod
    def _finishes(statements):
        """Require a direct cleanup call that cannot be bypassed by a branch in finally."""
        found = False
        for stmt in statements:
            if isinstance(stmt, ast.Expr):
                call = stmt.value
                if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name) and call.func.value.id == "dut"
                        and call.func.attr == "Finish" and not call.args and not call.keywords):
                    found = True
            elif not isinstance(stmt, (ast.Pass, ast.Assign, ast.AnnAssign)):
                return False
        return found

    def inspect(self, statements, values, *, protected=False):
        """Stop at unconditional exits and count assertions only inside the protected test body."""
        for stmt in statements:
            if isinstance(stmt, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                return False
            if isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                observed = self._observes(stmt.value, values)
                for target in targets:
                    if isinstance(target, ast.Name):
                        (values.add if observed else values.discard)(target.id)
            elif isinstance(stmt, ast.Assert):
                if self._truth(stmt.test) is False:
                    return False
                if protected and self._observes(stmt.test, values):
                    self.has_assert = True
            elif isinstance(stmt, (ast.Try, ast.TryStar)):
                # Cleanup in a different try cannot protect an earlier assertion.
                finishes = self._finishes(stmt.finalbody)
                self.has_finish |= finishes
                if not self.inspect(stmt.body, values, protected=protected or finishes):
                    return False
            elif isinstance(stmt, ast.If):
                truth = self._truth(stmt.test)
                if truth is None:
                    branches = []
                    for block in (stmt.body, stmt.orelse):
                        branch = values.copy()
                        if self.inspect(block, branch, protected=protected):
                            branches.append(branch)
                    if not branches:
                        return False
                    values.clear()
                    values.update(set.intersection(*branches))
                elif not self.inspect(stmt.body if truth else stmt.orelse, values,
                                      protected=protected):
                    return False
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                if not self.inspect(stmt.body, values, protected=protected):
                    return False
            elif isinstance(stmt, (ast.For, ast.While)):
                condition = stmt.test if isinstance(stmt, ast.While) else stmt.iter
                if (isinstance(stmt, ast.For) and isinstance(condition, ast.Call)
                        and isinstance(condition.func, ast.Name) and condition.func.id == "range"
                        and 1 <= len(condition.args) <= 3 and not condition.keywords
                        and all(isinstance(arg, ast.Constant) and type(arg.value) is int for arg in condition.args)
                        and not range(*(arg.value for arg in condition.args))):
                    continue
                if self._truth(condition) is not False:
                    self.inspect(stmt.body, values.copy(), protected=protected)
        return True


def extract_python_test_functions(tp: str, *, paths) -> dict:
    """Inspect complete top-level tests without importing or running the submitted Python."""
    _, _, ports = _design_ports(paths)
    outputs = {name for name, decl in ports if decl.startswith(("output ", "inout "))}
    source = Path(tp).read_text(encoding="utf-8")
    tree = ast.parse(source, filename=tp)
    compile(tree, tp, "exec")
    functions = {}
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test_cex_"):
            continue
        if node.name in functions:
            raise ValueError(f"Duplicate counterexample test {node.name} at line {node.lineno}")
        body = _CounterexampleBody(outputs)
        body.inspect(node.body, set())
        functions[node.name] = {"has_assert": body.has_assert, "has_finish": body.has_finish}
    return functions


def extract_static_bugs(sp: str, *, bug_ids) -> dict:
    """Require one complete link per uniquely declared static finding in the current report."""
    content = Path(sp).read_text(encoding="utf-8")
    result = {"confirmed": [], "false_positive": [], "no_bug": []}
    entries = {}
    current = None
    for match in re.finditer(r"<(?:BG-STATIC|LINK-BUG)[^>\n]*(?:>|(?=\n|\Z))", content):
        token = match.group()
        if re.fullmatch(r"<BG-STATIC-[A-Za-z0-9_]+(?:-[A-Za-z0-9_]+)*>", token):
            if token in entries:
                raise ValueError(f"Duplicate static finding {token}")
            current = token
            entries[current] = None
            continue
        if not re.fullmatch(r"<LINK-BUG-(?:\[BG-NA\]|(?:\[BG-FORMAL-[0-9]{3,}\])+)>", token):
            raise ValueError(f"{current or 'No static finding'}: invalid or unresolved tag {token[:100]}")
        if not current:
            raise ValueError(f"Link before any static finding: {token}")
        if entries[current] is not None:
            raise ValueError(f"Multiple LINK-BUG tags for {current}")
        entries[current] = token
        links = re.findall(r"\[([^]]+)\]", token)
        if links == ["BG-NA"]:
            category = "no_bug" if current.endswith("-NO-BUG>") else "false_positive"
        else:
            if current.endswith("-NO-BUG>"):
                raise ValueError(f"{current} requires <LINK-BUG-[BG-NA]>")
            if len(set(links)) != len(links):
                raise ValueError(f"Duplicate link for {current}: {token}")
            missing = set(links) - bug_ids
            if missing:
                raise ValueError(f"{current}: unknown current formal defect(s): {', '.join(sorted(missing)[:10])}")
            category = "confirmed"
        result[category].append((current, token))
    if not entries:
        raise ValueError("Missing <BG-STATIC-*> findings. Record an explicit -NO-BUG finding when applicable.")
    for name, link in entries.items():
        if not link:
            raise ValueError(f"Missing LINK-BUG tag for {name}")
    return result


def extract_property_details(content: str) -> dict:
    details = {}
    if not content: return details
    try:
        for n, b in re.findall(r'property\s+(CK_[A-Za-z0-9_]+)\s*;(.*?)\bendproperty', content, re.DOTALL): details[n] = {'body': b, 'type': None}
        for il, pt, pn in re.findall(r'(\w+)\s*:\s*(assert|assume|cover)\s+property\s*\((CK_[A-Za-z0-9_]+)\)', content):
            if pn in details: details[pn]['type'] = pt
        return details
    except Exception as e: warning(f"Failed to extract property details: {e}"); return {}

def extract_property_code(cc: str, pn: str) -> str:
    """Find the exact CK declaration behind an assertion, assumption or cover label."""
    name = re.sub(r"^[AMC]_(?=CK_)", "", pn)
    match = re.search(rf"\bproperty\s+{re.escape(name)}\s*;.*?\bendproperty\b", cc, re.DOTALL)
    if match is None:
        raise ValueError(f"Missing property {name} for {pn}. Regenerate the checker and rerun the proof.")
    return match.group()


def analyze_signal_coverage_usage(cc: str, unc: List[str]) -> List[str]:
    co = []
    for s in unc[:10]:
        b = re.sub(r'\[.*?\]', '', s).strip().replace("checker_inst.", "")
        if b and not re.search(rf'\bassert\s+property\b.*?{re.escape(b)}', cc, re.DOTALL) and re.search(rf'\bcover\s+property\b.*?{re.escape(b)}', cc, re.DOTALL): co.append(b)
    return [f"⚠️  These signals appear in cover but NOT in any assert:\n" + "\n".join(f"    - {s}" for s in list(dict.fromkeys(co))[:10]) + "\n  Cover properties provide WEAK COI. Write asserts."] if co else []

# =============================================================================
# YAML Records
# =============================================================================

def load_records(rp: str) -> Optional[FormalRecords]:
    """Only a missing file may start a new record. Never discard an invalid document."""
    try:
        data = yaml.safe_load(Path(rp).read_text(encoding="utf-8"))
        return FormalRecords.model_validate(data)
    except FileNotFoundError:
        return None
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark else ""
        raise ValueError(f"Correct the YAML syntax in {rp}{where} before continuing.") from error
    except ValidationError as error:
        detail = error.errors(include_input=False, include_url=False)[0]
        field = ".".join(map(str, detail["loc"])) or "root"
        raise ValueError(f"Correct {field} in {rp}: {detail['msg']}.") from error


def save_records(rp: str, records: Union[FormalRecords, dict], *, expected_hash=None) -> None:
    """Keep the previous records intact if serialization fails or a proof races an edit."""
    path = Path(rp)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = records.model_dump(exclude_none=True) if isinstance(records, FormalRecords) else records
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=f"{path.name}.", delete=False) as stream:
        temp = Path(stream.name)
        try:
            yaml.safe_dump(data, stream, indent=2, allow_unicode=True, sort_keys=False, default_flow_style=False)
            stream.flush()
            if path.exists():
                temp.chmod(path.stat().st_mode & 0o777)
            if expected_hash is not None and get_file_hash(path) != expected_hash:
                raise ValueError(f"{rp} changed during verification. Review your edits and run Check again.")
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def get_all_ck_from_records(records: FormalRecords) -> list:
    items = []
    if records.spec:
        for fg in records.spec.function_groups:
            for fc in fg.functions:
                for ck in fc.check_points: items.append((ck.id, ck.style, ck.description))
    return items

def set_nested_value(data: dict, dotted_path: str, value) -> dict:
    cur = data
    keys = [k for k in dotted_path.split(".") if k]
    if not keys:
        raise ValueError("Empty path")
    for key in keys[:-1]:
        if key not in cur or not isinstance(cur[key], dict):
            cur[key] = {}
        cur = cur[key]
    cur[keys[-1]] = value
    return data

def append_nested_value(data: dict, dotted_path: str, value) -> dict:
    cur = data
    keys = [k for k in dotted_path.split(".") if k]
    if not keys:
        raise ValueError("Empty path")
    for key in keys[:-1]:
        if key not in cur or not isinstance(cur[key], dict):
            cur[key] = {}
        cur = cur[key]
    leaf = cur.get(keys[-1])
    if leaf is None:
        cur[keys[-1]] = [value]
    elif isinstance(leaf, list):
        leaf.append(value)
    else:
        raise ValueError(f"Target at '{dotted_path}' is not a list")
    return data


def parse_signal_declaration(decl: str) -> dict:
    """Parse a simple SV signal declaration and preserve unpacked array suffixes.

    Supported shapes:
    - logic token
    - logic [W-1:0] token
    - logic [W-1:0] token [N-1:0]
    """
    original = decl.rstrip(";").strip()
    if not original:
        raise ValueError("Empty signal declaration")

    base = re.split(r"\s*=\s*", original, maxsplit=1)[0].strip()
    match = re.match(
        r"(?P<prefix>.*?)(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?P<suffix>(?:\s*\[[^\]]+\])*)\s*$",
        base,
    )
    if not match:
        raise ValueError(f"Unsupported signal declaration: {decl}")

    prefix = match.group("prefix").rstrip()
    name = match.group("name")
    suffix = match.group("suffix") or ""
    normalized_decl = " ".join(part for part in [prefix, name] if part).strip() + suffix

    return {
        "declaration": normalized_decl.strip(),
        "name": name,
        "prefix": prefix,
        "unpacked_suffix": suffix,
    }


def whitebox_decl_to_input_decl(decl: str) -> str:
    parsed = parse_signal_declaration(decl)
    body = parsed["declaration"]
    for keyword in ("logic ", "wire ", "reg ", "bit ", "var "):
        if body.startswith(keyword):
            body = body[len(keyword):]
            break
    return f"input {body}"


def build_whitebox_signal_context(decls: Optional[List[str]]) -> List[dict]:
    context = []
    for decl in decls or []:
        parsed = parse_signal_declaration(decl)
        context.append(
            {
                "declaration": parsed["declaration"],
                "name": parsed["name"],
            }
        )
    return context


def build_clock_reset_alias_context(records: FormalRecords) -> dict:
    clock_cfg, reset_cfg = get_primary_clock_reset(records)
    has_clock = bool(clock_cfg.get("signal"))
    has_reset = bool(reset_cfg.get("signal"))
    env_clock = "clk" if has_clock else ""
    env_reset = "rst_n" if has_reset else ""
    actual_clock = str(clock_cfg.get("signal", "")).strip()
    actual_reset = str(reset_cfg.get("signal", "")).strip()
    reset_active_level = str(reset_cfg.get("active_level", "low")).strip().lower() or "low"
    reset_expr = env_reset if reset_active_level == "low" else f"~{env_reset}"
    # With no alias the DUT and the proof environment use the same reset polarity.
    env_reset_high = has_reset and actual_reset == env_reset and reset_active_level == "high"

    aliases = []
    if has_clock and actual_clock != env_clock:
        aliases.append({"name": actual_clock, "declaration": f"logic {actual_clock}", "expr": env_clock})
    if has_reset and actual_reset != env_reset:
        aliases.append({"name": actual_reset, "declaration": f"logic {actual_reset}", "expr": reset_expr})

    return {
        "env_clock": env_clock,
        "env_reset": env_reset,
        "actual_clock": actual_clock,
        "actual_reset": actual_reset,
        "has_clock": has_clock,
        "has_reset": has_reset,
        "clock_edge": clock_cfg.get("edge", "posedge") if has_clock else "",
        "reset_active_level": reset_active_level,
        "reset_value": int(env_reset_high),
        "reset_disable_expr": (env_reset if env_reset_high else f"!{env_reset}") if has_reset else "",
        "aliases": aliases,
    }


def validate_extra_config_against_design(records: FormalRecords, port_info: Optional[List[Tuple[str, str]]] = None) -> List[str]:
    """Check configured control signals against the selected top module's ANSI ports."""
    config = (records.basic_info or {}).get("clock_reset", {})
    if not isinstance(config, dict):
        return ["basic_info.clock_reset must be a mapping."]
    errors = []
    clock = config.get("clock_signal", "")
    reset = config.get("reset_signal", "")
    if not isinstance(clock, str) or not isinstance(reset, str):
        return ["Use DUT input names for clock_signal and reset_signal, or empty strings when absent."]
    clock, reset = clock.strip(), reset.strip()
    count = config.get("clock_count", 0)
    if type(count) is not int or count < 0:
        errors.append("clock_count must be a nonnegative integer.")
    elif bool(count) != bool(clock):
        errors.append("Set clock_signal to the primary clock input when clock_count is positive, otherwise leave it empty.")
    if clock and clock == reset:
        errors.append(f"clock_signal and reset_signal must use different inputs, both name '{clock}'.")
    if port_info is not None:
        ports = dict(port_info)
        for field, signal, alias in (("clock_signal", clock, "clk"), ("reset_signal", reset, "rst_n")):
            if not signal:
                continue
            if not ports.get(signal, "").startswith("input "):
                errors.append(f"{field} '{signal}' must name a top-level input of {records.dut}.")
            if signal != alias and alias in ports:
                errors.append(f"{field} '{signal}' would alias an existing DUT port '{alias}'. Check the control mapping.")
    return errors


def analysis_entry_numbers(entries, prefix):
    """Reject ambiguous or malformed references before assigning new analysis IDs."""
    numbers = set()
    names = set()
    for entry in entries:
        match = re.fullmatch(rf"{prefix}-([0-9]{{3,}})", entry.id)
        if not match or not int(match[1]) or int(match[1]) in numbers or entry.prop_name in names:
            raise ValueError(f".formal_records.yaml analysis.{prefix.lower()}_entries: "
                             f"expected unique {prefix}-NNN IDs and properties, got {entry.id} for {entry.prop_name}")
        numbers.add(int(match[1]))
        names.add(entry.prop_name)
    return numbers


def _review_text(text):
    """Keep the prior finding as context without accepting it for different proof inputs."""
    if text.startswith("[LLM-TODO"):
        return text
    return f"[LLM-TODO] Recheck against the current proof. Previous finding: {text}"


def prepare_analysis(paths: FormalPaths) -> tuple[FormalRecords, bool]:
    """Initialize analysis from a verified current log without running a new proof."""
    records = load_records(paths.records_yaml)
    if not records or not records.run_results or not records.run_results.proof_id:
        raise ValueError(f"Missing proof results in {paths.records_yaml}. Run Check for this DUT first.")
    render_formal_environment(paths, records)
    proof = run_formal_verification(paths.tcl, paths=paths, require_existing=True)
    if not proof["success"]:
        raise ValueError(f"{proof['error']} Run Check and review the current results first.")
    content = Path(paths.checker).read_text(encoding="utf-8")
    return records, auto_scaffold_analysis_entries(records, proof["parsed_log"], content)


def auto_scaffold_analysis_entries(records: FormalRecords, lr: dict, cc: str) -> bool:
    """Append new findings and flag only current findings requiring re-evaluation."""
    if not records.run_results or not records.run_results.proof_id:
        raise ValueError("Run Check to generate proof results before analyzing properties.")
    changed = records.analysis is None
    if changed:
        records.analysis = AnalysisData()
    proof_id = records.run_results.proof_id
    for prefix, entries, labels in (
        ("TT", records.analysis.tt_entries, lr["trivially_true"]),
        ("FA", records.analysis.fa_entries, lr["false"] + lr["cover_fail"]),
    ):
        number = max(analysis_entry_numbers(entries, prefix), default=0)
        existing = {entry.prop_name: entry for entry in entries}
        for label in sorted(labels):
            code = extract_property_code(cc, label)
            entry = existing.get(label)
            if entry is None:
                number += 1
                entry = AnalysisEntry(id=f"{prefix}-{number:03d}", prop_name=label)
                if prefix == "TT":
                    entry.root_cause = entry.action = "[LLM-TODO]"
                else:
                    entry.resolution = "[LLM-TODO]"
                    entry.prop_type = "cover" if label in lr["cover_fail"] else "assert"
                entries.append(entry)
            if entry.proof_id != proof_id or entry.sva_code != code:
                entry.analysis = _review_text(entry.analysis)
                entry.proof_id = proof_id
                entry.sva_code = code
                changed = True
    return changed


def assertion_links(records: FormalRecords) -> dict:
    """Map each assertion label to its declared CK, FC and FG identifiers."""
    links = {}
    if records.spec:
        for group in records.spec.function_groups:
            for function in group.functions:
                for check in function.check_points:
                    _, label, kind = _ck_to_sv_names(check.id, check.style)
                    if kind == "assert":
                        links[label] = (check.id, function.id, group.id)
    return links


def auto_scaffold_bug_entries(records: FormalRecords) -> bool:
    """Append missing confirmed assertions once, preserving existing bug numbers and details."""
    if not records.analysis:
        return False
    links = assertion_links(records)
    bugs = records.bugs or []
    properties = {bug.property: bug for bug in bugs}
    numbers = [int(bug.id.rsplit("-", 1)[1]) for bug in bugs if re.fullmatch(r"BG-FORMAL-[0-9]+", bug.id)]
    number = max(numbers, default=0)
    changed = False
    for entry in records.analysis.fa_entries:
        if (entry.resolution or "").upper() != "RTL_BUG":
            continue
        if entry.prop_name in properties:
            bug = properties[entry.prop_name]
            if bug.proof_id != entry.proof_id:
                bug.description = _review_text(bug.description)
                bug.proof_id = entry.proof_id
                changed = True
            continue
        if entry.prop_name not in links:
            raise ValueError(f"Expected an assertion from spec for RTL_BUG {entry.prop_name}")
        number += 1
        bugs.append(BugEntry(id=f"BG-FORMAL-{number:03d}", property=entry.prop_name,
                             proof_id=entry.proof_id, ck_id=links[entry.prop_name][0]))
        properties[entry.prop_name] = bugs[-1]
        changed = True
    if changed:
        records.bugs = bugs
    return changed


import jinja2

def _indent_string(s: str, width: int, first: bool = False) -> str:
    lines = s.split('\n')
    res = []
    for i, line in enumerate(lines):
        if i == 0 and not first:
            res.append(line)
        else:
            res.append(' ' * width + line)
    return '\n'.join(res)

# =============================================================================
# YAML → Markdown
# =============================================================================

STYLE_PREFIX_MAP = {"assume": "M_CK_", "comb": "A_CK_", "seq": "A_CK_", "cover": "C_CK_"}

def _render_document(template_name: str, context: dict) -> str:
    """Render the same canonical content for writing and later report verification."""
    template = Path(__file__).parent / "templates" / (template_name + ".j2")
    env = jinja2.Environment(keep_trailing_newline=True)
    env.filters["indent"] = _indent_string
    rendered = env.from_string(template.read_text(encoding="utf-8")).render(**context)
    if template_name.endswith(".md"):
        rendered = ensure_markdown_heading_spacing(rendered)
    if not rendered.strip():
        raise ValueError(f"Empty document from {template_name}")
    return rendered


def _render_to_file(template_name: str, context: dict, output_path: str) -> bool:
    """Report success only after writing a nonempty document from this invocation."""
    try:
        Path(output_path).write_text(_render_document(template_name, context), encoding="utf-8")
        return True
    except (OSError, ValueError, jinja2.TemplateError) as error:
        warning(f"Failed to render {template_name}: {error}")
        return False


def generate_spec_doc(records: FormalRecords, op: str) -> bool:
    """Render the current validated function groups and report publication success."""
    context = {
        "DUT": records.dut,
        "function_groups": records.spec.function_groups if records.spec else []
    }
    return _render_to_file("functions_and_checks.md", context, op)

def generate_planning_doc(records: FormalRecords, op: str) -> bool:
    context = {
        "DUT": records.dut,
        "planning": records.planning or {},
    }
    return _render_to_file("verification_needs_and_plan.md", context, op)

def generate_basic_info_doc(records: FormalRecords, op: str) -> bool:
    """Render the current DUT description and report publication success."""
    context = {
        "DUT": records.dut,
        "basic_info": records.basic_info or {},
    }
    return _render_to_file("basic_info.md", context, op)

def generate_env_analysis_doc(records: FormalRecords, lp: dict, op: str) -> bool:
    summary_items = [
        ("Assert Pass", len(lp.get("pass", []))),
        ("Assert TRIVIALLY_TRUE", len(lp.get("trivially_true", []))),
        ("Assert Fail", len(lp.get("false", []))),
        ("Cover Pass", len(lp.get("cover_pass", []))),
        ("Cover Fail", len(lp.get("cover_fail", [])))
    ]
    a = records.analysis
    context = {
        "DUT": records.dut,
        "summary_items": summary_items,
        "tt_entries": a.tt_entries if a else [],
        "fa_entries": a.fa_entries if a else []
    }
    return _render_to_file("env_analysis.md", context, op)

def verify_bug_report(records: FormalRecords, path: str) -> None:
    """Verify the published report is exactly the one derived from current findings."""
    if not records.bugs:
        if os.path.lexists(path):
            raise ValueError(f"No current RTL_BUG. Move the old {path} out of the output directory.")
        return
    expected = _render_document("bug_report.md", {"DUT": records.dut, "bugs": records.bugs})
    if not Path(path).is_file() or Path(path).read_text(encoding="utf-8") != expected:
        raise ValueError(f"Missing or outdated {path}. Recheck the bug report before continuing.")


def generate_bug_report_doc(records: FormalRecords, op: str) -> bool:
    """Publish a new report and return whether this rendering succeeded."""
    context = {
        "DUT": records.dut,
        "bugs": records.bugs or []
    }
    return _render_to_file("bug_report.md", context, op)

def generate_summary_doc(records: FormalRecords, op: str, *, parsed_log: dict, coverage: dict) -> bool:
    """Publish measured counts from the current proof and the matching COI report."""
    stats = {
        "assume_total": 0, "sva_total": 0, "cover_total": 0,
        "assert_pass": len(parsed_log["pass"]),
        "assert_fail": len(parsed_log["false"]),
        "assert_tt": len(parsed_log["trivially_true"]),
        "cover_pass": len(parsed_log["cover_pass"]),
    }
    for _, style, _ in get_all_ck_from_records(records):
        key = {"assume": "assume_total", "cover": "cover_total"}.get(style.lower(), "sva_total")
        stats[key] += 1
    measured = {}
    for key in ("nets", "dffs"):
        if key in coverage:
            metric = coverage[key]
            measured[key] = {**metric, "uncovered": metric["total"] - metric["covered"]}
    summary = {**records.summary, "stats": stats, "coverage": measured}
    return _render_to_file("formal_summary.md", {"DUT": records.dut, "summary": summary}, op)


def get_primary_clock_reset(records: FormalRecords) -> tuple[dict, dict]:
    basic_info = records.basic_info or {}
    clock_reset = basic_info.get("clock_reset", {}) if isinstance(basic_info, dict) else {}
    clock_port = str(clock_reset.get("clock_signal", "") or "").strip()
    reset_port = str(clock_reset.get("reset_signal", "") or "").strip()

    reset_type = str(clock_reset.get("reset_type", "") or "").strip()
    active_level = "low" if reset_port.lower().endswith("_n") else "high"
    if "低" in reset_type or re.search(r"\bactive[ _-]+low\b", reset_type, re.I):
        active_level = "low"
    elif "高" in reset_type or re.search(r"\bactive[ _-]+high\b", reset_type, re.I):
        active_level = "high"

    style = ""
    if "同步" in reset_type:
        style = "sync"
    elif "异步" in reset_type:
        style = "async"

    clock = {"signal": clock_port, "edge": "posedge", "period": 10} if clock_port else {}
    reset = {"signal": reset_port, "active_level": active_level, "style": style, "init_cycles": 1} if reset_port else {}
    return clock, reset

# =============================================================================
# YAML → SV Merging
# =============================================================================

def _ck_to_sv_names(ck_id: str, style: str) -> tuple:
    pn = ck_id.replace("-", "_")
    p = STYLE_PREFIX_MAP.get(style.lower(), "A_CK_")
    l = p + (pn[3:] if pn.startswith("CK_") else pn)
    k = {"assume": "assume", "cover": "cover"}.get(style.lower(), "assert")
    return pn, l, k

def update_records_sva_body(records: FormalRecords, im: dict) -> bool:
    c = False
    if not records.spec: return False
    for fg in records.spec.function_groups:
        for fc in fg.functions:
            for ck in fc.check_points:
                n = ck.id.replace("-", "_")
                if n in im:
                    b = im[n]["body"].strip()
                    if ck.sva_body != b: ck.sva_body = b; c = True
    return c

def incremental_merge_checker(records: FormalRecords, sv_path: str, port_info: Optional[List[Tuple[str, str]]] = None, mode: str = "full") -> str:
    """Write the complete checker or append missing properties, returning the resulting SV source."""
    # 1. Prepare common data
    check_points_data = []
    if records.spec:
        for fg in records.spec.function_groups:
            for fc in fg.functions:
                for ck in fc.check_points:
                    pn, l, k = _ck_to_sv_names(ck.id, ck.style)
                    check_points_data.append({
                        "id": ck.id,
                        "prop_name": pn,
                        "label": l,
                        "kind": k,
                        "style": ck.style,
                        "description": ck.description,
                        "sva_body": ck.sva_body if ck.sva_body else "    1'b1; // [LLM-TODO] Fill SVA body",
                    })

    cr_ctx = build_clock_reset_alias_context(records)
    clock_signal = cr_ctx["env_clock"]
    reset_signal = cr_ctx["env_reset"]
    actual_clock = cr_ctx["actual_clock"]
    actual_reset = cr_ctx["actual_reset"]

    # 2. Case: Full Rendering (Stages 3-5)
    if mode == "full" or not os.path.exists(sv_path):
        hp = []
        if cr_ctx["has_clock"]:
            hp.append(f"input {clock_signal}")
        if cr_ctx["has_reset"]:
            hp.append(f"input {reset_signal}")
        if port_info:
            for n, pd in port_info:
                if n not in {clock_signal, reset_signal, actual_clock, actual_reset}:
                    hp.append(re.sub(r"^(input|output|inout)\s+", "input ", pd.strip()))
        whitebox_context = build_whitebox_signal_context(records.spec.whitebox_signals if records.spec else None)
        if whitebox_context:
            hp.extend(whitebox_decl_to_input_decl(sig["declaration"]) for sig in whitebox_context)

        context = {
            "DUT": records.dut,
            "header_ports": hp,
            "has_clock": cr_ctx["has_clock"],
            "has_reset": cr_ctx["has_reset"],
            "check_points": check_points_data,
            "parameter_items": list((records.spec.parameters or {}).items()) if records.spec and records.spec.parameters else [],
            "whitebox_signals": whitebox_context,
            "extra_config": records.extra_config,
            "clock_signal": clock_signal,
            "clock_edge": cr_ctx["clock_edge"],
            "reset_signal": reset_signal,
            "reset_disable_expr": cr_ctx["reset_disable_expr"],
            "clock_reset_aliases": cr_ctx["aliases"],
        }
        if not _render_to_file("tests/checker.sv", context, sv_path):
            raise ValueError(f"Could not render {sv_path}")
        with open(sv_path, 'r', encoding='utf-8') as f: return f.read()

    # 3. Case: Append Mode (Stages 6-7)
    with open(sv_path, 'r', encoding='utf-8') as f: 
        sc = f.read()

    # Identify existing properties to avoid duplication
    exi = set(re.findall(r'property\s+([A-Za-z0-9_]+)\s*;', sc))

    new_nbs = []
    for ck in check_points_data:
        if ck["prop_name"] not in exi:
            snippet = f"\n  // {ck['description']}\n" \
                      f"  // Style: {ck['style']}  [AUTO-ADDED]\n" \
                      f"  property {ck['prop_name']};\n" \
                      f"{_indent_string(ck['sva_body'], 4, first=True)}\n" \
                      f"  endproperty\n" \
                      f"  {ck['label']}: {ck['kind']} property ({ck['prop_name']});\n"
            new_nbs.append(snippet)

    if new_nbs:
        # Insert before the last endmodule
        if "endmodule" in sc:
            parts = sc.rsplit("endmodule", 1)
            sc = parts[0] + "\n" + "\n".join(new_nbs) + "\nendmodule" + parts[1]
            with open(sv_path, 'w', encoding='utf-8') as f: 
                f.write(sc)
            info(f"Append mode: Added {len(new_nbs)} new properties to {sv_path}")
        else:
            warning(f"Could not find 'endmodule' in {sv_path}, skipping append.")

    return sc


def _design_ports(paths: FormalPaths):
    """Read exact port names and directions from the same selected module used for verification."""
    main, extra, _ = formal_inputs(paths.workspace, paths.dut)
    if not main:
        raise ValueError(f"Cannot find the module header for {paths.dut}. Provide {paths.dut}.v or {paths.dut}.sv.")
    text = (Path(paths.workspace) / main).read_text(encoding="utf-8")
    text = re.sub(r"//[^\n]*|/\*.*?\*/", " ", text, flags=re.S)
    header = re.search(rf"\bmodule\s+{re.escape(paths.dut)}\s*(?:#\s*\(.*?\)\s*)?\((.*?)\)\s*;", text, re.S)
    if not header:
        raise ValueError(f"Cannot find the module header for {paths.dut} in {main}")
    # Commas inside dimensions or function calls do not separate ports.
    ports, prefix, depth, start = [], "", 0, 0
    raw = header[1].strip()
    for index, char in enumerate(raw + "," if raw else ""):
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "," and depth == 0:
            decl = " ".join(raw[start:index].split())
            start = index + 1
            port = parse_signal_declaration(decl)
            if re.match(r"^(input|output|inout)\b", port["prefix"]):
                prefix = port["prefix"]
            elif port["prefix"] or not prefix:
                raise ValueError(f"Expected ANSI port declaration in {main}: {decl}")
            ports.append((port["name"], f"{prefix} {port['name']}{port['unpacked_suffix']}"))
    if depth:
        raise ValueError(f"Unbalanced port declaration in {main}")
    return main, extra, ports


def render_formal_environment(paths: FormalPaths, records: FormalRecords, mode: str = "full") -> None:
    """Render the checker, wrapper and TCL from the same records for stages and the optional Skill."""
    if not records or records.dut != paths.dut:
        raise ValueError(f"Expected records for {paths.dut} in {paths.records_yaml}")
    main, extra, ports = _design_ports(paths)
    mismatches = validate_extra_config_against_design(records, ports)
    if mismatches:
        raise ValueError(f"Check basic_info.clock_reset in {paths.records_yaml}: " + " ".join(mismatches))

    cr = build_clock_reset_alias_context(records)
    os.makedirs(paths.tests, exist_ok=True)
    incremental_merge_checker(records, paths.checker, port_info=ports, mode=mode)
    if mode == 'full' or not os.path.exists(paths.wrapper):
        controls = {cr[key] for key in ('env_clock', 'env_reset', 'actual_clock', 'actual_reset')}
        whitebox = build_whitebox_signal_context(records.spec.whitebox_signals if records.spec else None)
        internal, connections = [], []
        for key in ('clock', 'reset'):
            if cr['has_' + key]:
                connections.append(cr['env_' + key])
        for name, declaration in ports:
            if name not in controls:
                signal = re.sub(r'^(input|output|inout)\s+', '', declaration)
                internal.append(signal if re.match(r'^(logic|wire|reg)\b', signal) else 'logic ' + signal)
                connections.append(name)
        connections.extend(signal['name'] for signal in whitebox)
        context = {
            'DUT': paths.dut, 'internal_decls': internal,
            'dut_connections': [f'.{name}({name})' for name, _ in ports],
            'checker_connections': [f'.{name}({name})' for name in connections],
            'parameter_items': list((records.spec.parameters or {}).items()) if records.spec else [],
            'whitebox_signals': whitebox, 'clock_signal': cr['env_clock'], 'reset_signal': cr['env_reset'],
            'has_clock': cr['has_clock'], 'has_reset': cr['has_reset'], 'clock_reset_aliases': cr['aliases'],
        }
        if not _render_to_file('tests/wrapper.sv', context, paths.wrapper):
            raise ValueError(f'Could not render {paths.wrapper}')
    if mode == 'full' or not os.path.exists(paths.tcl):
        files = []
        for name in [*extra, main]:
            if Path(name).suffix in {".v", ".sv"}:
                relative = os.path.relpath(Path(paths.workspace) / name, paths.tests)
                # Each filename is one quoted Tcl word, even with spaces and substitutions.
                files.append(re.sub(r'([\\$\[\]"])', r'\\\1', relative))
        context = {'DUT': paths.dut, 'extra_config': records.extra_config,
                   'has_clock': cr['has_clock'], 'has_reset': cr['has_reset'],
                   'reset_value': cr['reset_value'], 'rtl_files': files}
        if not _render_to_file('tests/formal.tcl', context, paths.tcl):
            raise ValueError(f'Could not render {paths.tcl}')




# =============================================================================
# Stage Context
# =============================================================================

class FormalStageContext:
    """Caches parsed verification data and shares it across checkers."""
    _SMANAGER_KEY = "_formal_stage_context"
    def __init__(self, workspace: str = None):
        self._checker_cache = {}
        self._workspace = workspace

    @classmethod
    def get_or_create(cls, ci, *_args):
        ws = getattr(ci, 'workspace', None)
        if getattr(ci, 'stage_manager', None):
            try:
                ctx = ci.smanager_get_value(cls._SMANAGER_KEY)
                if ctx:
                    if ws and ctx._workspace is None: ctx._workspace = ws
                    return ctx
            except (RuntimeError, AttributeError): pass
        ctx = cls(workspace=ws)
        if getattr(ci, 'stage_manager', None):
            try: ci.smanager_set_value(cls._SMANAGER_KEY, ctx)
            except (RuntimeError, AttributeError): pass
        return ctx

    def _is_stale(self, p: str) -> bool:
        if not self._workspace or not os.path.exists(p): return True
        try: return os.path.relpath(p, self._workspace) in set(diff_ops.get_dirty_files(self._workspace))
        except Exception: return True

    def get_checker_content(self, cp: str) -> str:
        if cp not in self._checker_cache or self._is_stale(cp):
            c = ""
            if os.path.exists(cp):
                with open(cp, 'r', encoding='utf-8', errors='ignore') as f: c = f.read()
            self._checker_cache[cp] = c
        return self._checker_cache[cp]

    def invalidate(self, p: str = None):
        if p is None: self._checker_cache.clear()
        else: self._checker_cache.pop(p, None)

    def get_rtl_bug_properties(self, ap: str) -> list:
        try: return [p for _, p in extract_rtl_bug_from_analysis_doc(ap)]
        except Exception: return []
