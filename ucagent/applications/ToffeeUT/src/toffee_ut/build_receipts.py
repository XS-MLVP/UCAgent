"""Audit native receipts at their explicit output-bound or legacy input/recipe level."""

import json
import os
from hashlib import sha256
from pathlib import Path
import re

from ucagent.core.workspace.preparation import PICKER_SIMULATORS

from .paths import cached_digest, local_path


def workspace_origin(workspace):
    """Bind a receipt to its build location without storing local absolute paths."""
    return sha256(os.fsencode(workspace)).hexdigest()


def package_files(workspace, package):
    """Fingerprint SDK native identity assets plus port metadata, without loading the DUT.

    Like Toffee's native build identity, exclude runtime waves/coverage and Python
    caches. The wrapper gate remains structural, not an ELF/ABI or hardware test.
    """
    workspace = Path(workspace).resolve()
    package = Path(package)
    files = {}
    for path in sorted(package.iterdir()):
        if path.name in {"__init__.py", "build-provenance.json"} or path.suffix in {".so", ".v", ".sv", ".xscfg"}:
            path = local_path(workspace, path.relative_to(workspace).as_posix())
            if not path.is_file():
                raise ValueError(f"Native identity asset is not a regular file: {path}")
            files[path.name] = cached_digest(path)
    if "__init__.py" not in files:
        raise ValueError(f"Native identity needs __init__.py: {package}")
    return files


def _hash_map(value, label):
    """Reject malformed or empty identities rather than accepting vacuous freshness."""
    if (not isinstance(value, dict) or not value
            or any(not isinstance(name, str) or not name or not isinstance(identity, str)
                   or re.fullmatch(r"[0-9a-f]{64}", identity) is None for name, identity in value.items())):
        raise ValueError(f"Build receipt needs nonempty SHA-256 {label}")


