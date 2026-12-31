"""Verify tool receipts against current source, elaborated RTL, and parsed ports."""

from __future__ import annotations

import csv
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
from collections import deque
from pathlib import Path

PORT_RE = re.compile(
    r"^\s*(input|output|inout)\s+(?:wire\s+|logic\s+|reg\s+)?"
    r"(?:\[\s*([^\]]+)\s*\]\s+)?([A-Za-z_][A-Za-z0-9_$]*)\s*,?\s*$"
)
MODULE_DECL_RE_TEMPLATE = r"^[ \t]*(?:(?:abstract|case|final|sealed|private|protected)\s+)*(?:class|object|trait)\s+{name}\b"
CLASS_DECL_RE_TEMPLATE = r"^[ \t]*(?:(?:abstract|case|final|sealed|private|protected)\s+)*class\s+{name}\b"
RELATED_SOURCES_KEY = "related_sources"
COMMON_MANIFEST_FIELDS = {
    'schema_version', 'generated_at', 'module', 'config', 'source_state', 'generation_status',
    'command', 'generator_flags', 'tool_versions', RELATED_SOURCES_KEY, 'rtl_source', 'rtl_sha256',
    'port_count', 'port_counts', 'ports_file',
}
XIANGSHAN_SCHEMA_VERSION = 4
ANALYSIS_MANIFEST_FIELDS = {
    'modules', 'instances', 'max_depth', 'max_modules', 'scala_map', 'depth_truncated_modules',
    'fmagent_ports_summary_version', 'fmagent_handoff', 'fmagent_handoff_sha256',
    'fmagent_ports_summary', 'fmagent_ports_summary_sha256', 'signature',
}
SYNTHESIS_DEFINES = {"SYNTHESIS": ""}
DEFAULT_MAX_DEPTH = 2
DEFAULT_MAX_MODULES = 24
PORT_FIELDS = ["index", "direction", "name", "range", "width"]


def synthesis_view(text: str) -> bytes:
    """Select synthesis branches, retaining one output line per physical RTL line."""
    from .verilog import VerilogPreprocessor

    view, _ = VerilogPreprocessor(defines=SYNTHESIS_DEFINES, simple_functions=True).process(text)
    if len(view.splitlines()) != len(text.splitlines()):
        raise ValueError("synthesis preprocessing changed physical RTL line count")
    return view.encode("utf-8")


def parse_ports(text: str, module: str) -> list[dict[str, object]]:
    """Parse firtool ANSI ports, including comments."""
    text = re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)
    match = re.search(rf"\bmodule\s+{re.escape(module)}\s*(?:\((.*?)\s*\))?\s*;", text, re.S)
    if not match:
        raise ValueError(f"module header not found: {module}")
    ports: list[dict[str, object]] = []
    for line in (match.group(1) or "").split(","):
        port_match = PORT_RE.match(line)
        if not port_match:
            if line.strip():
                raise ValueError(
                    f"unsupported port declaration in {module}: {line.strip()}"
                )
            continue
        direction, bit_range, name = port_match.groups()
        width = 1
        if bit_range is not None:
            bounds = re.fullmatch(r"\s*(\d+)\s*:\s*(\d+)\s*", bit_range)
            if bounds is None:
                raise ValueError(f"unresolved elaborated port width: {bit_range}")
            width = abs(int(bounds.group(1)) - int(bounds.group(2))) + 1
        ports.append(
            {
                "index": len(ports),
                "direction": direction,
                "name": name,
                "range": bit_range or "",
                "width": width,
            }
        )
    if len({port["name"] for port in ports}) != len(ports):
        raise ValueError(f"duplicate ports in {module}")
    return ports


def analysis_ports(view: bytes, module: str, path: Path) -> list[dict]:
    """Check the synthesis view and extract ports from its unique active declaration."""
    from .sv_frontend import active_module_header, syntax_tree

    try:
        slang, tree = syntax_tree(view.decode("utf-8"))
        return parse_ports(active_module_header(slang, tree, module), module)
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc


def local_path(root: Path, path: str | Path) -> Path:
    """Resolve an artifact without permitting a workspace escape."""
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError(f"path escapes workspace: {path}")
    return resolved


def output_root(root: Path, output_dir: str) -> Path:
    """Resolve the selected run directory inside the workspace, never the workspace itself."""
    if not output_dir or Path(output_dir).is_absolute() or ".." in Path(output_dir).parts:
        raise ValueError("output_dir must name a workspace-relative run directory")
    path = local_path(root, output_dir)
    if path == root.resolve():
        raise ValueError("output_dir must be a subdirectory of the workspace")
    return path


