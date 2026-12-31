"""Deterministic structural spec, AST test, and FST deviation guards for incremental UT."""

from __future__ import annotations

import ast
from pathlib import Path
import re

from ..waveforms.query import SignalGroups, WaveQuery, read_waveform_capture
from ..workspace.layout import project_layout
from ..workspace.paths import digest, direct_path, local_path
from ..workspace.specifications import read_spec
from .contracts import DiffReport, ImpactPlan


def _doc_roles_by_path(diff_report: DiffReport) -> dict[str, str]:
    return {d.path: d.doc_role for d in diff_report.doc_diffs}


def _changed_authoritative_docs(diff_report: DiffReport) -> set[str]:
    return {
        d.path for d in diff_report.doc_diffs
        if d.status != "unchanged" and d.doc_role == "authoritative_spec"
    }


def _source_base(source_ref: str) -> str:
    return source_ref.split("#", 1)[0].strip()


def check_contract_guard(workspace: Path, project: str, dut: str, diff_report: DiffReport, impact_plan: ImpactPlan) -> dict:
    """Audit ut_project/docs/spec/ changes against read-only inputs/baseline/docs/spec/."""
    baseline_root = direct_path(local_path(workspace, "inputs/baseline"))
    layout = project_layout(workspace, dut, project)
    design_rel = layout["design_spec"]
    verif_rel = layout.get("verification_spec")

    old_design_path = baseline_root / design_rel
    new_design_path = direct_path(local_path(workspace, f"{project}/{design_rel}"))
    new_design = read_spec(new_design_path, "design", dut)
    old_design = read_spec(old_design_path, "design", dut) if old_design_path.is_file() else {"requirements": []}

    old_reqs = {r["id"]: r for r in (old_design.get("requirements") or []) if isinstance(r, dict) and r.get("id")}
    new_reqs = {r["id"]: r for r in (new_design.get("requirements") or []) if isinstance(r, dict) and r.get("id")}

    changed_auth = _changed_authoritative_docs(diff_report)
    doc_roles = _doc_roles_by_path(diff_report)

    # 1. Unchanged authoritative documents' confirmed requirements must never be deleted or weakened.
    for req_id, old_row in sorted(old_reqs.items()):
        if old_row.get("basis") != "confirmed":
            continue
        old_src = _source_base(str(old_row.get("source") or ""))
        source_changed = old_src in changed_auth
        if req_id not in new_reqs:
            if not source_changed:
                raise ValueError(
                    f"Confirmed requirement {req_id!r} (from unchanged source {old_src!r}) was deleted. "
                    "Only requirements backed by a modified authoritative_spec may be revised or removed."
                )
            continue
        new_row = new_reqs[req_id]
        if not source_changed:
            if new_row.get("basis") != "confirmed" or new_row.get("statement") != old_row.get("statement"):
                raise ValueError(
                    f"Confirmed requirement {req_id!r} (from unchanged source {old_src!r}) was altered or weakened."
                )

    # 2. A verification_supplement document cannot back a confirmed authoritative requirement on its own.
    for req_id, new_row in sorted(new_reqs.items()):
        src = _source_base(str(new_row.get("source") or ""))
        if doc_roles.get(src) == "verification_supplement":
            if new_row.get("basis") == "confirmed" and new_row.get("epistemic", "requirement") == "requirement":
                raise ValueError(
                    f"Requirement {req_id!r} cites verification_supplement {src!r} as a confirmed requirement. "
                    "Supplements may add scenarios/hazards or epistemic='unknown'/'impl-fact-pending', "
                    "not authoritative confirmed obligations."
                )

    added_reqs = sorted(set(new_reqs) - set(old_reqs))
    modified_reqs = sorted(
        r for r in set(old_reqs) & set(new_reqs) if old_reqs[r] != new_reqs[r]
    )

    added_scenarios: list[str] = []
    if verif_rel:
        old_verif_path = baseline_root / verif_rel
        new_verif_path = workspace / project / verif_rel
        if new_verif_path.is_file():
            new_verif = read_spec(new_verif_path, "verification", dut, required=False) or {}
            old_verif = read_spec(old_verif_path, "verification", dut, required=False) or {} if old_verif_path.is_file() else {}
            old_sc = {s["id"] for s in (old_verif.get("scenarios") or []) if isinstance(s, dict) and s.get("id")}
            new_sc = {s["id"] for s in (new_verif.get("scenarios") or []) if isinstance(s, dict) and s.get("id")}
            added_scenarios = sorted(new_sc - old_sc)

    return {
        "added_requirements": added_reqs,
        "modified_requirements": modified_reqs,
        "added_scenarios": added_scenarios,
    }


