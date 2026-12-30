#!/usr/bin/env python3
"""Aggregate a quarantined test-oracle diagnostic without promoting a GT."""

from __future__ import annotations

from .expectation import isolated_expectation
import difflib
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rtl_closure(paths: Path | Iterable[Path]) -> list[dict[str, str]]:
    selected = [paths] if isinstance(paths, Path) else list(paths)
    return [
        {
            "path": str(path.resolve()),
            "name": path.name,
            "sha256": sha256_file(path),
        }
        for path in selected
    ]


def closure_sha256(files: list[dict[str, str]]) -> str:
    # Control and diagnostic files live in different quarantined roots. Their
    # ordered content hashes define equality; paths and copied file names do not.
    payload = [item["sha256"] for item in files]
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True).encode("utf-8")
    ).hexdigest()


def all_passed(items: list[dict[str, Any]]) -> bool:
    return bool(items) and all(item.get("status") == "passed" for item in items)


def diagnostic_source_snapshot(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if "__pycache__" in path.parts or ".pytest_cache" in path.parts:
            continue
        if path.is_symlink():
            raise ValueError(f"Linked diagnostic input: {path}")
        if path.is_file():
            result[str(path.relative_to(root))] = sha256_file(path)
    return result


def diagnostic_scope(
    control_root: Path, diagnostic_root: Path, allowed_oracles: Iterable[str],
) -> dict[str, Any]:
    control = diagnostic_source_snapshot(control_root)
    diagnostic = diagnostic_source_snapshot(diagnostic_root)
    keys = set(control) | set(diagnostic)
    changed = sorted(key for key in keys if control.get(key) != diagnostic.get(key))
    allowed = sorted({str(Path(item)) for item in allowed_oracles})
    unexpected = sorted(set(changed) - set(allowed))
    missing = sorted(set(allowed) - set(changed))
    return {
        "status": "passed" if changed and not unexpected and not missing else "failed",
        "control_root": str(control_root.resolve()),
        "diagnostic_root": str(diagnostic_root.resolve()),
        "source_file_count": len(keys),
        "changed_files": changed,
        "allowed_changed_files": allowed,
        "unexpected_changed_files": unexpected,
        "allowed_files_not_changed": missing,
    }


def aggregate(
    control: dict[str, Any], diagnostic: dict[str, Any],
    control_rtl: Path | Iterable[Path], diagnostic_rtl: Path | Iterable[Path],
    control_oracle: Path, diagnostic_oracle: Path,
    control_workspace: Path | None = None, diagnostic_workspace: Path | None = None,
    allowed_oracles: Iterable[str] = (),
) -> dict[str, Any]:
    control_rtl_files = rtl_closure(control_rtl)
    diagnostic_rtl_files = rtl_closure(diagnostic_rtl)
    if not control_rtl_files or not diagnostic_rtl_files:
        raise ValueError('Both Oracle runs require explicit RTL inputs')
    control_rtl_hash = closure_sha256(control_rtl_files)
    diagnostic_rtl_hash = closure_sha256(diagnostic_rtl_files)
    control_oracle_hash = sha256_file(control_oracle)
    diagnostic_oracle_hash = sha256_file(diagnostic_oracle)
    rtl_same = control_rtl_hash == diagnostic_rtl_hash
    oracle_changed = control_oracle_hash != diagnostic_oracle_hash
    control_failed = control.get("target", {}).get("status") == "failed"
    diagnostic_passed = diagnostic.get("target", {}).get("status") == "passed"
    controls_stable = all_passed(control.get("controls", [])) and all_passed(diagnostic.get("controls", []))
    scope = None
    if control_workspace is not None and diagnostic_workspace is not None:
        scope = diagnostic_scope(control_workspace, diagnostic_workspace, allowed_oracles)
    scope_valid = False  # Both workspaces must contain the same complete RTL closure.
    if scope and scope["status"] == "passed":
        roots = [control_workspace.resolve(), diagnostic_workspace.resolve()]
        closures = []
        for root, oracle, files in zip(roots, (control_oracle, diagnostic_oracle),
                                       (control_rtl_files, diagnostic_rtl_files)):
            actual = {str(p.relative_to(root)) for p in root.rglob("*")
                      if p.suffix.lower() in {".sv", ".v", ".svh", ".vh"} and p.is_file()}
            supplied = {str(Path(item["path"]).relative_to(root)) for item in files
                        if Path(item["path"]).is_relative_to(root)}
            if (not actual or actual != supplied or len(files) != len(actual)
                    or not oracle.resolve().is_relative_to(root)
                    or str(oracle.resolve().relative_to(root)) not in scope["changed_files"]
                    or actual.intersection(scope["changed_files"])):
                break
            closures.append((actual, oracle.resolve().relative_to(root)))
        scope_valid = (len(closures) == 2 and closures[0] == closures[1]
                       and not roots[0].is_relative_to(roots[1]) and not roots[1].is_relative_to(roots[0]))
    def identities(observation, role):
        if role == "control":
            rows = observation.get("controls", [])
        else:
            target = observation.get("target", {})
            rows = [c for t in target.get("tasks", []) for c in t.get("cases", [])] or target.get("cases") or [target]
            if any(row.get("status") != target.get("status") for row in rows):
                return set()
        for row in rows:
            expected_code = 1 if row.get('status') == 'failed' else 0
            if ('returncode' in row and (type(row['returncode']) is not int or row['returncode'] != expected_code)
                    or row.get('seed', observation.get('seed')) != observation.get('seed')):
                return set()
        nodes = {row.get("nodeid") or row.get("case_id") for row in rows}
        return nodes if len(nodes) == len(rows) and all(nodes) else set()
    triggers = identities(control, "trigger")
    controls = identities(control, "control")
    same_cases = bool(triggers and controls and not triggers & controls
                      and triggers == identities(diagnostic, "trigger") and controls == identities(diagnostic, "control"))
    same_seed = type(control.get("seed")) is int and type(diagnostic.get("seed")) is int and control["seed"] == diagnostic["seed"]
    controls_stable = controls_stable and same_cases and same_seed
    environment = control.get('environment')
    same_environment = bool(environment and environment == diagnostic.get('environment'))
    spec = control.get('specification', 'spec.md')
    same_spec = bool(scope_valid and spec == diagnostic.get('specification', 'spec.md')
                     and not Path(spec).is_absolute() and '..' not in Path(spec).parts
                     and (control_workspace / spec).is_file() and (control_workspace / spec).read_text().strip()
                     and spec not in scope['changed_files'] and Path(spec).suffix in {'.md', '.rst', '.txt'})
    isolated = bool(scope_valid and len(scope['changed_files']) == 1 and isolated_expectation(control_oracle, diagnostic_oracle))
    scope_valid = scope_valid and same_environment and same_spec and isolated
    status = (
        "test_oracle_invalid"
        if rtl_same and oracle_changed and control_failed and diagnostic_passed and controls_stable and scope_valid
        else "oracle_diagnostic_inconclusive"
    )
    diff = "".join(difflib.unified_diff(
        control_oracle.read_text(encoding="utf-8").splitlines(keepends=True),
        diagnostic_oracle.read_text(encoding="utf-8").splitlines(keepends=True),
        fromfile=str(control_oracle),
        tofile=str(diagnostic_oracle),
    ))
    return {
        "schema": "gt_counterfactual_oracle_diagnostic.v1",
        "status": status,
        "gt_master_modified": False,
        "environment": environment,
        "specification_sha256": sha256_file(control_workspace / spec) if same_spec else None,
        "checks": {
            "rtl_unchanged": rtl_same,
            "oracle_changed": oracle_changed,
            "unmodified_oracle_target_failed": control_failed,
            "diagnostic_oracle_target_passed": diagnostic_passed,
            "controls_stable": controls_stable,
            "diagnostic_scope_valid": scope_valid,
            "same_cases": same_cases,
            "same_seed": same_seed,
            "same_environment": same_environment,
            "independent_spec": same_spec,
            "isolated_expectation": isolated,
        },
        "rtl": {
            "control_path": control_rtl_files[0]["path"],
            "diagnostic_path": diagnostic_rtl_files[0]["path"],
            "control_sha256": control_rtl_hash,
            "diagnostic_sha256": diagnostic_rtl_hash,
            "control_files": control_rtl_files,
            "diagnostic_files": diagnostic_rtl_files,
            "closure_file_count": len(control_rtl_files),
        },
        "oracle": {
            "control_path": str(control_oracle.resolve()),
            "diagnostic_path": str(diagnostic_oracle.resolve()),
            "control_sha256": control_oracle_hash,
            "diagnostic_sha256": diagnostic_oracle_hash,
            "diagnostic_diff": diff,
        },
        "seed": control.get("seed"),
        "control_target": control.get("target", {}),
        "diagnostic_target": diagnostic.get("target", {}),
        "control_cases": control.get("controls", []),
        "diagnostic_cases": diagnostic.get("controls", []),
        "diagnostic_scope": scope or {},
        "reason": (
            "The same RTL changes all target outcomes from fail to pass only after the test oracle is corrected."
            if status == "test_oracle_invalid"
            else "The diagnostic evidence is insufficient to attribute the target outcome to the test oracle."
        ),
    }



def verify_diagnostic(diagnostic, output_root):
    """Reopen both original observations and recalculate the complete oracle experiment."""
    scope, rtl, oracle = (diagnostic[key] for key in ('diagnostic_scope', 'rtl', 'oracle'))
    def inside(name):
        path = Path(name).resolve()
        if not path.is_relative_to(output_root.resolve()):
            raise ValueError('Oracle evidence outside the isolated output directory')
        return path
    roots = [inside(scope[side + '_root']) for side in ('control', 'diagnostic')]
    receipts = [inside(diagnostic['observations'][side]) for side in ('control', 'diagnostic')]
    if receipts[0].samefile(receipts[1]):
        raise ValueError('Two independent observations are required')
    closures = [[inside(item['path']) for item in rtl[side + '_files']] for side in ('control', 'diagnostic')]
    expected = aggregate(load_json(receipts[0]), load_json(receipts[1]), *closures,
                         inside(oracle['control_path']), inside(oracle['diagnostic_path']),
                         *roots, scope['allowed_changed_files'])
    if expected['status'] != 'test_oracle_invalid' or {**expected, 'observations': diagnostic['observations']} != diagnostic:
        raise ValueError('Diagnostic changed or has incomplete independent evidence')
    return expected