def read_json(path: Path) -> dict:
    """Read one JSON object, reporting its artifact on malformed input."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("expected a JSON object")
        return value
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc


def digest(path: Path) -> str:
    """Hash an artifact using SHA-256."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_scala_sources(source_root: Path) -> list[tuple[Path, str]]:
    """Read candidate Scala sources in deterministic path order."""
    return [(path, path.read_text(encoding="utf-8"))
            for path in sorted(source_root.rglob("*.scala")) if not path.is_symlink()]


def scala_source(root: Path, rtl_name: str, explicit: dict | None = None, *,
                 texts: list[tuple[Path, str]] | None = None) -> dict:
    """Resolve a Scala declaration by explicit mapping, exact name, or unique numeric suffix removal."""
    root = root.resolve()
    source_root = local_path(root, "third_party/XiangShan/src/main/scala")
    if explicit is not None:
        if (not isinstance(explicit, dict) or set(explicit) != {"path", "class"}
                or any(not isinstance(value, str) or not value for value in explicit.values())):
            raise ValueError(f"fmagent.analysis.scala_map for {rtl_name} needs string path and class fields")
        if Path(explicit["path"]).is_absolute():
            raise ValueError(f"fmagent.analysis.scala_map.{rtl_name}.path must be workspace-relative")
        path = local_path(root, explicit["path"])
        if not path.is_relative_to(source_root) or path.suffix != ".scala" or not path.is_file():
            raise ValueError(f"fmagent.analysis.scala_map for {rtl_name}: {explicit['path']} is not a XiangShan Scala file")
        texts = [(path, path.read_text(encoding="utf-8"))]
        names = [(explicit["class"], "explicit")]
    else:
        if texts is None:
            texts = read_scala_sources(source_root)
        names = [(rtl_name, "exact")]
        stripped = re.sub(r"_\d+$", "", rtl_name)
        if stripped != rtl_name:
            names.append((stripped, "suffix_candidate"))

    matches = []
    for name, status in names:
        class_pattern = re.compile(CLASS_DECL_RE_TEMPLATE.format(name=re.escape(name)), re.M)
        matches = [(path, text.count("\n", 0, match.start()) + 1)
                   for path, text in texts for match in class_pattern.finditer(text)]
        if not matches:
            pattern = re.compile(MODULE_DECL_RE_TEMPLATE.format(name=re.escape(name)), re.M)
            matches = [(path, text.count("\n", 0, match.start()) + 1)
                       for path, text in texts for match in pattern.finditer(text)]
        if len(matches) == 1:
            path, line = matches[0]
            return {"status": status, "class": name, "path": path.relative_to(root).as_posix(),
                    "line": line, "sha256": digest(path), "candidates": []}
        if matches:
            break
    if explicit is not None:
        raise ValueError(f"fmagent.analysis.scala_map for {rtl_name}: expected exactly one {name} declaration in {explicit['path']}")
    return {"status": "unresolved", "class": None, "path": None, "line": None, "sha256": None,
            "candidates": [f"{path.relative_to(root).as_posix()}:{line}" for path, line in matches[:8]]}


def ports_file(module: str, root_module: str) -> str:
    """Name the root or child module's evidence port table."""
    return "ports.csv" if module == root_module else f"{module}.ports.csv"


