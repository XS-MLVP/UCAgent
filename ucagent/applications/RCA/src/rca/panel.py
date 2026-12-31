"""Index original reports, verify the scope of every split and count independently cited panel votes."""

from collections import Counter
from hashlib import sha256
import json

from pydantic import Field

from .group import measurement_view, Catalog, Name, check_observed_refs, inventory as catalog_inventory
from .inquiry import prepare_sources
from .proposal import read_json
from .review import (
    AXES,
    ROLES,
    Case,
    Finding,
    Record,
    SourceKind,
    agreement_for,
    count_findings,
    file,
    publish,
    read,
    selected_file,
    write_once,
)
from .trial import digest, inventory, prepare_trial


class Analysis(Record):
    dut: str = Field(pattern=r"^[A-Za-z_][A-Za-z_0-9]*$")
    reports: dict[Name, str] = Field(min_length=1)
    sources: dict[str, SourceKind]
    nodes: dict[Name, str] = Field(default_factory=dict)
    evidence_by_report: dict[Name, list[str]] = Field(default_factory=dict)
    probe: bool = False
    handshake: list[str] | None = Field(default=None, min_length=2, max_length=2)


class Claim(Record):
    report: Name
    start: int = Field(ge=1)
    end: int = Field(ge=1)
    claim: str


class Split(Record):
    role: str
    packet: str
    claims: list[Claim] = Field(min_length=1)


class Assessment(Record):
    findings: dict[str, Finding]
    counterexample: str


class Panel(Record):
    role: str
    supplement: str | None = None
    packet: str
    claims: dict[Name, Assessment]


def fingerprint(data):
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def intake(root, dut):
    spec, version = read(root, "analysis.json", Analysis)
    if spec.dut != dut or "rtl" not in spec.sources.values() or not spec.nodes.keys() <= spec.reports.keys():
        raise ValueError("Select the same DUT, an RTL source and only registered reports")
    hashes = {"analysis.json": version}
    for folder, names in (("reports", spec.reports.values()), ("evidence", spec.sources)):
        for name in names:
            raw = selected_file(root, name, folder).read_bytes()
            if not raw.decode().strip() or b"\0" in raw or name in hashes:
                raise ValueError("Use unique paths to nonempty UTF-8 reports and evidence")
            hashes[name] = sha256(raw).hexdigest()
    if len(set(hashes.values())) != len(hashes):
        raise ValueError("Use one indexed copy of each distinct report and source")
    if spec.evidence_by_report:
        if (
            spec.evidence_by_report.keys() != spec.reports.keys()
            or {s for v in spec.evidence_by_report.values() for s in v} != spec.sources.keys()
        ):
            raise ValueError("The evidence selection must cover the registered reports and sources")
        for selected in spec.evidence_by_report.values():
            if len(selected) != len(set(selected)) or not any(spec.sources[n] == "rtl" for n in selected):
                raise ValueError("Each report needs an unambiguous RTL selection")
    trial = None
    if (root / "trial.json").exists():
        trial, tests = inventory(root, dut)
        if tests[trial.source] not in {hashes[n] for n, k in spec.sources.items() if k == "rtl"}:
            raise ValueError("The trial must compile the same top as the report collection")
        if not set(spec.nodes.values()) <= set([trial.target, *trial.related]):
            raise ValueError("Report links must identify registered failure nodes")
        if spec.handshake and trial.qualifier:
            raise ValueError("Select either handshake response or qualified payload evidence")
        if spec.probe and trial.target not in spec.nodes.values():
            raise ValueError("Link the target to an original report before requesting an intervention")
        hashes.update(tests)
    elif spec.probe or spec.nodes or spec.handshake:
        raise ValueError("Simulation or intervention requires trial.json and registered inputs")
    if spec.handshake and (not spec.probe or len(set(spec.handshake)) != 2):
        raise ValueError("Register distinct valid and ready signals only with an intervention")
    return spec, dict(packet=fingerprint(hashes), reports=spec.reports, sha256=hashes, trial=bool(trial))


def prepare_analysis(ctx):
    """A native launch accepts only a named Markdown set and optional trial selection."""
    spec, index = intake(ctx.source, ctx.dut_name)
    for name in ("analysis.json", "reports", "evidence", "rounds", "rca_output", "intake.json"):
        path = ctx.workspace / name
        if path.is_symlink() or path.exists() and (not path.is_dir() or any(path.iterdir())):
            raise ValueError("Select a fresh analysis workspace")
    if index["trial"]:
        prepare_trial(ctx, index="trial-inputs.json")
    for name in ["analysis.json", *spec.reports.values(), *spec.sources]:
        if not ctx.includes(ctx.source / name):
            raise ValueError("Include all selected reports and evidence")
        ctx.copy(ctx.source / name, ctx.workspace / name)
    if intake(ctx.workspace, ctx.dut_name)[1] != index:
        raise ValueError("Analysis inputs changed during staging")
    publish(ctx.workspace / "intake.json", index)


