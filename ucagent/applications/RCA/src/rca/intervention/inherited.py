"""Verify completed input interventions in place without creating a run or a seal."""

from rca.run_records import reference as run_reference
from .archive import digest, evidence, inventory, read, require, run_at, source_files
from ..claim_review.active import experiment_path
from ..claim_review.picker import _source, inspect_probe, vectors
from ..claim_review.wave_context import signed_wave_context
from ..validation import fingerprint


def check_inputs(original, source):
    """Every staged file must have a counterpart in the immutable upstream tree."""
    staged = inventory(original / "inputs")
    require(
        staged == read(original / "inputs.json") and all(source.get(k) == v for k, v in staged.items()),
        "Unbound staged input",
    )
    require(digest(original / "catalog.json") == source["panel/catalog.json"], "Catalog drift")


def check_probe(work, packet, base, step):
    dest = experiment_path(work, packet)
    require(
        dest.resolve() == dest and dest.is_dir() and dest.is_relative_to(work.parent),
        "Expected an archived intervention in the same round",
    )
    files = inventory(dest)
    record = base["record"]
    action, expected = step["action"], step["result"]
    node, edits = action["node"], action["edits"]
    ctx = signed_wave_context(work, "ut_project", record["dut"], base, node)
    plan = dict(signature=run_reference(record), wave=ctx["wave_sha256"], node=node, edits=edits)
    require(read(dest / "plan.json") == plan, "Historical input experiment plan drift")
    pair = vectors(ctx, edits)
    fixture = dest / "ut_project/tests/test_rca_counterfactual.py"
    require(fixture.read_bytes() == _source(record["dut"], pair), "Changed Picker fixture")
    run = run_at(dest, expected["signature"])
    actual, changes = inspect_probe(dest, record, ctx, pair, run)
    require(
        actual == expected == read(dest / "verified.json") and files == inventory(dest),
        "Historical intervention drift",
    )
    return dict(
        packet=packet,
        action=action,
        result=actual,
        changes=changes,
        files=len(files),
        source=fingerprint(files),
        run=run["record"]["run"],
    )


def verify_history(work, original):
    """Recompute the supplement from signed runs and sealed statements on every source audit."""
    work = work.resolve(strict=True)
    source = read(original / "source.json")
    require(source == source_files(work, original), "Upstream inventory drift")
    check_inputs(original, source)
    data, signals = evidence(work)
    require(
        fingerprint(data) == fingerprint(read(original / "archive.json"))
        and fingerprint(signals) == fingerprint(read(original / "signals.json")),
        "Historical evidence drift",
    )
    packets = {r["item"].replace(".", "_"): r["packet"] for r in read(original / "catalog.json")}
    base = run_at(work, data["runs"]["original"])
    probes = {}
    for key, entry in data["investigation"].items():
        for step in entry["history"]:
            if step["action"]["tool"] != "picker":
                continue
            require(key not in probes, "Duplicate historical Picker experiment")
            probes[key] = check_probe(work, packets[key], base, step)
    require(source == source_files(work, original), "Source drift during verification")
    return dict(
        schema=1,
        files=len(source),
        sessions=data["sessions"],
        reports=len(packets),
        addenda=len(read(work / "addenda/verified.json")),
        investigations=len(data["investigation"]),
        alignments=len(data["alignment"]),
        groups=len(data["roots"]),
        probes=probes,
        artifacts={
            f: digest(original / f)
            for f in ("source.json", "archive.json", "catalog.json", "signals.json", "inputs.json")
        },
    )


def checked_history(root):
    if (root/"intake.json").exists():
        from .intake import verify_intake
        return verify_intake(root)
    original = root / "original"
    doc = read(root / "history.json")
    check_inputs(original, read(original / "source.json"))
    require(
        doc["schema"] == 1
        and doc["artifacts"]
        == {
            f: digest(original / f)
            for f in ("source.json", "archive.json", "catalog.json", "signals.json", "inputs.json")
        },
        "History binding drift",
    )
    return doc


def member_links(work, original):
    """Recover subclaim-to-node links from the sealed split instead of a report-wide union."""
    from hashlib import sha256
    from ..claim_review.full_review import sections, split_prompt
    from ..claim_review.receipts import checked, verify_run

    work = work.resolve(strict=True)
    source = read(original / "source.json")
    docs = dict(sections(work))
    locks = read(work / "split.lock")
    catalog = read(original / "catalog.json")
    archive = read(original / "archive.json")
    nodes = sorted(archive["runs"]["suite"])
    require(
        source["split.lock"] == digest(work / "split.lock")
        and set(docs) == set(locks) == {r["section"] for r in catalog},
        "Split inventory drift",
    )
    sections_seen, values = set(), {}
    for name, doc in docs.items():
        folder = work / "split" / name
        sealed = checked(folder / "sealed.json", locks[name])
        prompt = split_prompt(doc, nodes)
        require(
            sealed["prompt"] == sha256(prompt.encode()).hexdigest() and read(folder / "original.json") == doc,
            "Split prompt drift",
        )
        parts = verify_run(folder / str(sealed["attempt"]), sealed["receipt"], prompt, sections_seen)
        require(parts == sealed["value"], "Unbound split result")
        values[name] = parts

    links, covered = {}, {}
    for entry in catalog:
        item, section = entry["item"], entry["section"]
        packet = checked(work / "panel/inputs" / (entry["packet"] + ".json"), entry["packet"])
        for local, (index, text) in enumerate(zip(entry["indices"], packet["focus"], strict=True), 1):
            part = values[section][index]
            require(
                part["claim"] == text and all(type(i) is int and 1 <= i <= len(nodes) for i in part["tests"]),
                "Different split focus",
            )
            selected = sorted({nodes[i - 1] for i in part["tests"]} & set(entry["nodes"]))
            covered.setdefault((section, index), set()).update(selected)
            links[f"{item}-{local}"] = dict(
                claim=text,
                nodes=selected,
                signals=part["signals"],
                packet=entry["packet"],
                section=section,
                index=index,
            )
    expected = {
        (s, i): {nodes[n - 1] for n in v["tests"]} for s, parts in values.items() for i, v in enumerate(parts)
    }
    require(
        covered == expected and links.keys() == {k for g in archive["roots"] for k in g["members"]},
        "Lost atomic test coverage",
    )
    return dict(
        members=links,
        sessions=len(sections_seen) // 2,
        split=source["split.lock"],
        catalog=digest(original / "catalog.json"),
    )
