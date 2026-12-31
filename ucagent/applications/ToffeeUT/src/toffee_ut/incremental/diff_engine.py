"""Deterministic RTL, specification, and port-signature diff engine for ToffeeUT."""

from __future__ import annotations

import difflib
import json
from pathlib import Path
import re
import yaml

from ..workspace.launch_inputs import DOCUMENT_SUFFIXES, RTL_SUFFIXES
from ..workspace.paths import digest, direct_path, local_path
from .contracts import DiffHunk, DiffReport, DocDiff, DocumentRole, FileDiff, PortSignatureDiff, ProtectionPolicy

EXTRA_SPEC_PATH = "inputs/extra_spec.md"
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_doc_role(path: Path) -> DocumentRole:
    """Read optional YAML frontmatter doc_role; defaults to authoritative_spec for full compatibility."""
    if not path.is_file() or path.suffix.lower() not in {".md", ".txt", ".rst"}:
        return "authoritative_spec"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "authoritative_spec"
    if not text.startswith("---"):
        return "authoritative_spec"
    parts = text.split("---", 2)
    if len(parts) < 3:
        return "authoritative_spec"
    try:
        meta = yaml.safe_load(parts[1])
    except yaml.YAMLError:
        return "authoritative_spec"
    if isinstance(meta, dict) and meta.get("doc_role") == "verification_supplement":
        return "verification_supplement"
    return "authoritative_spec"


def _compute_text_diff(rel: str, old_path: Path | None, new_path: Path | None) -> FileDiff:
    old_sha = digest(old_path) if old_path and old_path.is_file() else None
    new_sha = digest(new_path) if new_path and new_path.is_file() else None
    if old_sha is None and new_sha is None:
        return FileDiff(path=rel, status="unchanged")
    if old_sha is None:
        new_lines = new_path.read_text(encoding="utf-8", errors="replace").splitlines()
        excerpt = "\n".join(f"+{line}" for line in new_lines[:40])[:2200]
        return FileDiff(
            path=rel,
            status="added",
            current_sha256=new_sha,
            added_lines=len(new_lines),
            hunks=[DiffHunk(old_start=0, old_count=0, new_start=1, new_count=len(new_lines))] if new_lines else [],
            changed_line_numbers=list(range(1, len(new_lines) + 1)),
            excerpt=excerpt,
        )
    if new_sha is None:
        old_lines = old_path.read_text(encoding="utf-8", errors="replace").splitlines()
        excerpt = "\n".join(f"-{line}" for line in old_lines[:40])[:2200]
        return FileDiff(
            path=rel,
            status="removed",
            baseline_sha256=old_sha,
            removed_lines=len(old_lines),
            hunks=[DiffHunk(old_start=1, old_count=len(old_lines), new_start=0, new_count=0)] if old_lines else [],
            excerpt=excerpt,
        )
    if old_sha == new_sha:
        return FileDiff(path=rel, status="unchanged", baseline_sha256=old_sha, current_sha256=new_sha)

    old_lines = old_path.read_text(encoding="utf-8", errors="replace").splitlines()
    new_lines = new_path.read_text(encoding="utf-8", errors="replace").splitlines()
    changed_line_numbers: list[int] = []
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines)
    for tag, _, _, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            changed_line_numbers.extend(range(j1 + 1, j2 + 1))

    udiff = list(difflib.unified_diff(old_lines, new_lines, fromfile=f"baseline/{rel}", tofile=f"current/{rel}", lineterm=""))
    hunks: list[DiffHunk] = []
    added = 0
    removed = 0
    for line in udiff:
        m = _HUNK_RE.match(line)
        if m:
            hunks.append(DiffHunk(
                old_start=int(m.group(1)),
                old_count=int(m.group(2)) if m.group(2) is not None else 1,
                new_start=int(m.group(3)),
                new_count=int(m.group(4)) if m.group(4) is not None else 1,
            ))
        elif line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return FileDiff(
        path=rel,
        status="modified",
        baseline_sha256=old_sha,
        current_sha256=new_sha,
        added_lines=added,
        removed_lines=removed,
        hunks=hunks,
        changed_line_numbers=changed_line_numbers,
        excerpt="\n".join(udiff[:80])[:2200],
    )


