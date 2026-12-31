"""Bind a generic RTL2Spec extraction to the exact source packet that requested it."""

from hashlib import sha256
import json
from pathlib import Path
import re

from ucagent.core.plugins import load_plugin

from .review import _unique, file, load_case, publish, snapshot
from .tasks import ArtifactChecker


def compilation_files(kinds, names):
    """Keep the registered HDL basenames so includes work. Never turn a header into a unit."""
    files = {}
    for path, kind in sorted(kinds.items()):
        if kind not in {"rtl", "dependency"}:
            continue
        unit = Path(names[path]).name
        allowed = (".sv", ".v") if kind == "rtl" else (".sv", ".v", ".svh", ".vh")
        if unit in files or Path(unit).suffix not in allowed or unit.startswith("."):
            raise ValueError("Use distinct HDL basenames and mark support files as dependency")
        files[unit] = path
    return files


def compilation_config(files):
    units = sorted(name for name in files if Path(name).suffix in (".sv", ".v"))
    return dict(files=units, include_dirs=[], defines={}, parameters={})


def check_compilation(root, dut, files, hashes):
    folder = root / "inputs" / dut
    if {p.name for p in folder.iterdir()} != {*files, "rtl2spec.json"}:
        raise ValueError("Incomplete or expanded RTL2Spec input selection")
    config = json.loads(file(folder, "rtl2spec.json").read_bytes(), object_pairs_hook=_unique)
    if config != compilation_config(files):
        raise ValueError("Compilation options changed after selection")
    for unit, name in files.items():
        if Path(unit).name != unit or sha256(file(folder, unit).read_bytes()).hexdigest() != hashes[name]:
            raise ValueError("The extracted source differs from the selected case")


def prepare_extract(ctx):
    """Use a fresh generic compilation directory containing only the selected HDL files."""
    dut = ctx.dut_name
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", dut):
        raise ValueError("Select a valid module name")
    base = ctx.workspace / "inputs" / dut
    for path in (ctx.workspace / "inputs", ctx.workspace / "rca_output", ctx.workspace / "packet.json"):
        if path.is_symlink() or path.exists() and (not path.is_dir() or any(path.iterdir())):
            raise ValueError("Extract into a new workspace")
    case, version = load_case(ctx.source, dut)
    packet, _ = snapshot(ctx.source, case, version)
    sources = compilation_files(case.sources, {p: p for p in case.sources})
    for unit, name in sources.items():
        if not ctx.includes(ctx.source / name):
            raise ValueError("Select the complete compilation input")
        ctx.copy(ctx.source / name, base / unit)
    if not ctx.includes(ctx.source / "case.json"):
        raise ValueError("Include the investigation question in case.json")
    publish(base / "rtl2spec.json", compilation_config(sources))
    publish(ctx.workspace / "packet.json", dict(**packet, dut=dut, question=case.claim, inputs=sources))


def assess_extract(root, dut):
    try:
        load_plugin("rtl2spec")
        from rtl2spec import validate_generic_evidence
    except ImportError as exc:
        raise ValueError("Enable a compatible --app rtl2spec for this workflow") from exc
    index = json.loads(file(root, "packet.json").read_bytes(), object_pairs_hook=_unique)
    baseline = sha256(json.dumps(index["sha256"], sort_keys=True).encode()).hexdigest()
    if baseline != index["packet"] or index["dut"] != dut:
        raise ValueError("Changed extraction request")
    check_compilation(root, dut, index["inputs"], index["sha256"])
    manifest, ports = validate_generic_evidence(root, dut, "Generic", "rca_output")
    return dict(
        dut=dut,
        packet=baseline,
        scope="implementation_only",
        ports=len(ports),
        rtl=manifest["rtl_sha256"],
        source_map=manifest["source_map_sha256"],
        compilation=manifest["source_baseline"],
        manifest=sha256(file(root, "rca_output/evidence/manifest.json").read_bytes()).hexdigest(),
    )


class ExtractionChecker(ArtifactChecker):
    """Check RTL2Spec's proof against the selected HDL without inferring a requirement."""

    assess = staticmethod(assess_extract)