def capture_modules(
    split: Path, module: str, root_text: str, root_view: bytes, *, max_depth: int = DEFAULT_MAX_DEPTH,
    max_modules: int = DEFAULT_MAX_MODULES,
) -> tuple[dict[str, str], list[dict], dict[str, int], list[str], dict[str, bytes]]:
    """Capture distinct split RTL definitions and expand every path in breadth-first order."""
    from .handoff import direct_instances
    from .verilog import IDENTIFIER

    if not re.fullmatch(IDENTIFIER, module):
        raise ValueError(f"invalid split RTL module name: {module}")
    texts = {module: root_text}
    module_depths = {module: 0}
    instances = []
    truncated = {}
    direct = {}
    views = {module: root_view}
    paths = set()
    pending = deque([(module, module, (module,))])
    while pending:
        name, parent_path, ancestors = pending.popleft()
        depth = len(ancestors) - 1
        parent_file = split / f"{name}.sv"
        if name not in direct:
            try:
                if name != module:
                    views[name] = synthesis_view(texts[name])
                direct[name] = direct_instances(views[name].decode("utf-8"), name)
            except ValueError as exc:
                raise ValueError(f"{parent_file}: {exc}") from exc
        for item in direct[name]:
            child = item["rtl_name"]
            path = f"{parent_path}.{item['name']}"
            location = f"{parent_file}:{item['start_line']}"
            if child in ancestors:
                kind = "self-instantiation" if child == name else "instantiation cycle"
                raise ValueError(f"{location}: {kind} at {path} ({' -> '.join((*ancestors, child))})")
            if depth == max_depth:
                truncated[name] = None
                continue
            if path in paths:
                raise ValueError(f"{location}: duplicate hierarchical instance path {path}")
            if not re.fullmatch(IDENTIFIER, child):
                raise ValueError(f"{location}: invalid split RTL module name {child!r} for {path}")
            child_file = split / f"{child}.sv"
            if child not in texts:
                if len(texts) == max_modules:
                    raise ValueError(f"{location}: {path} exceeds max_modules={max_modules}; lower max_depth or raise max_modules")
                if child_file.is_symlink() or not child_file.is_file():
                    raise ValueError(f"{location}: {child_file} is missing or a symlink (instance {path})")
                texts[child] = child_file.read_bytes().decode("utf-8")
                module_depths[child] = depth + 1
            paths.add(path)
            instances.append({**item, "id": f"I-{path[len(module) + 1:]}", "parent": name,
                              "parent_path": parent_path, "path": path, "depth": depth + 1})
            pending.append((child, path, (*ancestors, child)))
    return texts, instances, module_depths, list(truncated), views


def related_source_id(module: str) -> str:
    """Return the stable document evidence ID for one related Scala module."""
    return "E-REL-" + module.upper().replace("_", "-")


def collect_related_sources(
    root: Path, module: str, related_modules: list[str]
) -> list[dict[str, object]]:
    """Locate and hash the declared related Scala module definitions."""
    if module in related_modules:
        raise ValueError(f"related module list must not contain the DUT: {module}")
    if len(set(related_modules)) != len(related_modules):
        raise ValueError("related module list contains duplicates")
    source_root = local_path(root, "third_party/XiangShan/src/main/scala")
    if not source_root.is_dir():
        raise ValueError(f"{source_root}: XiangShan Scala source directory is missing")
    records = []
    used_ids: set[str] = set()
    for related in related_modules:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", related):
            raise ValueError(f"invalid related module name: {related}")
        evidence_id = related_source_id(related)
        if evidence_id in used_ids:
            raise ValueError(
                f"related module names collide on evidence ID: {evidence_id}"
            )
        used_ids.add(evidence_id)
        pattern = re.compile(
            MODULE_DECL_RE_TEMPLATE.format(name=re.escape(related)), re.M
        )
        matches: list[tuple[Path, int]] = []
        for path in sorted(source_root.rglob("*.scala")):
            if path.is_symlink():
                continue
            text = path.read_text(encoding="utf-8")
            matches.extend(
                (path, text.count("\n", 0, match.start()) + 1)
                for match in pattern.finditer(text)
            )
        if not matches:
            raise ValueError(
                f"related module not found under third_party/XiangShan/src/main/scala: {related}"
            )
        if len(matches) > 1:
            locations = ", ".join(
                f"{path.relative_to(root)}:{line}" for path, line in matches[:8]
            )
            raise ValueError(f"related module definition is ambiguous: {related} ({locations})")
        path, line = matches[0]
        records.append(
            {
                "evidence_id": evidence_id,
                "module": related,
                "path": path.relative_to(root).as_posix(),
                "line": line,
                "sha256": digest(path),
            }
        )
    return records


def receipt(root: Path, value: dict, *, sign: bool = False) -> dict:
    """Sign tool-owned evidence, or verify it without creating missing keys."""
    key_file = local_path(root, ".ucagent/.rtl2spec_receipt_key")
    if sign and not key_file.exists():
        key_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(secrets.token_bytes(32))
    try:
        key = key_file.read_bytes()
    except OSError as exc:
        raise ValueError(
            "tool receipt key missing; regenerate evidence with RTL2SpecCommand"
        ) from exc
    if len(key) != 32:
        raise ValueError(
            "invalid tool receipt key; restore the workspace runtime state"
        )
    payload = {k: v for k, v in value.items() if k != "signature"}
    signature = hmac.new(
        key,
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(),
        hashlib.sha256,
    ).hexdigest()
    if not sign and not hmac.compare_digest(signature, str(value.get("signature", ""))):
        raise ValueError(
            "invalid tool receipt; regenerate the affected evidence with RTL2SpecCommand"
        )
    return {**payload, "signature": signature}