def _order_rtl_files_with_filelist(files: list[Path]) -> list[Path]:
    """Honor filelist.txt ordering when present alongside RTL sources."""
    by_resolved = {p.resolve(): p for p in files if p.is_file()}
    if not by_resolved:
        return []
    parents = sorted({p.parent for p in by_resolved.values()})
    ordered: list[Path] = []
    seen: set[Path] = set()
    for parent in parents:
        fl = parent / "filelist.txt"
        if not fl.is_file():
            continue
        for raw in fl.read_text(encoding="utf-8", errors="replace").splitlines():
            token = raw.split("//", 1)[0].split("#", 1)[0].strip()
            if not token or token.startswith(("-", "+")):
                continue
            cand = (parent / token).resolve()
            if cand in by_resolved and cand not in seen:
                ordered.append(by_resolved[cand])
                seen.add(cand)
    for res, orig in sorted(by_resolved.items(), key=lambda kv: str(kv[0])):
        if res not in seen:
            ordered.append(orig)
            seen.add(res)
    return ordered


def _extract_module_signatures(
    files: list[Path],
    *,
    include_dirs: list[Path] | None = None,
    rtl_defines: list[str] | None = None,
) -> dict[str, tuple[dict[str, str], dict[str, str]]]:
    """Use pyslang (with include_dirs, rtl_defines, and filelist ordering) to extract module signatures."""
    try:
        import pyslang as sv
    except ImportError:
        return {}
    ordered = _order_rtl_files_with_filelist(files)
    if not ordered:
        return {}

    bag = sv.Bag()
    pp_opts = sv.PreprocessorOptions()
    if rtl_defines:
        pp_opts.predefines = list(rtl_defines)
    bag.preprocessorOptions = pp_opts

    sm = sv.SourceManager()
    inc_dirs: list[Path] = []
    for p in ordered:
        if p.parent not in inc_dirs:
            inc_dirs.append(p.parent)
    for d in include_dirs or ():
        if d.is_dir() and d not in inc_dirs:
            inc_dirs.append(d)
    for d in inc_dirs:
        try:
            sm.addUserDirectories(str(d))
        except Exception:
            pass

    comp = sv.Compilation(bag)
    for path in ordered:
        if path.is_file() and path.suffix.lower() in {".v", ".sv"}:
            try:
                comp.addSyntaxTree(sv.SyntaxTree.fromFile(str(path), sm, bag))
            except Exception:
                continue
    sigs: dict[str, tuple[dict[str, str], dict[str, str]]] = {}
    for top in comp.getRoot().topInstances:
        mod = top.body.definition.name
        ports = {}
        for p in top.body.portList:
            if isinstance(p, sv.PortSymbol) and p.name:
                ports[p.name] = f"{p.direction}:{p.type.bitWidth}"
        params = {
            p.name: str(p.value)
            for p in top.body.parameters
            if not getattr(p, "isLocalParam", False)
        }
        sigs[mod] = (ports, params)
    return sigs


def _compute_interface_diffs(
    old_rtl: list[Path],
    new_rtl: list[Path],
    *,
    old_include_dirs: list[Path] | None = None,
    new_include_dirs: list[Path] | None = None,
    old_defines: list[str] | None = None,
    new_defines: list[str] | None = None,
) -> list[PortSignatureDiff]:
    old_sigs = _extract_module_signatures(old_rtl, include_dirs=old_include_dirs, rtl_defines=old_defines)
    new_sigs = _extract_module_signatures(new_rtl, include_dirs=new_include_dirs, rtl_defines=new_defines)
    diffs: list[PortSignatureDiff] = []
    for mod in sorted(set(old_sigs) | set(new_sigs)):
        old_ports, old_params = old_sigs.get(mod, ({}, {}))
        new_ports, new_params = new_sigs.get(mod, ({}, {}))
        added_ports = sorted(set(new_ports) - set(old_ports))
        removed_ports = sorted(set(old_ports) - set(new_ports))
        changed_ports = sorted(p for p in set(old_ports) & set(new_ports) if old_ports[p] != new_ports[p])
        changed_params = sorted(
            p for p in set(old_params) | set(new_params) if old_params.get(p) != new_params.get(p)
        )
        changed = bool(added_ports or removed_ports or changed_ports or changed_params)
        if changed:
            diffs.append(PortSignatureDiff(
                module=mod,
                added_ports=added_ports,
                removed_ports=removed_ports,
                changed_ports=changed_ports,
                changed_parameters=changed_params,
                interface_changed=True,
            ))
    return diffs


