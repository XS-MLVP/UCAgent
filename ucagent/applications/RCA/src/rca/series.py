"""Recompute review stability from application outputs, independent of task history."""

from collections import Counter
from itertools import combinations
from pathlib import Path
import json

from .review import AXES, ROLES, _unique, assess, file, load_case


def rounds(value):
    if type(value) is not int or value not in (1, 3):
        raise ValueError("rca_rounds must be 1 (standard) or 3 (stability study)")
    return value


def role_names(count, index):
    if type(index) is not int or not 1 <= index <= rounds(count):
        raise ValueError("Invalid round number")
    return {name if count == 1 else f"r{index}_{name}": name for name in ROLES}


def overlap(left, right):
    union = left | right
    return dict(
        intersection=len(left & right),
        union=len(union),
        jaccard=len(left & right) / len(union) if union else None,
        only_left=sorted(left - right),
        only_right=sorted(right - left),
    )


def study(root, dut, count):
    """A round is a full independent panel. Empty sets carry no similarity claim."""
    count = rounds(count)
    names = [role_names(count, n) for n in range(1, count + 1)]
    expected = {f"{name}.json" for group in names for name in group}
    folder = root / "rca_output"
    actual = {path.name for path in folder.iterdir()} - {"summary.json"}
    if actual != expected:
        raise ValueError("Unexpected, mixed or missing review artifacts")
    reports = [assess(root, dut, roles=group) for group in names]
    if count == 1:
        return reports[0]
    if len({r["packet"] for r in reports}) != 1:
        raise ValueError("Review inputs changed between panels")
    measures = []
    for a, b in combinations(range(count), 2):
        left, right = [r["agreement"] for r in (reports[a], reports[b])]
        positive = [
            {axis for axis, (_, yes, _) in AXES.items() if current[axis] == yes} for current in (left, right)
        ]
        measures.append(
            dict(
                rounds=[a + 1, b + 1],
                changed=[k for k in AXES if left[k] != right[k]],
                supported_axes=overlap(*positive),
            )
        )
    return dict(
        dut=dut,
        packet=reports[0]["packet"],
        rounds=reports,
        dispositions=dict(Counter(r["disposition"] for r in reports)),
        comparisons=measures,
        reproduction="not_verified",
        repair="not_tested",
    )


def replay_review(root, *, expected_rounds=None):
    """Read the published result and recompute all votes from exact source lines."""
    root = Path(root).absolute()
    path = file(root, "rca_output/summary.json")
    saved = json.loads(path.read_bytes(), object_pairs_hook=_unique)
    count = 3 if "rounds" in saved else 1
    if expected_rounds is not None and rounds(expected_rounds) != count:
        raise ValueError("Round count mismatch")
    load_case(root, saved["dut"])
    report = study(root, saved["dut"], count)
    if json.dumps(saved, sort_keys=True, allow_nan=False) != json.dumps(
        report, sort_keys=True, allow_nan=False
    ):
        raise ValueError("The published review differs from the verified evidence")
    return report
