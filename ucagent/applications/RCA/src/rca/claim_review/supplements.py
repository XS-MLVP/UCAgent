"""Diagnostic evidence discovery and cross-report disagreement checks after the blind panel."""

from .locations import rtl_top
from collections import Counter
import hashlib
import json
import re
from urllib.parse import urlsplit

from toffee_ut.workspace.paths import direct_path, local_path, digest
from .intent import independent_statements


def discover(work, archive, unit):
    """Return candidate sources only when the entire local RTL inventory matches."""
    if not re.fullmatch(r"[A-Za-z_]\w*", unit):
        raise ValueError("Invalid DUT")
    folder = rtl_top(work,unit)+"_RTL"
    rtl = direct_path(local_path(work, folder))

    def files(root):
        return {
            str(p.relative_to(root)): digest(direct_path(p))
            for p in root.rglob("*")
            if p.suffix.lower() in {".v", ".sv", ".vh", ".svh"}
        }

    local = files(rtl)
    if not local or files(direct_path(local_path(archive, folder))) != local:
        raise ValueError("No identical RTL inventory")
    root = direct_path(local_path(archive, "ut_project/results/rca-inputs"))
    found = []
    for path in sorted(root.glob("*/plan.json")):
        plan = json.loads(direct_path(path).read_bytes())
        if not (extra := plan.get("intent_supplement")):
            continue
        if not {f"{folder}/{name}" for name in local} <= set(plan["rtl"]):
            raise ValueError("Incomplete source inventory")
        pair = {}
        for kind in ("design", "clarification"):
            src = extra[kind]
            file = direct_path(local_path(archive, src["path"]))
            url = urlsplit(src["url"])
            if (
                file.parent != path.parent
                or src["path"] not in plan["specifications"]
                or file.stat().st_size > 4_000_000
                or digest(file) != src["sha256"]
                or url.scheme != "https"
                or not url.hostname
                or url.username
                or url.query
                or url.fragment
                or not re.fullmatch("[0-9a-f]{40}", src["revision"])
                or src["revision"] not in url.path.split("/")
            ):
                raise ValueError("Unbound supplement")
            lines = file.read_text(encoding="utf-8").splitlines()
            indices = src["lines"]
            if (
                not indices
                or len(set(indices)) != len(indices)
                or any(type(i) is not int or i < 1 or i > len(lines) or not lines[i - 1].strip() for i in indices)
            ):
                raise ValueError("Invalid supplement excerpt")
            quotes = [lines[i - 1] for i in indices]
            if kind == "design" and not all(q.lstrip().startswith(("//", "/*", "*", "--")) for q in quotes):
                raise ValueError("Implementation alone cannot establish intent")
            if kind == "clarification" and file.suffix.lower() not in {".md", ".txt", ".adoc", ".rst"}:
                raise ValueError("Expected separate written clarification")
            pair[kind] = dict(sha256=src["sha256"], revision=src["revision"], lines=indices, quotes=quotes)
        if pair["design"]["sha256"] == pair["clarification"]["sha256"] or not independent_statements(
            pair["design"]["quotes"], pair["clarification"]["quotes"]
        ):
            raise ValueError("Duplicate source")
        found.append(pair)
    return dict(rtl_files=len(local), scope="matching_inventory_only", sources=found)


def check_groups(items, groups):
    parts = {f"{item['item']}-{p['i']}": p for item in items for p in item["parts"]}
    if Counter(m for g in groups for m in g["members"]) != Counter(parts.keys()):
        raise ValueError("Incomplete or duplicated group membership")
    result = []
    for g in groups:
        ids = g["members"]
        if not ids or not g["driver"].strip() or not g["obligation"].strip():
            raise ValueError("Missing causal scope")
        votes = {m: parts[m]["result"] for m in ids}
        labels = set(votes.values())
        conflict = any(parts[m]["conflict"] for m in ids) or (
            "rtl" in labels and bool(labels & {"refuted", "test"})
        )
        cross_opposition = any(
            a[0] != b[0] and {a[0], b[0]} == {"D", "S"} and va == "rtl" and vb in {"refuted", "test"}
            for a, va in votes.items()
            for b, vb in votes.items()
        )
        status = "conflict" if conflict else "unresolved" if "open" in labels else "review_scope"
        result.append(
            dict(
                members=votes,
                cross_opposition=cross_opposition,
                status=status,
                driver=g["driver"],
                obligation=g["obligation"],
                cross_report={"D", "S"} <= {m[0] for m in ids},
            )
        )
    return result


class ForeignGroupMember(ValueError):
    """All actual members occur once, but at least one group includes invented IDs."""


def validate_grouping(items, groups):
    if not isinstance(groups, list) or any(
        not isinstance(g["members"], list) or not g["members"] or not g["basis"].strip()
        or not g["driver"].strip() or not g["obligation"].strip() for g in groups
    ):
        raise ValueError("Missing group basis")
    expected = {f"{item['item']}-{p['i']}" for item in items for p in item["parts"]}
    counts = Counter(m for g in groups for m in g["members"])
    if (expected < counts.keys() and all(n == 1 for n in counts.values())
            and all(isinstance(m, str) for m in counts)):
        raise ForeignGroupMember("Unregistered group member")
    check_groups(items, groups)
    return groups


def quarantine_groups(items, groups):
    """Never infer a membership or causal claim from a contaminated group."""
    try:
        validate_grouping(items, groups)
    except ForeignGroupMember:
        pass
    else:
        raise ValueError("No foreign members to isolate")
    expected = {f"{item['item']}-{p['i']}" for item in items for p in item["parts"]}
    clean, unassigned = [], []
    for group in groups:
        if set(group["members"]) <= expected:
            clean.append(group)
        else:
            unassigned.extend(m for m in group["members"] if m in expected)
    rows = check_groups(items, clean + [dict(members=[m], driver="unknown", obligation="unknown")
                                       for m in unassigned])
    for row in rows[len(clean):]:
        row.update(status="unassigned", gap="foreign_group_member")
    return rows


def group_receipt(folder, items, *, seen=None, independent=False):
    from .receipts import TRANSPORT_RETRIES, grouping_prompt, verify_run

    sealed = json.loads((folder / "sealed.json").read_bytes())
    limit = 5 + TRANSPORT_RETRIES if independent else 5
    if type(sealed["attempt"]) is not int or not 1 <= sealed["attempt"] <= limit:
        raise ValueError("Invalid group attempt")
    run = folder / str(sealed["attempt"])
    prompt = grouping_prompt(folder.parent / "panel", items, independent=independent)
    rejected = independent and sealed.get("gap") == "foreign_group_member"
    if sealed["attempt"] > 5 or rejected:
        from .online import invoke

        def validate(groups):
            return validate_grouping(items, groups)

        invoke(folder, prompt, None, validate, readonly=True)
    value = verify_run(run, sealed["receipt"], prompt, set() if seen is None else seen)
    if value != sealed["value"] or hashlib.sha256(prompt.encode()).hexdigest() != sealed["prompt"]:
        raise ValueError("Grouping output differs from receipt")
    return quarantine_groups(items, value) if rejected else check_groups(items, value)
