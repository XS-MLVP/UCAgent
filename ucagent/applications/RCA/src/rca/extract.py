"""Bind a generic RTL2Spec extraction to the exact source packet that requested it."""

from hashlib import sha256
import json
from pathlib import Path
import re

from ucagent.core.plugins import load_plugin

from .review import _unique, file, load_case, publish, snapshot
from .tasks import ArtifactChecker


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
    sources = {}
    for name, kind in case.sources.items():
        if kind != "rtl":
            continue
        source = ctx.source / name
        if source.suffix not in (".sv", ".v") or source.name in sources or not ctx.includes(source):
            raise ValueError("Select RTL compilation units with distinct .v/.sv basenames")
        sources[source.name] = name
        ctx.copy(source, base / source.name)
    if not ctx.includes(ctx.source / "case.json"):
        raise ValueError("Include the investigation question in case.json")
    publish(base / "rtl2spec.json", dict(files=list(sources), include_dirs=[], defines={}, parameters={}))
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
    for unit, name in index["inputs"].items():
        if (
            Path(unit).name != unit
            or sha256(file(root, f"inputs/{dut}/{unit}").read_bytes()).hexdigest() != index["sha256"][name]
        ):
            raise ValueError("The extracted source differs from the selected case")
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