def _current_contract(workspace, layout, receipt, record, recorded_at):
    """Recompute the producer's input closure and canonical argv for a matching output."""
    # Import lazily: build_dut uses package_files when emitting its receipt.
    from .build import _filelist_text, _input_snapshot, _picker_command

    root = layout["root"]
    if record.get("package") != f"dut/{layout['dut']}":
        raise ValueError("Build receipt package does not identify this DUT")
    options = record.get("options")
    keys = {"source_file", "filelist", "include_dirs", "timing", "rtl_defines", "top", "export_name", "jobs"}
    if not isinstance(options, dict) or set(options) - {"simulator"} != keys:
        raise ValueError("Matching build receipt lacks the structured build options")
    simulator = options.get("simulator", "verilator")
    if not isinstance(simulator, str) or simulator not in PICKER_SIMULATORS:
        raise ValueError("Matching build receipt declares an unknown simulator")
    for name in ("filelist", "include_dirs", "rtl_defines"):
        if not isinstance(options[name], list) or any(not isinstance(value, str) for value in options[name]):
            raise ValueError(f"Matching build receipt has invalid {name}")
    if (type(options["timing"]) is not bool or simulator != "verilator" and options["timing"]
            or type(options["jobs"]) is not int or not 1 <= options["jobs"] <= 32
            or not isinstance(options["top"], str) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", options["top"]) is None
            or options["export_name"] != layout["export_name"] or record.get("top") != options["top"]):
        raise ValueError("Matching build receipt top/export/options do not match the native contract")
    if (record.get("ok") is not True or type(record.get("returncode")) is not int or record["returncode"] != 0
            or record.get("source_changed") is not False or record.get("interrupted") != ""
            or record.get("execution_error") != "" or record.get("input_error") != "" or record.get("changed_inputs") != []):
        raise ValueError("Matching build receipt is unsuccessful, interrupted or source_changed")
    sources = [local_path(workspace, name) for name in [options["source_file"], *options["filelist"]]]
    includes = [local_path(workspace, name) for name in options["include_dirs"]]
    suffixes = {".fir"} if simulator == "gsim" else {".v", ".sv"}
    if (any(not path.is_file() or path.suffix not in suffixes for path in sources)
            or simulator == "gsim" and (len(sources) != 1 or includes or options["rtl_defines"])):
        raise ValueError(f"Build receipt has invalid {simulator} source inputs")
    if any(not path.is_dir() or any(path.resolve().is_relative_to(output.resolve())
            or output.resolve().is_relative_to(path.resolve()) for output in (root / "dut", root / "results"))
            for path in includes):
        raise ValueError("Build receipt include_dirs must be input directories, not build outputs")
    # Apply the producer's macro grammar without dispatching a build or adding flags.
    seen = set()
    for define in options["rtl_defines"]:
        name, equal, value = define.partition("=")
        if (re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) is None or name in seen or equal and not value
                or any(ord(char) < 32 or char.isspace() or char in '\x00$;"`\\#+' for char in value)):
            raise ValueError("Build receipt rtl_defines violate the structured producer contract")
        seen.add(name)
        for match in re.finditer("'", value):
            rest = value[match.end():]
            if not re.match(r"(?:[sS]?[bBoOdDhH]|[01xXzZ]|\{)", rest) and not (
                    rest.startswith("(") and match.start() > 0 and re.match(r"[A-Za-z0-9_\]]", value[match.start() - 1])):
                raise ValueError("Build receipt rtl_defines require single-token RTL literals")
    snapshot = _input_snapshot(Path(workspace).resolve(), sources, includes, root)
    if any(record.get(kind) != value for kind, value in snapshot.items()):
        raise ValueError("Matching build receipt inputs, input_targets or include_directories are stale/incomplete")
    if record.get("logs") != receipt.parent.relative_to(root).as_posix():
        raise ValueError("Matching build receipt logs path does not identify its own directory")

    def original_path(path):
        """Expand the signed historical location as text, not a filesystem target."""
        return str(recorded_at / path.relative_to(workspace))

    path_format = record.get("path_format", "legacy")
    if path_format not in {"legacy", "workspace-relative"}:
        raise ValueError("Unknown build receipt path format")
    relative = path_format == "workspace-relative"
    if relative:
        if record.get("cwd") != root.relative_to(workspace).as_posix():
            raise ValueError("Matching build receipt cwd differs from its project")
        if record.get("workspace_origin") != workspace_origin(recorded_at):
            raise ValueError("Matching build receipt belongs to a different workspace")

    recipe = None
    generated = {}
    if sources[1:] or includes:
        recipe = receipt.parent / "inputs.f"
        local_path(workspace, recipe.relative_to(workspace).as_posix())
        filelist_path = (lambda path: os.path.relpath(path, receipt.parent)) if relative else original_path
        content = _filelist_text(includes, sources[1:], filelist_path)
        if recipe.read_text() != content:
            raise ValueError("Matching build receipt generated inputs.f differs from its declared inputs")
        generated = {"inputs.f": cached_digest(recipe)}
    if record.get("generated_inputs") != generated:
        raise ValueError("Matching build receipt generated_inputs are changed or incomplete")
    command = record.get("command")
    if not isinstance(command, list) or not command or not isinstance(command[0], str) or not command[0]:
        raise ValueError("Matching build receipt needs the actual build command")
    command_path = (lambda path: path.relative_to(workspace).as_posix()) if relative else original_path
    suffix = PICKER_SIMULATORS[simulator]["waveform_suffix"]
    wave = receipt.parent / f"layout.{suffix}" if suffix else None
    expected = _picker_command("picker" if relative else command[0], sources[0], recipe,
                                root / record["package"], wave, options, command_path)
    if command != expected:
        raise ValueError("Matching build receipt command differs from its declared build options/paths")
    # jobs and timeout are resource budgets, not native semantics. All other
    # options (including top override, macros and their order) remain distinct.
    return json.dumps({"options": {**{key: value for key, value in options.items() if key != "jobs"},
                                   "simulator": simulator},
                       **snapshot}, sort_keys=True)


