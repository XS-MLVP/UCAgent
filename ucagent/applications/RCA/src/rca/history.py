"""Replay a pinned, producer-neutral export. This does not authenticate the original experiment."""

from collections import Counter
from itertools import combinations
from typing import Annotated, Literal

from pydantic import Field

from .review import Record, read
from .series import overlap, rounds

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Label = Literal["rtl", "test", "open", "refuted"]


class Section(Record):
    source: Digest
    claims: dict[str, Label] = Field(min_length=1)


class Panel(Record):
    number: int
    sections: dict[str, Section] = Field(min_length=1)
    # One or more source sections per family, with explicit local claim IDs in each.
    families: dict[str, dict[str, list[str]]]


class Series(Record):
    format: Literal["rca-series-v1"]
    rounds: list[Panel]


def history(path, expected, count=None):
    """Compare RTL-positive sets, retaining open labels and any unallocated atoms."""
    export, digest = read(path.parent, path.name, Series)
    if digest != expected:
        raise ValueError("Pin the series with its independently retained SHA256")
    return statistics(export, count)


def statistics(export, count=None):
    """Calculate set comparisons after either label import or full ballot reconstruction."""
    if rounds(len(export.rounds)) != (rounds(count) if count is not None else len(export.rounds)):
        raise ValueError("Round count mismatch")
    baseline = export.rounds[0]
    sources = {key: row.source for key, row in baseline.sections.items()}
    ownership = {name: sorted(members) for name, members in baseline.families.items()}
    if ownership and {s for keys in ownership.values() for s in keys} != sources.keys():
        raise ValueError("Family mapping must cover the same section inventory")
    rows = []
    for number, panel in enumerate(export.rounds, 1):
        if number != panel.number or sources != {key: row.source for key, row in panel.sections.items()}:
            raise ValueError("Round order or report inventory changed")
        if ownership != {k: sorted(m) for k, m in panel.families.items()}:
            raise ValueError("Family ownership changed")
        positive = {key for key, row in panel.sections.items() if "rtl" in row.claims.values()}
        used, flagged, missing = set(), set(), set()
        for name, members in panel.families.items():
            if not members:
                raise ValueError("Empty family definition")
            labels = []
            for section, ids in members.items():
                claims = panel.sections[section].claims
                for key in ids:
                    if key not in claims or (section, key) in used:
                        raise ValueError("Missing or duplicate family claim")
                    used.add((section, key))
                    labels.append(claims[key])
            if "rtl" in labels:
                flagged.add(name)
            if not labels:
                missing.add(name)
        unassigned = sorted(
            (s, k) for s, row in panel.sections.items() for k in row.claims if (s, k) not in used
        )
        rows.append(
            dict(
                number=number,
                sections=sorted(positive),
                families=sorted(flagged),
                missing=sorted(missing),
                unassigned=unassigned,
                labels=dict(Counter(v for s in panel.sections.values() for v in s.claims.values())),
            )
        )
    comparisons = [
        dict(
            rounds=[a["number"], b["number"]],
            **{kind: overlap(set(a[kind]), set(b[kind])) for kind in ("sections", "families")},
        )
        for a, b in combinations(rows, 2)
    ]
    means = {}
    for kind in ("sections", "families"):
        scores = [pair[kind]["jaccard"] for pair in comparisons]
        means[kind] = sum(scores) / len(scores) if scores and None not in scores else None
    return dict(
        scope="exported_labels_only",
        mean_jaccard=means,
        rounds=rows,
        comparisons=comparisons,
        frequency={
            kind: {k: sum(k in row[kind] for row in rows) for k in keys}
            for kind, keys in [("sections", sources), ("families", ownership)]
        },
    )
