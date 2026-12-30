"""Source-anchored RCA stages. These decisions cannot publish an engineering fix."""

from collections import Counter
from hashlib import sha256
from pathlib import Path
import re

from ucagent import Checker

from .indexed import AXES, must, read

VOTERS = ("initial_a", "initial_b", "initial_c")
STAGES = ("split", *VOTERS, "investigate", "counter", "merge")
VERDICTS = ("rtl", "test", "refuted", "unknown")
EVIDENCE = {"driver": "rtl", "obligation": "independent_spec", "condition": "test", "consumer": "consumer"}
LABEL = re.compile(r"([DRSTU][1-9][0-9]*)L([1-9][0-9]*)")


def anchors(name, text):
    """Use physical report boundaries, ignoring headings inside code and prose rewording by a model."""
    lines = text.splitlines()
    headings, explicit = [], []
    fence = None
    for line, value in enumerate(lines, 1):
        stripped = value.strip()
        if stripped.startswith(("~~~", "```")):
            if not fence or stripped.startswith(fence):
                fence = None if fence else stripped[:3]
            continue
        if fence:
            continue
        if re.match(r"^(?:[-*]\s+)?(?:<BG-|\*{0,2}(?:bug|claim|问题|缺陷)\s*[#:-]?\s*\d+)", stripped, re.I):
            explicit.append(line)
        elif re.match(r"^#{2,6}\s+\S", stripped):
            headings.append((len(stripped.split()[0]), line))
    level = 3 if any(k == 3 for k, _ in headings) else min((k for k, _ in headings), default=None)
    starts = explicit or [line for k, line in headings if k == level]
    if not starts and any(x.strip() for x in lines):
        starts = [1]
    for first, end in zip(starts, starts[1:] + [len(lines) + 1]):
        body = "\n".join(lines[first - 1 : end - 1])
        identity = sha256(f"{name}\0{first}\0{end}\0{body}".encode()).hexdigest()
        yield "C" + identity[:12], dict(first=first, last=end - 1, sha256=identity)


def _shape(value, fields):
    must(isinstance(value, dict) and set(value) == set(fields), "Expected only " + ", ".join(fields))


def _text(value):
    must(isinstance(value, str) and value.strip() and len(value) <= 3000, "Expected concise nonempty text")


def validate(root, stage):
    """Check real source lines, exact scope, independent inputs and the requested artifact format."""
    root = Path(root).resolve()
    must(stage in STAGES, "Unexpected RCA stage")
    entry = read(root, "claim.json")
    index = read(root, "evidence/index.json")
    anchors_by_id = entry["members"]
    must(anchors_by_id and entry["confirmation_eligible"] is False, "Empty or elevated review")
    output = read(root, f"rca_output/{stage}.json")
    nodes = read(root, "evidence/nodes.json")
    sources, used = {}, []

    def citations(member, refs, *, permit_empty=False):
        must(
            isinstance(refs, list)
            and (refs or permit_empty)
            and all(isinstance(r, str) for r in refs)
            and len(set(refs)) == len(refs),
            "Use distinct source line IDs",
        )
        for ref in refs:
            match = LABEL.fullmatch(ref)
            must(match and match[1] in index, f"Unknown citation {ref}")
            label, line = match[1], int(match[2])
            source = index[label]
            if label not in sources:
                path = root / source["file"]
                must(
                    path.is_relative_to(root) and path.resolve(strict=True) == path,
                    "Unexpected evidence path",
                )
                raw = path.read_bytes()
                must(sha256(raw).hexdigest() == source["sha256"], f"Changed source {label}")
                sources[label] = raw.decode().splitlines()
            lines = sources[label]
            must(line <= len(lines) and lines[line - 1].strip(), f"Missing source line {ref}")
            if source["kind"] == "report":
                anchor = anchors_by_id[member]
                must(
                    anchor["source"] == label and anchor["first"] <= line <= anchor["last"],
                    f"{ref} belongs to a different allegation",
                )
            used.append((member, ref))

    if stage in ("counter", "merge"):
        _shape(output, ("groups",))
        groups = output["groups"]
        must(isinstance(groups, list) and groups, "Supply nonempty groups")
        covered = set()
        for row in groups:
            _shape(row, ("members", "axes", "counterexample", "limits"))
            members = row["members"]
            must(
                isinstance(members, list)
                and members
                and all(isinstance(m, str) for m in members)
                and len(members) == len(set(members))
                and set(members) <= anchors_by_id.keys() - covered,
                "Foreign, repeated or empty group member",
            )
            covered.update(members)
            _text(row["counterexample"])
            _text(row["limits"])
            _shape(row["axes"], AXES)
            for axis in row["axes"].values():
                _shape(axis, ("match", "basis", "refs"))
                must(axis["match"] in ("same", "different", "unknown"), "Choose same, different or unknown")
                _text(axis["basis"])
                _shape(axis["refs"], members)
                for member, refs in axis["refs"].items():
                    citations(member, refs, permit_empty=axis["match"] == "unknown")
        must(covered == set(anchors_by_id), "Missing member in root grouping")
    else:
        _shape(output, ("parts",))
        _shape(output["parts"], anchors_by_id)
        for member, row in output["parts"].items():
            if stage == "split":
                _shape(row, ("claim", "condition", "nodes", "refs"))
                _text(row["claim"])
                _text(row["condition"])
                tests = row["nodes"]
                must(
                    isinstance(tests, list)
                    and all(isinstance(n, str) and n in nodes for n in tests)
                    and len(set(tests)) == len(tests),
                    "Use exact, unique nodes from evidence/nodes.json",
                )
            elif stage in VOTERS:
                _shape(row, ("verdict", "basis", "falsifier", "refs"))
                must(row["verdict"] in VERDICTS, "Choose rtl, test, refuted or unknown")
                _text(row["basis"])
                _text(row["falsifier"])
            else:
                _shape(row, ("observation", "alternative", "limits", "refs"))
                for field in ("observation", "alternative", "limits"):
                    _text(row[field])
            citations(member, row["refs"])
            if stage == "split":
                must(any(ref.startswith("D") for ref in row["refs"]), "Cite the original allegation")
    return dict(
        stage=stage,
        members=len(anchors_by_id),
        references=len(used),
        distinct=len(set(used)),
        citations=used,
        confirmation_eligible=False,
    )


