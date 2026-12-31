"""Compare named reports without expanding shared evidence into task prompts."""

from hashlib import sha256
import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from .review import (
    _unique,
    AXES,
    Case,
    Citation,
    Record,
    check_refs,
    file,
    load_case,
    publish,
    read,
    snapshot,
)
from .tasks import ArtifactChecker, Task, install, require_multi


Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]


class Selection(Record):
    dut: str
    members: list[Name] = Field(min_length=2)
    shared_evidence: bool = False


class Catalog(Record):
    dut: str
    reports: dict[Name, Case] = Field(min_length=2)
    sha256: dict[str, str]
    original_names: dict[str, str] = Field(default_factory=dict)


class Comparison(Record):
    state: Literal["same", "different", "unknown"]
    basis: str
    refs: dict[Name, list[Citation]]


class Cluster(Record):
    members: list[Name] = Field(min_length=1)
    findings: dict[str, Comparison]
    counterexample: str


class Partition(Record):
    role: str
    packet: str
    groups: list[Cluster]
    supplement: str | None = None


def prepare_group(ctx):
    """Import just the report titles and evidence. One staged file per content digest."""
    spec, _ = read(ctx.source, "group.json", Selection)
    if spec.dut != ctx.dut_name or len(set(spec.members)) != len(spec.members):
        raise ValueError("Select unique report directories for the same DUT")
    if not ctx.includes(ctx.source / "group.json"):
        raise ValueError("Include group.json")
    for name in ("catalog.json", "packet.json", "evidence", "rca_output"):
        path = ctx.workspace / name
        if path.is_symlink() or path.exists() and (not path.is_dir() or any(path.iterdir())):
            raise ValueError("Use a fresh group workspace")
    staged, hashes, reports, originals = {}, {}, {}, set()
    original_names = {}
    for member in spec.members:
        root = ctx.source / member
        evidence = ctx.source if spec.shared_evidence else root
        case, version = load_case(root, ctx.dut_name, evidence_root=evidence)
        index, _ = snapshot(evidence, case, version)
        if index["packet"] in originals or not ctx.includes(root / "case.json"):
            raise ValueError("Select distinct, complete reports")
        originals.add(index["packet"])
        sources = {}
        for name, kind in sorted(case.sources.items()):
            source = evidence / name
            if not ctx.includes(source):
                raise ValueError("Select every declared source")
            digest = index["sha256"][name]
            if digest not in staged:
                alias = f"evidence/source{len(staged) + 1}.txt"
                staged[digest] = alias
                hashes[alias] = digest
                original_names[alias] = name
                ctx.copy(source, ctx.workspace / alias)
            sources[staged[digest]] = kind
        reports[member] = case.model_copy(update=dict(sources=sources))
    catalog = Catalog(dut=ctx.dut_name, reports=reports, sha256=hashes, original_names=original_names)
    publish(ctx.workspace / "catalog.json", catalog.model_dump())
    _, digest, _ = inventory(ctx.workspace, ctx.dut_name)
    publish(ctx.workspace / "packet.json", {"packet": digest})


def inventory(root, dut):
    catalog, digest = read(root, "catalog.json", Catalog)
    kinds, lines = {}, {}
    for case in catalog.reports.values():
        if case.dut != dut or catalog.dut != dut or "rtl" not in case.sources.values():
            raise ValueError("Each report needs RTL for the requested DUT")
        for name, kind in case.sources.items():
            if kinds.setdefault(name, kind) != kind:
                raise ValueError("Shared evidence cannot acquire a second source kind")
    if (
        (catalog.original_names and catalog.original_names.keys() != kinds.keys())
        or kinds.keys() != catalog.sha256.keys()
        or len(set(catalog.sha256.values())) != len(kinds)
        or set(kinds) != {f"evidence/source{i + 1}.txt" for i in range(len(kinds))}
    ):
        raise ValueError("Changed group inventory")
    for name, expected in catalog.sha256.items():
        raw = file(root, name).read_bytes()
        if sha256(raw).hexdigest() != expected:
            raise ValueError("Changed group evidence")
        lines[name] = raw.decode("utf-8").splitlines()
    return catalog, digest, lines


PROFILES = {
    "analyst": "Propose a partition by common causal mechanism.",
    "skeptic": "Independently partition the reports. Seek disproof of every proposed common cause.",
}