def _extract_coverage_pct(delivery_data: dict) -> tuple[float | None, float | None]:
    line_pct = None
    func_pct = None
    native = delivery_data.get("native_coverage")
    if isinstance(native, dict):
        line_block = native.get("line")
        if isinstance(line_block, dict):
            val = line_block.get("coverage")
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                line_pct = float(val)
        if line_pct is None:
            for key in ("line_rate", "line_pct", "percent", "coverage_pct"):
                val = native.get(key)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    line_pct = float(val)
                    break
        if line_pct is None and isinstance(native.get("summary"), dict):
            for key in ("coverage", "line_rate", "line_pct", "percent"):
                val = native["summary"].get(key)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    line_pct = float(val)
                    break
    func = delivery_data.get("functional_coverage")
    if isinstance(func, dict):
        for key in ("coverage", "rate", "percent", "coverage_pct"):
            val = func.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                func_pct = float(val)
                break
    return line_pct, func_pct


def load_baseline_metadata(baseline_root: Path, dut: str) -> dict:
    """Read baseline run metadata from any accepted ToffeeUT project (cross-evidence, delivery-summary, or run state)."""
    line_pct, func_pct = None, None
    delivery = baseline_root / "docs/delivery-summary.json"
    delivery_data = json.loads(delivery.read_bytes()) if delivery.is_file() else None
    if isinstance(delivery_data, dict):
        line_pct, func_pct = _extract_coverage_pct(delivery_data)
    inc_prev = baseline_root / "docs/incremental-result.json"
    if (line_pct is None or func_pct is None) and inc_prev.is_file():
        prev_data = json.loads(inc_prev.read_bytes())
        cov_prev = ((prev_data.get("delta_summary") or {}).get("coverage_delta") or {}) if isinstance(prev_data, dict) else {}
        if line_pct is None and isinstance(cov_prev.get("current_line_coverage_pct"), (int, float)):
            line_pct = float(cov_prev["current_line_coverage_pct"])
        if func_pct is None and isinstance(cov_prev.get("current_functional_coverage_pct"), (int, float)):
            func_pct = float(cov_prev["current_functional_coverage_pct"])

    baseline_sim = None
    if isinstance(delivery_data, dict):
        prov = delivery_data.get("provenance")
        if isinstance(prov, dict) and isinstance(prov.get("simulator"), str):
            baseline_sim = prov["simulator"]
    if baseline_sim is None and (baseline_root / "results").is_dir():
        for rec_p in sorted((baseline_root / "results").glob("build-*/receipt.json")):
            try:
                rec = json.loads(rec_p.read_bytes())
                sim = (rec.get("options") or {}).get("simulator")
                if isinstance(sim, str) and sim:
                    baseline_sim = sim
                    break
            except (OSError, ValueError):
                pass

    cross_ev = baseline_root / "docs/cross-evidence.json"
    if cross_ev.is_file():
        data = json.loads(cross_ev.read_bytes())
        build_info = data.get("build")
        if isinstance(build_info, dict) and isinstance(build_info.get("simulator"), str):
            baseline_sim = build_info["simulator"]
        return {
            "run": data.get("run"),
            "seed": int(data.get("seed") or 1),
            "simulator": baseline_sim,
            "passing_nodes": list(data.get("passing_nodes") or []),
            "failing_nodes": list(data.get("failing_nodes") or []),
            "build": build_info,
            "line_coverage_pct": line_pct,
            "functional_coverage_pct": func_pct,
        }
    if isinstance(delivery_data, dict):
        case_details = delivery_data.get("case_details") or {}
        passing = sorted(n for n, row in case_details.items() if isinstance(row, dict) and row.get("status") == "PASS")
        failing = sorted(n for n, row in case_details.items() if isinstance(row, dict) and row.get("status") in {"FAIL", "ERROR"})
        return {
            "run": delivery_data.get("run"),
            "seed": int(delivery_data.get("requested_seed") or 1),
            "simulator": baseline_sim,
            "passing_nodes": passing,
            "failing_nodes": failing,
            "build": None,
            "line_coverage_pct": line_pct,
            "functional_coverage_pct": func_pct,
        }
    runs_index = baseline_root / f"results/{dut}-runs.json"
    if runs_index.is_file():
        state = json.loads(runs_index.read_bytes())
        full = state.get("full") or state.get("latest")
        if isinstance(full, dict) and full.get("run"):
            run_dir = baseline_root / full["run"]
            cases_file = run_dir / "cases.json"
            passing, failing = [], []
            if cases_file.is_file():
                cases = json.loads(cases_file.read_bytes()).get("cases") or {}
                for node, row in sorted(cases.items()):
                    st = row.get("status")
                    if st == "PASS":
                        passing.append(node)
                    elif st in {"FAIL", "ERROR"}:
                        failing.append(node)
            return {
                "run": full["run"],
                "seed": int(full.get("seed") or 1),
                "simulator": baseline_sim,
                "passing_nodes": passing,
                "failing_nodes": failing,
                "build": None,
                "line_coverage_pct": line_pct,
                "functional_coverage_pct": func_pct,
            }
    return {
        "run": None, "seed": 1, "simulator": baseline_sim, "passing_nodes": [], "failing_nodes": [],
        "build": None, "line_coverage_pct": None, "functional_coverage_pct": None,
    }