def reconcile(root, dynamics):
    """Keep the original votes. Missing inputs and differences reduce, never increase, the verdict."""
    root = Path(root)
    index = read(root, "evidence/index.json")
    docs = {s: read(root, f"rca_output/{s}.json") for s in STAGES}
    facts = docs["split"]["parts"]
    votes = {k: dict(Counter(docs[r]["parts"][k]["verdict"] for r in VOTERS)) for k in facts}
    others = {frozenset(x["members"]): x for x in docs["counter"]["groups"]}
    groups = []
    for row in docs["merge"]["groups"]:
        ids = row["members"]
        other = others.get(frozenset(ids))
        gaps = set()
        if other is None:
            gaps.add("different_members")
        for axis, kind in EVIDENCE.items():
            for view in (row, other):
                if view is None:
                    continue
                claim = view["axes"][axis]
                if claim["match"] != "same":
                    gaps.add(axis + "_" + claim["match"])
                for m in ids:
                    refs = claim["refs"][m]
                    if not any(index[LABEL.fullmatch(ref)[1]]["kind"] == kind for ref in refs):
                        gaps.add("missing_" + kind)
        if any(votes[m].get("rtl", 0) < 2 for m in ids):
            gaps.add("no_rtl_majority")
        if any(not facts[m]["nodes"] for m in ids):
            gaps.add("no_failure_link")
        linked = {node for m in ids for node in facts[m]["nodes"]}
        observed = {run["node"] for run in dynamics["runs"].values() if run["status"] == "FAIL"}
        if not linked or not linked <= observed:
            gaps.add("unreproduced_trigger")
        if not dynamics["numeric_windows"] and linked:
            gaps.add("no_numeric_window")
        groups.append(
            dict(
                members=sorted(ids),
                nodes=sorted(linked),
                gaps=sorted(gaps),
                status="unresolved" if gaps else "same_scope_needs_engineering_review",
                confirmation_eligible=False,
            )
        )
    return dict(parts=facts, votes=votes, groups=groups, confirmation_eligible=False)


class RCAReviewChecker(Checker):
    """Validate the current role without executing model-selected tools."""

    def __init__(self, phase, **kwargs):
        super().__init__()
        self.phase = phase

    def do_check(self, timeout=0, **kwargs):
        """Validate the role's source references and exact list of claim IDs."""
        try:
            info = validate(self.workspace, self.phase)
            info.pop("citations")
            return True, info
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            return False, dict(
                error_code="RCA_REVIEW_INVALID",
                error=str(exc)[:400],
                artifact=f"rca_output/{self.phase}.json",
                next_action="Read claim.json and evidence/map.tsv and correct only this stage's file.",
            )