def _collect_test_functions(project_root: Path, test_dirs: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    """Extract normalized AST dumps for test functions (top-level & class Test* methods) and test helpers."""
    funcs: dict[str, str] = {}
    helpers: dict[str, str] = {}
    for rel_dir in test_dirs:
        tests_root = project_root / rel_dir
        if not tests_root.is_dir():
            continue
        for path in sorted(tests_root.rglob("*.py")):
            if not path.is_file() or path.is_symlink() or "__pycache__" in path.parts:
                continue
            rel = path.relative_to(project_root).as_posix()
            if not path.name.startswith("test_"):
                helpers[f"file:{rel}"] = digest(path)
                continue
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except SyntaxError as error:
                raise ValueError(f"Syntax error in test file {rel}: {error}") from error
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if node.name.startswith("test_"):
                        funcs[f"{rel}::{node.name}"] = ast.dump(node, include_attributes=False)
                    else:
                        helpers[f"{rel}::{node.name}"] = ast.dump(node, include_attributes=False)
                elif isinstance(node, ast.ClassDef):
                    if node.name.startswith("Test"):
                        for sub in node.body:
                            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                                if sub.name.startswith("test_"):
                                    funcs[f"{rel}::{node.name}::{sub.name}"] = ast.dump(sub, include_attributes=False)
                                else:
                                    helpers[f"{rel}::{node.name}::{sub.name}"] = ast.dump(sub, include_attributes=False)
                    else:
                        helpers[f"{rel}::{node.name}"] = ast.dump(node, include_attributes=False)
    return funcs, helpers


def check_test_ast_guard(
    workspace: Path,
    project: str,
    dut: str,
    diff_report: DiffReport,
    impact_plan: ImpactPlan,
) -> dict:
    """Compare baseline vs working test function ASTs (top-level, Test* classes, and test helpers)."""
    baseline_root = direct_path(local_path(workspace, "inputs/baseline"))
    layout = project_layout(workspace, dut, project)
    test_dirs = list(layout.get("tests") or ["tests"])
    old_funcs, old_helpers = _collect_test_functions(baseline_root, test_dirs)
    new_funcs, new_helpers = _collect_test_functions(workspace / project, test_dirs)

    added = sorted(set(new_funcs) - set(old_funcs))
    removed = sorted(set(old_funcs) - set(new_funcs))
    modified = sorted(k for k in set(old_funcs) & set(new_funcs) if old_funcs[k] != new_funcs[k])

    added_helpers = sorted(set(new_helpers) - set(old_helpers))
    removed_helpers = sorted(set(old_helpers) - set(new_helpers))
    modified_helpers = sorted(k for k in set(old_helpers) & set(new_helpers) if old_helpers[k] != new_helpers[k])
    changed_helpers = sorted(set(removed_helpers) | set(modified_helpers))

    baseline_passing_funcs = {node.split("[", 1)[0] for node in diff_report.baseline_passing_nodes}
    changed_passing = sorted((set(removed) | set(modified)) & baseline_passing_funcs)

    if changed_passing:
        if not diff_report.protection_policy.allow_modify_existing_passing_tests:
            raise ValueError(
                f"Existing baseline PASS test(s) were modified or removed without RTL/authoritative-spec changes: "
                f"{changed_passing}. Preserve existing tests and add new test functions instead."
            )
        valid_diff_paths = {
            d.path for d in (*diff_report.rtl_diffs, *diff_report.doc_diffs) if d.status != "unchanged"
        }
        declared_targets = {}
        for intent in impact_plan.planned_test_changes:
            if intent.action in ("modify", "remove"):
                if not (set(intent.linked_diff_paths) & valid_diff_paths) and not diff_report.has_parameter_overrides:
                    raise ValueError(
                        f"impact-plan.json change for {intent.target!r} must cite a real changed path from diff-report.json"
                    )
                declared_targets[intent.target.split("[", 1)[0]] = intent
        undeclared = [
            fn for fn in changed_passing
            if fn not in declared_targets and fn.split("::", 1)[0] not in declared_targets
        ]
        if undeclared:
            raise ValueError(
                f"Modified/removed baseline PASS test(s) not declared in impact-plan.json: {undeclared}"
            )

    if changed_helpers:
        if not diff_report.protection_policy.allow_modify_existing_passing_tests:
            raise ValueError(
                f"Existing test helper file(s)/function(s) were modified or removed without RTL/authoritative-spec changes: "
                f"{changed_helpers}. Add new helper functions/files instead of modifying baseline helpers."
            )
        declared_text = " ".join(
            [*impact_plan.planned_env_changes, *(i.target for i in impact_plan.planned_test_changes)]
        )
        undeclared_helpers = []
        for h in changed_helpers:
            raw = h.removeprefix("file:")
            file_part = raw.split("::", 1)[0]
            if raw not in declared_text and file_part not in declared_text and Path(file_part).name not in declared_text:
                undeclared_helpers.append(h)
        if undeclared_helpers:
            raise ValueError(
                f"Modified/removed test helper(s) not declared in impact-plan.json: {undeclared_helpers}"
            )

    return {
        "added_test_functions": added,
        "modified_test_functions": modified,
        "removed_test_functions": removed,
        "added_test_helpers": added_helpers,
        "modified_test_helpers": modified_helpers,
        "removed_test_helpers": removed_helpers,
    }


_NON_INFRA_TOP_DIRS = frozenset({"dut", "results", "docs", ".ucagent", ".pytest_cache", "__pycache__"})


def _collect_env_files(project_root: Path, layout: dict) -> dict[str, str]:
    """Collect digests of ALL verification-infrastructure Python files outside tests/, docs/, dut/, and results/."""
    files: dict[str, str] = {}
    test_prefixes = [Path(d) for d in (layout.get("tests") or ["tests"])]
    if not project_root.is_dir():
        return files
    for path in sorted(project_root.rglob("*.py")):
        if not path.is_file() or path.is_symlink():
            continue
        rel_path = path.relative_to(project_root)
        if "__pycache__" in rel_path.parts or any(part.startswith(".") for part in rel_path.parts):
            continue
        if rel_path.parts[0] in _NON_INFRA_TOP_DIRS:
            continue
        if any(rel_path.is_relative_to(tp) for tp in test_prefixes):
            continue
        files[rel_path.as_posix()] = digest(path)
    return files


def check_changed_rtl_line_coverage(
    workspace: Path,
    project: str,
    dut: str,
    diff_report: DiffReport,
    full_run: dict,
    *,
    min_pct: float = 80.0,
) -> dict:
    """Enforce native line coverage on newly added/modified RTL lines when RTL changed and coverage was collected."""
    if not diff_report.has_rtl_changes:
        return {
            "applicable": False,
            "reason": "no_rtl_changes",
            "instrumented_lines": 0,
            "hit_lines": 0,
            "coverage_pct": None,
            "min_pct": min_pct,
            "uncovered_lines": [],
        }

    changed_by_path: dict[str, set[int]] = {}
    changed_by_name: dict[str, list[tuple[str, set[int]]]] = {}
    for fd in diff_report.rtl_diffs:
        if fd.status in ("added", "modified") and fd.changed_line_numbers:
            lines_set = set(fd.changed_line_numbers)
            changed_by_path[fd.path] = lines_set
            changed_by_name.setdefault(Path(fd.path).name, []).append((fd.path, lines_set))

    if not changed_by_path:
        return {
            "applicable": False,
            "reason": "no_added_or_modified_lines",
            "instrumented_lines": 0,
            "hit_lines": 0,
            "coverage_pct": None,
            "min_pct": min_pct,
            "uncovered_lines": [],
        }

    try:
        from ..simulation.native_coverage import native_points

        points, _, _ = native_points(workspace, project, dut, full_run)
        line_rows = points.get("line") or []
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        line_rows = []

    if not line_rows:
        return {
            "applicable": False,
            "reason": "line_coverage_not_collected",
            "instrumented_lines": 0,
            "hit_lines": 0,
            "coverage_pct": None,
            "min_pct": min_pct,
            "uncovered_lines": [],
        }

    matched: dict[tuple[str, int], int] = {}
    for row in line_rows:
        src = str(row.get("source") or "").replace("\\", "/")
        ln = int(row.get("line") or 0)
        cnt = int(row.get("count") or 0)
        if not src or ln <= 0:
            continue
        target_rel = None
        for rel, lines_set in changed_by_path.items():
            if src == rel or src.endswith("/" + rel):
                if ln in lines_set:
                    target_rel = rel
                break
        if target_rel is None:
            cands = changed_by_name.get(Path(src).name, [])
            if len(cands) == 1 and ln in cands[0][1]:
                target_rel = cands[0][0]
        if target_rel is not None:
            key = (target_rel, ln)
            matched[key] = max(matched.get(key, 0), cnt)

    total = len(matched)
    hit = sum(1 for c in matched.values() if c > 0)
    uncovered = [{"path": rel, "line": ln} for (rel, ln), c in sorted(matched.items()) if c == 0]
    pct = round(100.0 * hit / total, 4) if total > 0 else None

    if total > 0 and min_pct > 0.0 and (pct is None or pct < min_pct):
        sample = ", ".join(f"{u['path']}:{u['line']}" for u in uncovered[:12])
        raise ValueError(
            f"Changed/added RTL line coverage {pct:.2f}% ({hit}/{total}) is below minimum {min_pct:.1f}%. "
            f"Cover the changed RTL lines before completing (uncovered: {sample})."
        )

    return {
        "applicable": total > 0,
        "instrumented_lines": total,
        "hit_lines": hit,
        "coverage_pct": pct,
        "min_pct": min_pct,
        "uncovered_lines": uncovered[:50],
    }


def check_env_guard(
    workspace: Path,
    project: str,
    dut: str,
    diff_report: DiffReport,
    impact_plan: ImpactPlan,
) -> dict:
    """Audit conftest.py and env/ edits against inputs/baseline and impact-plan.json planned_env_changes."""
    baseline_root = direct_path(local_path(workspace, "inputs/baseline"))
    layout = project_layout(workspace, dut, project)
    old_env = _collect_env_files(baseline_root, layout)
    new_env = _collect_env_files(workspace / project, layout)

    added = sorted(set(new_env) - set(old_env))
    removed = sorted(set(old_env) - set(new_env))
    modified = sorted(k for k in set(old_env) & set(new_env) if old_env[k] != new_env[k])

    if not diff_report.protection_policy.allow_modify_existing_passing_tests:
        if "conftest.py" in modified or "conftest.py" in removed:
            raise ValueError(
                "conftest.py cannot be modified or removed without RTL or authoritative-spec changes "
                "(protects baseline fixtures and scoreboard wiring)."
            )
        if removed:
            raise ValueError(
                f"Existing baseline env file(s) cannot be deleted without RTL or authoritative-spec changes: {removed}"
            )

    changed_existing = sorted(set(modified) | set(removed))
    if changed_existing:
        declared_text = " ".join(impact_plan.planned_env_changes)
        undeclared = [path for path in changed_existing if path not in declared_text and Path(path).name not in declared_text]
        if undeclared:
            raise ValueError(
                f"Modified/removed env file(s) not declared in impact-plan.json planned_env_changes: {undeclared}"
            )

    return {
        "added_env_files": added,
        "modified_env_files": modified,
        "removed_env_files": removed,
    }


def verify_confirmed_requirement(workspace: Path, project: str, dut: str, req_id: str, diff_report: DiffReport) -> dict:
    """Confirm that an RTL-defect requirement exists in design spec with basis=confirmed from an authoritative spec."""
    layout = project_layout(workspace, dut, project)
    spec_rel = layout.get("design_spec")
    if not spec_rel:
        raise ValueError(f"{dut}: missing design_spec path to verify requirement {req_id!r}")
    spec_path = direct_path(local_path(workspace, f"{project}/{spec_rel}"))
    design = read_spec(spec_path, "design", dut)
    requirements = design.get("requirements") or []
    matches = [item for item in requirements if isinstance(item, dict) and item.get("id") == req_id]
    if len(matches) != 1:
        raise ValueError(f"independent_requirement {req_id!r} was not found in {spec_rel}")
    row = matches[0]
    src = _source_base(str(row.get("source") or ""))
    if row.get("basis") != "confirmed" or not src:
        raise ValueError(f"Requirement {req_id!r} in {spec_rel} must have basis='confirmed' and an independent source")
    if _doc_roles_by_path(diff_report).get(src) == "verification_supplement":
        raise ValueError(
            f"Requirement {req_id!r} cites verification_supplement {src!r}; "
            "confirmed_rtl_defect must cite an authoritative_spec requirement (otherwise use spec_ambiguity)."
        )
    return {"id": req_id, "source": row["source"], "statement": row.get("statement", "")}


def _parse_leading_int(text: str) -> int | None:
    token = text.strip().split()[0].rstrip(",;:")
    sv_lit = re.fullmatch(r"\d+'([bBhHdD])([0-9a-fA-F_]+)", token)
    if sv_lit:
        base = {"b": 2, "h": 16, "d": 10}[sv_lit.group(1).lower()]
        return int(sv_lit.group(2).replace("_", ""), base)
    if re.fullmatch(r"0[xX][0-9a-fA-F_]+", token):
        return int(token.replace("_", ""), 16)
    if re.fullmatch(r"0[bB][01_]+", token):
        return int(token.replace("_", ""), 2)
    if re.fullmatch(r"\d+", token):
        return int(token, 10)
    return None


def verify_deviation_waveform(proj_root: Path, waveforms: dict[str, str], deviation) -> dict | None:
    """Cross-check first_deviation signal, tick window, and actual value against the real FST capture."""
    fst_paths = [rel for rel in sorted(waveforms) if rel.endswith(".fst")]
    if not fst_paths:
        return None
    wf_rel = fst_paths[0]
    wf_path = direct_path(local_path(proj_root, wf_rel))

    all_signals: set[str] = set()
    offset = 0
    catalog = None
    while True:
        page = read_waveform_capture(wf_path, WaveQuery(signal_offset=offset, signal_limit=200), cache_metadata=False)
        if catalog is None:
            catalog = page
        names = [item["name"] for item in page.get("signals", []) if isinstance(item, dict) and item.get("name")]
        all_signals.update(names)
        if len(names) < 200 or offset >= 4000:
            break
        offset += len(names)

    sorted_sigs = sorted(all_signals)
    sig = deviation.signal
    if sig in all_signals:
        resolved = sig
    else:
        suffix = "." + sig
        matches = [name for name in sorted_sigs if name.endswith(suffix)]
        if not matches:
            raise ValueError(f"first_deviation.signal {sig!r} does not exist in waveform {wf_rel}")
        resolved = sorted(matches, key=lambda n: (n.count("."), len(n)))[0]

    begin_t, end_t = catalog["begin_time"], catalog["end_time"]
    if not (begin_t <= deviation.tick <= end_t):
        raise ValueError(
            f"first_deviation.tick {deviation.tick} lies outside capture window [{begin_t}, {end_t}] in {wf_rel}"
        )

    other = next((s for s in sorted_sigs if s != resolved), None)
    if other is None:
        return {"waveform": wf_rel, "resolved_signal": resolved, "tick": deviation.tick, "observed_bits": None}

    timeline = read_waveform_capture(
        wf_path,
        WaveQuery(
            begin_time=max(begin_t, deviation.tick - 1),
            end_time=min(end_t + 1, deviation.tick + 2),
            signal_groups=SignalGroups(clocks=[], inputs=[other], outputs=[resolved]),
        ),
        cache_metadata=False,
    )["timeline"]

    observed_bits = None
    for row in timeline:
        if row["time"] <= deviation.tick:
            observed_bits = row["values"].get(resolved)
        else:
            break

    claimed_int = _parse_leading_int(deviation.actual)
    if observed_bits is not None and claimed_int is not None and set(observed_bits) <= {"0", "1"}:
        actual_int = int(observed_bits, 2)
        if actual_int != claimed_int:
            raise ValueError(
                f"first_deviation.actual disagrees with FST {wf_rel} at tick {deviation.tick} on {resolved}: "
                f"claimed {claimed_int}, observed {actual_int} (bits {observed_bits!r})"
            )

    return {
        "waveform": wf_rel,
        "waveform_sha256": waveforms[wf_rel],
        "resolved_signal": resolved,
        "tick": deviation.tick,
        "observed_bits": observed_bits,
    }