def validate_package_receipts(workspace, layout, *, recorded_at=None, expected_options=None):
    """Return explicit credit and checkable receipt references without upgrading legacy trust.

    Any same-package package_files field selects the strong mode, even on a failed
    attempt. Legacy-only success retains the original wrapper input/recipe level;
    it cannot rule out a same-class, same-input partial replacement. Neither mode
    sorts attempts by time, changes historical files, or proves hardware behavior.
    A former signed workspace path is diagnostic only and cannot earn current credit.
    """
    workspace = Path(workspace).resolve()
    recorded_at = workspace if recorded_at is None else Path(recorded_at)
    if not recorded_at.is_absolute() or '..' in recorded_at.parts:
        raise ValueError('Invalid recorded workspace for build provenance')
    root, dut = layout["root"], layout["dut"]
    package = root / "dut" / dut
    records = []
    for receipt in sorted((root / "results").glob("build-*/build.json")):
        local_path(workspace, receipt.relative_to(workspace).as_posix())
        try:
            record = json.loads(receipt.read_text())
        except (ValueError, OSError) as error:
            raise ValueError(f"Unreadable build receipt {receipt}: {error}") from error
        if not isinstance(record, dict):
            raise ValueError(f"Build receipt is not an object: {receipt}")
        if record.get("package") != f"dut/{dut}":
            command = record.get("command")
            targets = {str(package), package.relative_to(workspace).as_posix()}
            if isinstance(command, list) and any(value == "--tdir" and isinstance(command[index + 1], str)
                    and command[index + 1] in targets
                    for index, value in enumerate(command[:-1])):
                raise ValueError(f"Build receipt package conflicts with this DUT's command target: {receipt}")
            continue
        try:
            _hash_map(record.get("inputs"), "inputs")
            for name in record["inputs"]:
                local_path(workspace, name)
            if type(record.get("ok")) is not bool:
                raise ValueError("Build receipt ok must be boolean")
            if "package_files" in record:
                _hash_map(record["package_files"], "package_files")
                if "__init__.py" not in record["package_files"] or any(Path(name).name != name for name in record["package_files"]):
                    raise ValueError("Build receipt package_files must name native package assets including __init__.py")
        except ValueError as error:
            raise ValueError(f"Malformed native build receipt {receipt}: {error}") from error
        records.append((receipt, record))
    if not records:
        if expected_options is not None:
            raise ValueError("Registered build recipe requires a matching output-bound build receipt")
        return {"credit": "receipt-free-adoption", "package": f"dut/{dut}", "receipts": [],
                "limitations": ["Native class/path structure only; no tool build receipt, build-time output SHA or hardware proof."]}
    output_bound = any("package_files" in record for _, record in records)
    if expected_options is not None and not output_bound:
        raise ValueError("Registered build recipe requires native package file hashes")
    credit = "package-files" if output_bound else "legacy-input-recipe"
    current = package_files(workspace, package) if output_bound else None
    contracts, errors, accepted = set(), [], []
    for receipt, record in records:
        if not record["ok"] or output_bound and record.get("package_files") != current:
            continue
        try:
            contract = _current_contract(workspace, layout, receipt, record, recorded_at)
            if expected_options is not None:
                if record.get("path_format") != "workspace-relative":
                    raise ValueError("Registered build recipe requires a workspace-bound build receipt")
                if any(record["options"].get(key, "verilator" if key == "simulator" else None)
                       != (layout["top"] if key == "top" and value is None else value)
                       for key, value in expected_options.items()):
                    raise ValueError("Build receipt does not match the registered build recipe")
            contracts.add(contract)
            accepted.append({"path": receipt.relative_to(root).as_posix(), "sha256": cached_digest(receipt)})
        except (ValueError, KeyError, TypeError, OSError) as error:
            errors.append(f"{receipt}: {error}")
    if not contracts:
        detail = "; ".join(errors) or ("no eligible successful receipt: " + ", ".join(str(path) for path, _ in records))
        boundary = " New-format receipt exists: no fallback to legacy input/recipe credit." if output_bound else ""
        raise ValueError(f"No current native build evidence for dut/{dut} ({credit}): {detail}.{boundary} "
                         "Preserve all build-* history; repair the named inputs/recipe or report the provenance conflict, "
                         "not rename/delete receipts or infer latest from time")
    if len(contracts) != 1:
        raise ValueError(f"Conflicting current native build contracts for dut/{dut} ({credit}): "
                         "multiple valid top/macros/inputs/options recipes: " + ", ".join(row["path"] for row in accepted) +
                         ". Preserve receipts and resolve the declared "
                         "current recipe; neither names nor time determine it")
    limitations = (["Static native identity assets and current input/recipe only; not an ABI or hardware proof."]
                   if output_bound else ["No build-time output SHA; inherits the original wrapper class/path and input/recipe level.",
                   "A later partial package with the same class and inputs is indistinguishable at this legacy level; not a hardware proof."])
    return {"credit": credit if recorded_at == workspace else 'historical-' + credit, "package": f"dut/{dut}",
            "receipts": accepted, "limitations": limitations}
