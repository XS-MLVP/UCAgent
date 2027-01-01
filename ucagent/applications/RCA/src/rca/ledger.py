"""Recompute independent ballot, follow-up and grouping outcomes from a pinned evidence ledger."""

from collections import Counter
from typing import Literal
from pathlib import Path

from pydantic import Field

from .group import Name
from .history import Digest, Label, Panel, Section, Series, statistics
from .review import Record, file, read
from .series import rounds
from .tasks import ArtifactChecker, require_multi


class FollowUp(Record):
    obligation: Literal["allowed", "violated", "unspecified", "inapplicable", "conflicting"]
    test: Literal["valid", "invalid", "unknown"]


class Item(Record):
    atom: Name
    votes: dict[Name, Label | None] = Field(min_length=3, max_length=3)
    reassessment: list[FollowUp | None] | None = Field(default=None, min_length=2, max_length=2)


class Action(Record):
    tool: Literal["picker", "finish", "trace", "sources", "rejected"]
    difference: bool | None = None
    builds: int | None = Field(default=None, ge=0)


class Packet(Record):
    section: Name
    origin: Digest
    members: dict[Name, Item] = Field(min_length=1)
    citations: dict[Name, Literal["verified", "needs_citation", "blocked", "located"]] = Field(
        min_length=3, max_length=3
    )
    gaps: list[Name]
    actions: list[Action]


Match = Literal["same", "different", "unknown"]


class Axes(Record):
    driver: Match
    obligation: Match
    trigger: Match
    consumer: Match


class Group(Record):
    members: list[Name] = Field(min_length=1)
    assigned: bool = True
    comparison: list[Axes] | None = Field(default=None, min_length=2, max_length=2)
    gap: Literal["not_run", "invalid_citations"] | None = None


class Batch(Record):
    dut: Name
    number: int
    reports: dict[Name, Digest] = Field(min_length=1)
    packets: list[Packet] = Field(min_length=1)
    groups: list[Group] = Field(min_length=1)
    families: dict[Name, dict[Name, list[str]]]


class Manifest(Record):
    format: Literal["rca-ledger-v1"]
    anchor: Digest
    rounds: int
    units: list[Name] = Field(min_length=1)
    batches: dict[str, Digest] = Field(min_length=1)


def manifest(root, expected=None):
    index, version = read(root, "archive.json", Manifest)
    if expected is not None and expected != version:
        raise ValueError("The archive differs from its independently retained digest")
    keys = {f"{i}/{dut}" for i in range(1, rounds(index.rounds) + 1) for dut in index.units}
    if (
        len(set(index.units)) != len(index.units)
        or keys != index.batches.keys()
        or len(set(index.batches.values())) != len(keys)
    ):
        raise ValueError("Expected one distinct batch per DUT and round")
    return index, version


def prepare_audit(ctx):
    """Select only the manifest and its content-addressed public ballot files."""
    index, _ = manifest(ctx.source)
    for path in ("archive.json", "records", "rca_output"):
        target = ctx.workspace / path
        if target.is_symlink() or target.exists() and (not target.is_dir() or any(target.iterdir())):
            raise ValueError("Audit requires a fresh output view")
    for name in ["archive.json", *(f"records/{key}.json" for key in index.batches.values())]:
        path = file(ctx.source, name)
        if not ctx.includes(path):
            raise ValueError("Select every registered batch")
        ctx.copy(path, ctx.workspace / name)


def configure_audit(cfg, context):
    require_multi(cfg, context)
    index, version = manifest(Path(context["WORKSPACE"]).resolve())
    if cfg.get_value("runtime_options.rca_archive_sha256") != version:
        raise ValueError(
            "Pin archive.json before launch with --override runtime_options.rca_archive_sha256=SHA256"
        )
    if cfg.get_value("runtime_options.rca_rounds") not in (None, index.rounds):
        raise ValueError("The registered archive fixes the number of rounds")
    return {}


def followup(counts, initial, pair):
    counts["reassessed"] += 1
    if None in pair:
        counts["review_citation_gap"] += 1
        obligations, tests = set(), set()
    else:
        obligations = {r.obligation for r in pair}
        tests = {r.test for r in pair}
    status = "unresolved"
    if "conflicting" in obligations or len(obligations) > 1:
        status = "conflict"
    elif obligations in ({"violated"}, {"allowed"}):
        status = "needs_signed_audit"
        counts["shared_" + next(iter(obligations))] += 1
    counts["reassessment_" + status] += 1
    counts["test_disagreement"] += int(len(tests) > 1)
    counts["test_unknown"] += int("unknown" in tests)
    counts["unknown_obligation"] += int(bool(obligations & {"unspecified", "inapplicable"}))
    if initial == "rtl":
        counts["initial_rtl_reassessed"] += 1
        category = (
            next(iter(obligations)) if len(obligations) == 1 else ("disagreement" if obligations else "gap")
        )
        counts["initial_rtl_" + category] += 1
    return status


def align(counts, group):
    if group.gap:
        if group.comparison:
            raise ValueError("A rejected comparison cannot also have votes")
        counts["alignment_gap"] += 1
        if group.gap == "invalid_citations":
            counts["alignment_invalid_member_citations"] += 1
        return "unresolved"
    if not group.comparison:
        return None
    a, b = (v.model_dump() for v in group.comparison)
    matches = {k: a[k] if a[k] == b[k] else "disagreement" for k in a}
    counts.update(("condition" if k == "trigger" else k) + "_" + v for k, v in matches.items())
    if "different" in matches.values():
        return "separate_scopes"
    return "same_scope_needs_engineering_review" if set(matches.values()) == {"same"} else "unresolved"