def source_state(root: Path) -> dict:
    """Identify a clean XiangShan checkout, including all initialized submodules."""
    source = local_path(root, "third_party/XiangShan")
    if not (source / ".git").exists():
        raise ValueError(
            "third_party/XiangShan: initialize the XiangShan Git checkout and submodules"
        )
    values = []
    for args in (
        ["rev-parse", "HEAD"],
        ["status", "--porcelain"],
        ["submodule", "status", "--recursive"],
    ):
        result = subprocess.run(
            ["git", "-C", str(source), *args],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode:
            raise ValueError(
                f"third_party/XiangShan: git {' '.join(args)} failed: {result.stderr[-500:]}"
            )
        values.append(result.stdout.rstrip())
    commit, dirty, submodules = values
    if dirty or any(line[:1] in {"-", "+", "U"} for line in submodules.splitlines()):
        raise ValueError(
            "third_party/XiangShan: source is dirty or submodules do not match; restore the intended clean source before generating evidence"
        )
    return {"commit": commit, "submodules": submodules}


def validate_evidence(
    root: Path, module: str, config: str, output_dir: str = "outputs", *,
    expected_schema: int | None = None,
) -> tuple[dict, list[dict]]:
    """Validate the source manifest and authenticate captured analysis data before use."""
    from .csr import csr_bank
    from .interface_definitions import verified_definition
    from .specifications import verify_binding

    folder = local_path(root, output_root(root, output_dir) / "evidence")
    manifest = read_json(local_path(root, folder / "manifest.json"))
    schema = manifest.get("schema_version")
    if schema == XIANGSHAN_SCHEMA_VERSION or 'signature' in manifest or csr_bank(module):
        receipt(root, manifest)
    if type(schema) is not int or schema not in {2, XIANGSHAN_SCHEMA_VERSION}:
        raise ValueError(f"{folder}/manifest.json: unsupported evidence schema {schema!r}; regenerate evidence")
    if expected_schema is not None and schema != expected_schema:
        raise ValueError(f"{folder}/manifest.json: expected schema {expected_schema}, found schema {schema}; regenerate evidence")
    fields = COMMON_MANIFEST_FIELDS | {'xiangshan_commit'}
    if csr_bank(module):
        fields.update({'csr_sha256', 'signature'})
        csr = local_path(root, folder / f'{module}.csr.sv')
        if not csr.is_file() or digest(csr) != manifest.get('csr_sha256'):
            raise ValueError(f'{csr}: missing or stale CSR decoder evidence; regenerate evidence')
    if schema == XIANGSHAN_SCHEMA_VERSION:
        fields.update(ANALYSIS_MANIFEST_FIELDS)
    else:
        fields.update({'defines', 'preprocessed_sha256'})
    if manifest.keys() - {'interface_definition', 'initial_specifications'} != fields:
        raise ValueError(f"{folder}/manifest.json: expected schema {schema} fields; regenerate evidence")
    verify_binding(root, manifest)
    if manifest['rtl_source'] != f'{module}.sv' or manifest['ports_file'] != 'ports.csv':
        raise ValueError(f'{folder}/manifest.json: expected {module}.sv and ports.csv; regenerate evidence')
    if (manifest.get("module"), manifest.get("config")) != (module, config):
        raise ValueError(f"{folder}/manifest.json: expected module {module}, config {config}")
    related_sources = manifest.get(RELATED_SOURCES_KEY)
    if not isinstance(related_sources, list):
        raise ValueError(
            f"{folder}/manifest.json: related_sources must be a list; regenerate evidence"
        )
    declared_modules = [
        item.get("module")
        for item in related_sources
        if isinstance(item, dict)
    ]
    if len(declared_modules) != len(related_sources) or any(
        not isinstance(module_name, str) for module_name in declared_modules
    ):
        raise ValueError(
            f"{folder}/manifest.json: related_sources contains an invalid record"
        )
    if schema == 2 and collect_related_sources(root, module, declared_modules) != related_sources:
        raise ValueError(
            f"{folder}/manifest.json: related source paths, declarations, or hashes changed; rerun related_sources"
        )
    state = source_state(root)
    if (
        manifest.get("source_state") != state
        or manifest.get("xiangshan_commit") != state["commit"]
    ):
        raise ValueError(
            f"{folder}/manifest.json: source identity changed; stop and ask the user to "
            f"package/archive the current {output_dir}, clear that directory, "
            "then restart generation"
        )
    if manifest.get("generation_status") not in {"success", "partial"}:
        raise ValueError(
            f"{folder}/manifest.json: RTL generation did not produce usable module evidence"
        )
    if schema == XIANGSHAN_SCHEMA_VERSION:
        ports = validate_analysis_artifacts(root, folder, module, manifest)
    else:
        ports = validate_root_artifacts(root, folder, module, manifest)
    definition = verified_definition(root, module, manifest)
    if definition:
        definition.check_ports(ports)
    return manifest, ports


def validate_root_artifacts(root: Path, folder: Path, module: str, manifest: dict) -> list[dict]:
    """Recompute RTL and port evidence from the captured root module."""
    rtl = local_path(root, folder / f"{module}.sv")
    if not rtl.is_file() or digest(rtl) != manifest.get("rtl_sha256"):
        raise ValueError(
            f"{rtl}: actual RTL is missing or its hash changed; regenerate evidence"
        )
    view_path = local_path(root, folder / f"{module}.preprocessed.sv")
    view = synthesis_view(rtl.read_bytes().decode("utf-8"))
    if (manifest['defines'] != SYNTHESIS_DEFINES or not view_path.is_file()
            or view_path.read_bytes() != view or hashlib.sha256(view).hexdigest() != manifest['preprocessed_sha256']):
        raise ValueError(f"{view_path}: SYNTHESIS preprocessing evidence changed; regenerate evidence")
    ports = analysis_ports(view, module, view_path)
    if not ports:
        raise ValueError(f"{rtl}: no elaborated ports found")
    csv_path = local_path(root, folder / "ports.csv")
    with csv_path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    expected = [{key: str(value) for key, value in row.items()} for row in ports]
    counts = {
        direction: sum(row["direction"] == direction for row in ports)
        for direction in ("input", "output", "inout")
    }
    if (
        rows != expected
        or manifest.get("port_count") != len(ports)
        or manifest.get("port_counts") != counts
    ):
        raise ValueError(
            f"{csv_path}: ports differ from actual RTL; regenerate evidence"
        )
    return ports


def validate_analysis_artifacts(root: Path, folder: Path, module: str, manifest: dict) -> list[dict]:
    """Verify signed capture files without rediscovering the instance tree or Scala mappings."""
    from .handoff import HANDOFF_FILENAME, PORTS_SUMMARY_FILENAME, PORTS_SUMMARY_VERSION

    manifest_path = folder / "manifest.json"
    if manifest.get("fmagent_ports_summary_version") != PORTS_SUMMARY_VERSION:
        raise ValueError(f"{manifest_path}: unsupported {PORTS_SUMMARY_FILENAME} version; regenerate evidence")

    def verify_file(path: Path, expected: str | None) -> None:
        if path.is_symlink() or not path.is_file() or digest(path) != expected:
            raise ValueError(f"{path}: missing, redirected or changed evidence; regenerate evidence")

    for record in manifest["modules"]:
        name = record["rtl_name"]
        verify_file(folder / record["rtl_source"], record["rtl_sha256"])
        verify_file(folder / f"{name}.preprocessed.sv", record["preprocessed_sha256"])
        verify_file(folder / record["ports_file"], record.get("ports_sha256"))
        scala = record["scala"]
        if scala["path"] is not None:
            verify_file(root / scala["path"], scala["sha256"])
    for related in manifest[RELATED_SOURCES_KEY]:
        path = root / related["path"]
        if path.is_symlink() or not path.is_file() or digest(path) != related["sha256"]:
            raise ValueError(f"{path}: related source changed; rerun related_sources")

    for key, filename in (("fmagent_handoff", HANDOFF_FILENAME), ("fmagent_ports_summary", PORTS_SUMMARY_FILENAME)):
        verify_file(folder / filename, manifest.get(f"{key}_sha256"))

    view_path = folder / f"{module}.preprocessed.sv"
    ports = analysis_ports(view_path.read_bytes(), module, view_path)
    if not ports:
        raise ValueError(f"{view_path}: no elaborated ports found")
    return ports