def _collect_current_inputs(workspace: Path, dut: str) -> tuple[dict[str, Path], dict[str, Path]]:
    """Collect current RTL and document files under <DUT>/ plus optional inputs/extra_spec.md."""
    rtl_files: dict[str, Path] = {}
    doc_files: dict[str, Path] = {}
    dut_root = workspace / dut
    if dut_root.is_dir():
        for path in sorted(dut_root.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            rel = path.relative_to(workspace).as_posix()
            suf = path.suffix.lower()
            if suf in RTL_SUFFIXES:
                rtl_files[rel] = path
            elif suf in DOCUMENT_SUFFIXES:
                doc_files[rel] = path
    extra_spec = workspace / EXTRA_SPEC_PATH
    if extra_spec.is_file() and not extra_spec.is_symlink():
        doc_files[EXTRA_SPEC_PATH] = extra_spec
    return rtl_files, doc_files


def _collect_baseline_inputs(baseline_root: Path) -> tuple[dict[str, Path], dict[str, Path]]:
    """Read verbatim RTL and document files from baseline/results/input_snapshot/."""
    snap_root = baseline_root / "results/input_snapshot"
    manifest_path = snap_root / "snapshot-manifest.json"
    if not manifest_path.is_file():
        raise ValueError(
            "Baseline bundle lacks results/input_snapshot/snapshot-manifest.json. "
            "Export or re-deliver the baseline UT with current ToffeeUT so RTL/Spec diffs can be computed."
        )
    manifest = json.loads(manifest_path.read_bytes())
    rtl_files: dict[str, Path] = {}
    doc_files: dict[str, Path] = {}
    for rel in sorted((manifest.get("rtl") or {}).keys()):
        p = direct_path(local_path(snap_root, rel))
        if p.is_file():
            rtl_files[rel] = p
    for rel in sorted((manifest.get("documents") or {}).keys()):
        p = direct_path(local_path(snap_root, rel))
        if p.is_file():
            doc_files[rel] = p
    return rtl_files, doc_files


def compute_diff_report(
    workspace: Path,
    dut: str,
    *,
    parameter_overrides: dict[str, str] | None = None,
    rtl_defines: list[str] | None = None,
) -> DiffReport:
    """Compute a deterministic, protocol-agnostic DiffReport comparing inputs/baseline vs current inputs."""
    workspace = Path(workspace).resolve()
    baseline_root = direct_path(local_path(workspace, "inputs/baseline"))
    meta = load_baseline_metadata(baseline_root, dut)

    old_rtl, old_docs = _collect_baseline_inputs(baseline_root)
    new_rtl, new_docs = _collect_current_inputs(workspace, dut)

    rtl_diffs = [
        _compute_text_diff(rel, old_rtl.get(rel), new_rtl.get(rel))
        for rel in sorted(set(old_rtl) | set(new_rtl))
    ]
    doc_diffs: list[DocDiff] = []
    for rel in sorted(set(old_docs) | set(new_docs)):
        old_p, new_p = old_docs.get(rel), new_docs.get(rel)
        role = parse_doc_role(new_p if new_p is not None else old_p)
        base = _compute_text_diff(rel, old_p, new_p)
        doc_diffs.append(DocDiff(**base.model_dump(), doc_role=role))

    overrides = dict(parameter_overrides or {})
    defines = list(rtl_defines or [])
    has_rtl = any(d.status != "unchanged" for d in rtl_diffs)
    has_auth_docs = any(d.status != "unchanged" and d.doc_role == "authoritative_spec" for d in doc_diffs)
    has_supp_docs = any(d.status != "unchanged" and d.doc_role == "verification_supplement" for d in doc_diffs)
    has_params = bool(overrides or defines)
    has_any = has_rtl or has_auth_docs or has_supp_docs or has_params

    override_note = None
    if overrides and not defines:
        override_note = (
            "BuildToffeeDUT supports rtl_defines (preprocessor macros), not direct Verilog parameter overrides. "
            "If the RTL exposes macros for these parameters, pass them via BuildToffeeDUT(rtl_defines=[...]); "
            "otherwise record requires_macro_or_wrapper in incremental-assessment.json."
        )

    build_meta = meta.get("build") if isinstance(meta.get("build"), dict) else {}
    old_defines = list(build_meta.get("rtl_defines") or [])
    new_defines = defines if defines else old_defines
    snap_root = baseline_root / "results/input_snapshot"
    old_inc = [snap_root / d for d in (build_meta.get("include_dirs") or []) if (snap_root / d).is_dir()]
    new_inc = [workspace / d for d in (build_meta.get("include_dirs") or []) if (workspace / d).is_dir()]
    if (workspace / dut).is_dir():
        new_inc.append(workspace / dut)
    if (snap_root / dut).is_dir():
        old_inc.append(snap_root / dut)

    iface_diffs = (
        _compute_interface_diffs(
            list(old_rtl.values()),
            list(new_rtl.values()),
            old_include_dirs=old_inc,
            new_include_dirs=new_inc,
            old_defines=old_defines,
            new_defines=new_defines,
        )
        if (has_rtl or bool(defines))
        else []
    )
    policy = ProtectionPolicy(
        allow_modify_existing_confirmed_reqs=has_auth_docs,
        allow_modify_existing_passing_tests=(has_rtl or has_auth_docs or has_params),
        require_new_or_updated_tests=has_any,
    )

    return DiffReport(
        dut=dut,
        baseline_run=meta["run"],
        baseline_seed=meta["seed"],
        baseline_simulator=meta.get("simulator"),
        baseline_passing_nodes=meta["passing_nodes"],
        baseline_failing_nodes=meta["failing_nodes"],
        baseline_line_coverage_pct=meta["line_coverage_pct"],
        baseline_functional_coverage_pct=meta["functional_coverage_pct"],
        has_rtl_changes=has_rtl,
        has_authoritative_doc_changes=has_auth_docs,
        has_supplement_doc_changes=has_supp_docs,
        has_parameter_overrides=has_params,
        has_any_change=has_any,
        rtl_diffs=rtl_diffs,
        doc_diffs=doc_diffs,
        interface_diffs=iface_diffs,
        parameter_overrides=overrides,
        rtl_defines=defines,
        parameter_override_build_note=override_note,
        protection_policy=policy,
    )