def batch_result(batch):
    """Classifications are derived from votes, never read from aggregate counters."""
    counts = Counter(packets=len(batch.packets))
    claims = {name: {} for name in batch.reports}
    results, opposed, assigned, origins = {}, set(), set(), set()
    for packet in batch.packets:
        if (
            packet.origin in origins
            or packet.section not in claims
            or len(set(packet.gaps)) != len(packet.gaps)
        ):
            raise ValueError("Duplicate or unregistered packet")
        origins.add(packet.origin)
        for status in packet.citations.values():
            counts["citation_" + ("needs_citation" if status == "located" else status)] += 1
            if status in ("located", "needs_citation"):
                counts["locator_requests"] += 1
                counts["locator_verified"] += int(status == "located")
        if packet.gaps:
            counts["triggered"] += 1
            counts.update("trigger_" + g for g in packet.gaps)
        for step in packet.actions:
            if (
                not packet.gaps
                or (step.difference is not None) != (step.tool == "picker")
                or (step.builds is not None) != (step.tool == "sources")
            ):
                raise ValueError("Invalid or unbound evidence action")
            counts["tool_" + step.tool] += 1
            if step.difference:
                counts["picker_with_difference"] += 1
            if step.builds is not None:
                counts["attested_builds"] += step.builds
        computed = set()
        for member, item in packet.members.items():
            if (
                member in results
                or item.atom in claims[packet.section]
                or item.votes.keys() != packet.citations.keys()
                or bool(packet.gaps) != (item.reassessment is not None)
            ):
                raise ValueError("Missing or duplicated independent assessment or follow-up")
            votes = Counter(label for label in item.votes.values() if label is not None)
            initial = next((v for v, n in votes.items() if n >= 2), "open")
            if "rtl" in votes and {"refuted", "test"} & votes.keys():
                opposed.add(member)
                computed.add("opposing_votes")
            if initial == "open":
                computed.add("unresolved_part")
            if sum(votes.values()) < 2:
                computed.add("no_quorum")
            if sum(votes.values()) < 3:
                computed.add("invalid_evidence")
            claims[packet.section][item.atom] = initial
            counts["low_quorum"] += int(sum(votes.values()) < 2)
            counts["occurrences"] += 1
            counts["model_" + initial] += 1
            counts["publication_not_supplied"] += 1
            results[member] = dict(
                initial=initial,
                reassessed=followup(counts, initial, item.reassessment) if item.reassessment else None,
            )
        if computed != set(packet.gaps) & {
            "no_quorum",
            "invalid_evidence",
            "opposing_votes",
            "unresolved_part",
        }:
            raise ValueError("Vote-derived investigation triggers disagree with the supplied record")
    counts["distinct_atoms"] = len(results)
    comparisons = []
    for group in batch.groups:
        ids = set(group.members)
        if (
            len(ids) != len(group.members)
            or ids & assigned
            or not ids <= results.keys()
            or not group.assigned
            and (group.comparison or group.gap)
        ):
            raise ValueError("Missing or duplicated group membership")
        assigned.update(ids)
        values = {results[i]["initial"] for i in ids}
        state = "unassigned"
        if group.assigned:
            counts["groups"] += 1
            conflict = bool(opposed & ids or "rtl" in values and values & {"refuted", "test"})
            state = "conflict" if conflict else "unresolved" if "open" in values else "review_scope"
        counts["group_" + state] += 1
        decision = align(counts, group)
        if decision:
            counts["compared"] += 1
            counts["alignment_" + decision] += 1
        comparisons.append(dict(members=group.members, status=state, alignment=decision))
    if assigned != results.keys() or not all(claims.values()):
        raise ValueError("Missing claim or report")
    return dict(counts=dict(counts), members=results, groups=comparisons), claims


def audit(root, dut, *, expected=None):
    if not expected:
        raise ValueError("Pin the manifest independently before replay")
    index, version = manifest(root, expected)
    total = Counter()
    batches = {}
    panels = []
    for i in range(1, index.rounds + 1):
        sections, families = {}, {}
        for unit in index.units:
            name = f"{i}/{unit}"
            ref = index.batches[name]
            batch, actual = read(root, f"records/{ref}.json", Batch)
            if actual != ref or batch.dut != unit or batch.number != i:
                raise ValueError("Batch does not match its manifest identity")
            result, claims = batch_result(batch)
            batches[name] = result
            total.update(result["counts"])
            for section, labels in claims.items():
                sections[unit + "/" + section] = Section(source=batch.reports[section], claims=labels)
            for family, members in batch.families.items():
                families[unit + "/" + family] = {unit + "/" + s: ids for s, ids in members.items()}
        panels.append(Panel(number=i, sections=sections, families=families))
    series = statistics(Series(format="rca-series-v1", rounds=panels))
    return dict(
        dut=dut,
        manifest=version,
        anchor=index.anchor,
        batches=batches,
        totals=dict(total),
        stability=series,
        scope="public_decision_evidence",
        engineering_approval=False,
    )


class AuditChecker(ArtifactChecker):
    """Recompute all decisions from a pinned, read-only ledger."""

    def __init__(self, dut, cfg=None, **kwargs):
        super().__init__(dut)
        self.expected = cfg.get_value("runtime_options.rca_archive_sha256", None) if cfg is not None else None

    def assess(self, root, dut):
        if not self.expected:
            raise ValueError("Missing archive digest")
        return audit(root, dut, expected=self.expected)

    def preview(self, result):
        return dict(
            totals=result["totals"],
            mean_jaccard=result["stability"]["mean_jaccard"],
            batches=len(result["batches"]),
            scope=result["scope"],
        )
