"""UCAgent-native, deterministic stage validation. No tool implementation or model calls."""

import json
from pathlib import Path
import re
from ucagent import Checker


AXES = ("driver", "obligation", "condition", "consumer")
STAGES = ("panel", "investigate", "counter", "merge")


def must(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(root, name):
    path = root / name
    must(path.resolve(strict=True) == path and path.is_relative_to(root), "Unexpected artifact path")
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def unique(items):
    values = dict(items)
    must(len(values) == len(items), "Duplicate JSON field")
    return values


def check(root, stage):
    root = Path(root).resolve()
    must(stage in STAGES, "Unknown RCA stage")
    task = read(root, "claim.json")
    people = task["members"]
    must(task["confirmation_eligible"] is False and list(AXES) == task["axes"], "Wrong scope")
    packets = {m["item"]: read(root, m["packet"]) for m in people.values()}
    data = read(root, "rca_output/" + stage + ".json")
    used = []

    def refs(member, cites):
        must(
            member in people
            and type(cites) is list
            and cites
            and all(type(x) is str for x in cites)
            and len(cites) == len(set(cites)),
            f"{member}: expected nonempty distinct reference IDs",
        )
        sources = packets[people[member]["item"]]["sources"]
        for ref in cites:
            match = re.fullmatch(r"([SRT][1-9][0-9]*)L([1-9][0-9]*)", ref)
            must(match and match[1] in sources, f"{member}/{ref}: unregistered source label")
            label, number = match.groups()
            lines = dict(sources[label]["lines"])
            must(
                lines.get(int(number), 0) > 0,
                f"{member}/{ref}: not a numbered row of this packet, consult evidence/map.tsv",
            )
            used.append((member, ref))

    def text(record, *names):
        for name in names:
            must(isinstance(record.get(name), str) and record[name].strip(), f"Missing text field {name}")

    if stage == "panel":
        must(
            set(data) == {"parts", "hypothesis", "falsifier"} and set(data["parts"]) == set(people),
            "Cover every member exactly once",
        )
        text(data, "hypothesis", "falsifier")
        for member, v in data["parts"].items():
            must(v["status"] in ("supported", "refuted", "unknown"), "Use supported/refuted/unknown")
            text(v, "basis")
            refs(member, v["refs"])
    elif stage == "investigate":
        must(
            set(data) == {"observation", "alternative", "limits", "refs"},
            "Expected observation/alternative/limits/refs",
        )
        text(data, "observation", "alternative", "limits")
        for member, cites in data["refs"].items():
            refs(member, cites)
        must(
            {people[k]["item"] for k in data["refs"]} == set(packets),
            "Cite at least one member per source packet",
        )
    else:
        must(
            set(data) == {"axes", "counterexample", "limits"} and set(data["axes"]) == set(AXES),
            "Expected axes(driver,obligation,condition,consumer), counterexample and limits",
        )
        text(data, "counterexample", "limits")
        for name, v in data["axes"].items():
            must(v["match"] in ("same", "different", "unknown"), f"{name}: invalid match")
            text(v, "basis")
            must(
                type(v["refs"]) is dict and (v["match"] == "unknown" or set(v["refs"]) == set(people)),
                f"{name}: each decisive axis must cite all members",
            )
            for member, cites in v["refs"].items():
                refs(member, cites)
        must({k for k, _ in used} == set(people), "Every member needs evidence across the four axes")
    return dict(
        stage=stage,
        references=len(used),
        distinct=len(set(used)),
        packets=len(packets),
        members=len(people),
        confirmation_eligible=False,
    )


class IndexedGroupChecker(Checker):
    """A stage cannot pass on file presence alone."""

    def __init__(self, phase, **kwargs):
        super().__init__()
        self.phase = phase

    def do_check(self, timeout=0, **kwargs):
        """核验本阶段的 JSON 结构、全部子项和证据包内原始行号。"""
        try:
            return True, check(self.workspace, self.phase)
        except (ValueError, KeyError, TypeError, OSError, AttributeError) as exc:
            return False, dict(
                error_code="RCA_EVIDENCE_MISMATCH",
                artifact="rca_output/" + self.phase + ".json",
                error=str(exc)[:400],
                next_action="Recheck evidence/map.tsv and the cited file. Repair only your own result.",
            )