def sources(spec):
    return {f"evidence/source{i}.txt": name for i, name in enumerate(sorted(spec.sources), 1)}


def split_claims(root, spec, index, number):
    """Bind identifiers to this round only. Across rounds compare original document identities."""
    role = f"r{number}_split"
    row, version = read(root, f"rca_output/{role}.json", Split)
    if row.role != role or row.packet != index["packet"]:
        raise ValueError("Check the original intake digest and split role")
    documents = {name: file(root, path).read_text().splitlines() for name, path in spec.reports.items()}
    remaining = {name: set(range(1, len(lines) + 1)) for name, lines in documents.items()}
    counts = Counter()
    claims, seen = {}, set()
    for item in row.claims:
        key = (item.report, item.claim)
        if (
            item.report not in remaining
            or key in seen
            or item.start > item.end
            or item.end > len(documents[item.report])
            or not any(line.strip() for line in documents[item.report][item.start - 1 : item.end])
        ):
            raise ValueError("Duplicate claim or invalid original report range")
        seen.add(key)
        remaining[item.report].difference_update(range(item.start, item.end + 1))
        counts[item.report] += 1
        claims[f"{item.report}-{counts[item.report]}"] = item
    for name, path in spec.reports.items():
        lines = documents[name]
        if any(lines[n - 1].strip() for n in remaining[name]):
            raise ValueError(f"Uncovered original text in {name}. Include headings in the cited ranges.")
    aliases = sources(spec)

    def kinds(report):
        names = spec.evidence_by_report.get(report, spec.sources)
        return {a: spec.sources[n] for a, n in aliases.items() if n in names}

    catalog = Catalog(
        dut=spec.dut,
        nodes={k: spec.nodes[c.report] for k, c in claims.items() if c.report in spec.nodes},
        selection=fingerprint([index["packet"], number, version]),
        reports={
            key: Case(dut=spec.dut, claim=c.claim, sources=kinds(c.report)) for key, c in claims.items()
        },
        sha256={a: index["sha256"][n] for a, n in aliases.items()},
        original_names=aliases,
    )
    return catalog, dict(split=version, claims={k: c.model_dump() for k, c in claims.items()})


def stage_collection(root, base, catalog, index):
    """Produce a closed tool input view. Review opinions never enter this directory."""
    for alias, name in catalog.original_names.items():
        write_once(base / alias, file(root, name).read_bytes())
    publish(base / "catalog.json", catalog.model_dump())
    publish(base / "packet.json", dict(packet=digest(base / "catalog.json")))
    if index["trial"]:
        trial, hashes = inventory(root, catalog.dut)
        for name in hashes:
            write_once(base / name, file(root, name).read_bytes())
        for name in ("dut", "results", "env"):
            (base / "ut_project" / name).mkdir(exist_ok=True)
        publish(base / "trial-inputs.json", hashes)
        if trial.window():
            publish(base / "window.json", trial.window())
    prepare_sources(base, catalog.dut, resume=True)


FOLLOW_UP = {
    "reviewer": "Reassess every claim using the new facts and original sources.",
    "challenger": "Try to falsify every claim and identify the strongest competing explanation.",
}


def measured_lines(spec, split, proof):
    return measurement_view({k: spec.nodes.get(v["report"]) for k, v in split["claims"].items()}, proof)


def panel_result(root, base, dut, number, *, proof=None, observations=None):
    catalog, packet, lines = catalog_inventory(base, dut)
    if read_json(base, "packet.json") != {"packet": packet}:
        raise ValueError("Changed panel catalog")
    states = {k: {a: Counter() for a in AXES} for k in catalog.reports}
    versions = {}
    if proof:
        lines["measurements.txt"] = file(base, "measurements.txt").read_text().splitlines()
    for name in FOLLOW_UP if proof else ROLES:
        role = f"r{number}_{name}"
        row, versions[role] = read(root, f"rca_output/{role}.json", Panel)
        if (
            row.packet != packet
            or row.role != role
            or row.claims.keys() != catalog.reports.keys()
            or row.supplement != (proof["digest"] if proof else None)
        ):
            raise ValueError(f"Check the identity and complete claim inventory of {role}")
        for key, opinion in row.claims.items():
            kinds = catalog.reports[key].sources
            if observations and key in observations:
                kinds = {**kinds, "measurements.txt": "observation"}
                for finding in opinion.findings.values():
                    check_observed_refs(finding.refs, key, observations)
            count_findings(states[key], opinion.findings, kinds, lines, f"{role}/{key}")
    results = {}
    for key, votes in states.items():
        agreement, status = agreement_for(votes)
        results[key] = dict(votes=votes, agreement=agreement, disposition=status)
    return dict(packet=packet, opinions=versions, claims=results)


def gaps(panel):
    return {
        k: [axis for axis, s in row["agreement"].items() if s in ("unknown", "disputed")]
        for k, row in panel["claims"].items()
    }