def configure_group(cfg, context, *, active=False):
    require_multi(cfg, context, "ut_project" if active else "rca_output")
    catalog, _, _ = inventory(Path(context["WORKSPACE"]).resolve(), context["DUT"])
    prompt = (
        "Read packet.json and catalog.json. Inspect shared source lines on demand. "
        "If present, original_names is descriptive. Open and cite the numbered evidence/source files. "
        "Use their actual file line numbers, including for numbered excerpts. Context and dependency files are supplementary. Use SearchText and small ReadTextFile start/count ranges for long records. "
        "Use only these top-level keys: role, packet (digest from packet.json), groups (array). "
        "Each group needs members (array of report IDs), counterexample (falsifiable alternative), "
        "and findings with exactly driver (rtl), obligation (requirement), trigger (observation), "
        "consumer (consumer). Each finding has state (same, different, unknown), basis (reason), "
        "refs (object mapping EVERY member ID in this group to an array of citations). "
        "A citation has path from catalog, line (one-based) and quote (exact full line, trimmed). "
        "For same or different cite each member's required kind. For same driver cite a common RTL line. "
        "If evidence is missing use unknown and an empty array per member. Driver always needs RTL citations. "
        "Use each report ID once. Singletons still need all four axes. Do not infer a requirement from RTL."
    )
    inputs = ["catalog.json", "packet.json", *sorted(catalog.sha256)]
    keys = ("role", "packet", "groups")
    if active:
        inputs.append("supplement.json")
        keys += ("supplement",)
        prompt += (
            " Also read supplement.json for the independently verified observations. "
            "Add a fourth top-level key supplement with its exact digest from that file. "
            "Evaluate those facts in your reasoning. Cite original lines for each axis. "
            "Supplementary implementation facts do not establish requirements."
        )
    tasks = {k: Task(v, prompt, keys) for k, v in PROFILES.items()}
    return install(cfg, {"group": (inputs, tasks)})


def assess_group(root, dut, *, supplement=None):
    """An exact shared partition and matching positive anchors are required for each candidate."""
    catalog, digest, lines = inventory(root, dut)
    if json.loads(file(root, "packet.json").read_bytes(), object_pairs_hook=_unique) != {"packet": digest}:
        raise ValueError("Changed group packet")
    hashes, accepted = {}, {}
    for role in PROFILES:
        name = f"rca_output/{role}.json"
        row, hashes[role] = read(root, name, Partition)
        selected = [key for cluster in row.groups for key in cluster.members]
        if (
            row.packet != digest
            or row.role != role
            or row.supplement != supplement
            or sorted(selected) != sorted(catalog.reports)
        ):
            raise ValueError(f"{name}: check packet, role and exact report partition")
        accepted[role] = {}
        for cluster in row.groups:
            ids = tuple(sorted(cluster.members))
            if cluster.findings.keys() != AXES.keys():
                raise ValueError(f"{name}: compare four axes for each group")
            for axis, finding in cluster.findings.items():
                if sorted(finding.refs) != list(ids):
                    raise ValueError(f"{name}: map refs to every member of this group")
                for member, refs in finding.refs.items():
                    sources = catalog.reports[member].sources
                    check_refs(refs, lines, sources, axis, name, finding.state != "unknown")
            drivers = cluster.findings["driver"]
            shared = set.intersection(
                *[
                    {(r.path, r.line) for r in refs if catalog.reports[m].sources[r.path] == "rtl"}
                    for m, refs in drivers.refs.items()
                ]
            )
            if len(ids) > 1 and all(f.state == "same" for f in cluster.findings.values()):
                if not shared:
                    raise ValueError(f"{name}: same driver needs a common RTL anchor")
                accepted[role][ids] = shared
    a, b = accepted.values()
    common = [list(ids) for ids in sorted(a.keys() & b.keys()) if a[ids] & b[ids]]
    unresolved = sorted(set(catalog.reports) - {key for ids in common for key in ids})
    return dict(
        dut=dut,
        packet=digest,
        opinions=hashes,
        candidate_groups=common,
        unresolved=unresolved,
        disposition="engineering_review_required",
        evidence_files=len(lines),
    )


class GroupChecker(ArtifactChecker):
    """Publish only exact agreement. Do not infer transitive matches."""

    assess = staticmethod(assess_group)
