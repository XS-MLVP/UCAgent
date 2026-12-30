"""Import a completed round of evidence without re-opening a review or a CASE."""

from rca.run_records import reference as run_reference
from hashlib import sha256
import json
from pathlib import Path
import shutil

from toffee_ut.workspace.paths import direct_path, local_path, source_identity
from rca.run_records import archived_run
from rca.case_review import first_failure

from ..claim_review.active import choose, reconcile, resolution, review_request, check_alignment
from ..claim_review.online import invoke
from ..claim_review.citations import _lines
from ..claim_review.explore import explore
from ..claim_review.receipts import canonical
from ..claim_review.receipts import checked, verify_panel, verify_run
from ..claim_review.supplements import group_receipt
from ..claim_review.wave_context import decode_wave_context, signed_wave_context
from ..validation import fingerprint


def read(path):
    return json.loads(direct_path(path).read_bytes())


def digest(path):
    return sha256(direct_path(path).read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def inventory(root):
    files = {}
    for p in root.rglob("*"):
        require(not p.is_symlink(), f"Linked input {p}")
        if p.is_file():
            files[p.relative_to(root).as_posix()] = digest(p)
    return files


def review_inventory(work, *, exclude_display=False):
    """Only the live task display is optional. All raw, sealed and signed records remain pinned."""
    files = inventory(work)
    if not exclude_display:
        return files

    def display(name):
        parts = Path(name).parts
        return (
            len(parts) >= 7
            and parts[0] == "delegation"
            and parts[3] == "workspace"
            and parts[-3:-1] == (".ucagent", "display")
            and parts[-1].endswith(".json")
        )

    return {k: v for k, v in files.items() if not display(k)}


def source_files(work, original):
    policy = original / "inventory-policy.json"
    if policy.exists():
        require(read(policy) == {"exclude_delegation_display": True}, "Unsupported inventory policy")
    return review_inventory(work, exclude_display=policy.exists())


def run_at(root, expected):
    meta = read(root / "record.json")
    run = archived_run(root, "ut_project", meta["run"], current=False, historical=True)
    rec = run["record"]
    require(
        run_reference(rec) == expected
        and rec["source_after"] == source_identity(root / "ut_project", root, rec["extra_inputs"]),
        "Changed historical run or inputs",
    )
    return run


def replay(work):
    repeat = work / "ut_project/results/rerun"
    full = run_at(work, read(work / "record.json")["signature"])
    targeted = run_at(repeat, read(work / "rerun.json")["replay"])
    a, b = full["record"], targeted["record"]
    require(
        a["full_selection"]
        and not b["full_selection"]
        and run_reference(a) != run_reference(b)
        and all(a[k] == b[k] for k in ("dut", "runtime", "seed", "extra_inputs", "source_after")),
        "Unmatched replay",
    )
    nodes = full["cases"]["cases"]
    failed = {n for n, v in nodes.items() if v["status"] == "FAIL"}
    require(
        failed and failed == set(targeted["cases"]["cases"]) == set(b["selection"]["targets"]),
        "Incomplete replay",
    )
    rows, signals = {}, {}
    for n in sorted(failed):
        observed = []
        for root, run in ((work, full), (repeat, targeted)):
            row = run["cases"]["cases"][n]
            first = first_failure(row["phases"]["call"]["failure"])
            require(first and row["status"] == "FAIL", "Missing historical failure")
            ctx = signed_wave_context(root, "ut_project", a["dut"], run, n)
            raw = json.dumps(decode_wave_context(ctx)["rows"], sort_keys=True).encode()
            observed.append(dict(status="FAIL", first=first, trace=sha256(raw).hexdigest()))
            signals[n] = ctx
        require(observed[0] == observed[1], "Failure or signal drift")
        rows[n] = dict(full=observed[0], replay=observed[1], same=True)
    summary = dict(original=run_reference(a), replay=run_reference(b), rows=rows)
    require(json.loads(json.dumps(summary)) == read(work / "rerun.json"), "Replay summary drift")
    return dict(
        summary,
        dut=a["dut"],
        seed=a["seed"],
        runtime=a["runtime"],
        suite={n: v["status"] for n, v in nodes.items()},
    ), signals


def evidence(work):
    meta = read(work / "record.json")
    inputs = checked(work / "inputs.lock", meta["inputs"])
    require(
        read(work / "ready.json") == dict(inputs=meta["inputs"], replay=digest(work / "rerun.json"))
        and all(digest(local_path(work, k)) == h for k, h in inputs.items()),
        "Input drift",
    )
    runs, signals = replay(work)
    seen = set()
    panel = verify_panel(work / "panel", seen=seen)
    require(panel == read(work / "panel/verified.json"), "Panel drift")
    groups, packets = [], {}
    addenda = read(work / "addenda/verified.json")
    locators = {}
    for row, entry, ballot in zip(
        read(work / "panel/catalog.json"), panel["items"], read(work / "panel/sealed.json"), strict=True
    ):
        key, h = row["item"], row["packet"]
        require(h == entry["packet"] and key == entry["item"], "Packet mismatch")
        packets[key.replace(".", "_")] = h
        checked(work / "panel/inputs" / (h + ".json"), h)
        parts = []
        for i, part in enumerate(entry["parts"], 1):
            votes = set(part["votes"])
            parts.append(
                dict(
                    i=i, result=part["result"], conflict="rtl" in votes and bool({"test", "refuted"} & votes)
                )
            )
        groups.append(dict(item=key, dut=row["dut"], packet=h, parts=parts))
        for role, opinion in zip("abc", ballot["opinions"], strict=True):
            ref = key.replace(".", "_") + "_" + role
            supplement = addenda[ref]
            require(
                supplement["packet"] == h and supplement["original"] == fingerprint(opinion["opinion"]),
                "Unbound supplement",
            )
            if "locator" in supplement:
                locators[ref] = supplement["locator"]
    roots = group_receipt(work / "group", groups, independent=True, seen=seen)
    require(roots == read(work / "group/verified.json"), "Grouping drift")

    def selected(folder, receipt, value=None, *, validate=None, expected_prompt=None):
        seal = read(folder / "sealed.json")
        run = folder / str(int(seal["attempt"]))
        prompt = read(run / "request.json")["input"][-1]["content"][0]["text"]
        if expected_prompt is not None:
            require(prompt == expected_prompt, "Reassessment prompt drift")
        raw = verify_run(run, receipt, prompt, seen)
        if validate:
            # Re-run the producer's exact selection and citation expansion. Rejected
            # attempts must exhaust the registered budget. No new request can be made.
            require(invoke(folder, prompt, None, validate, readonly=True) == receipt, "Selection drift")
        else:
            require(raw == seal["value"], "Unbound raw answer")
        require(
            receipt == seal["receipt"] and (value is None or seal["value"] == value),
            "Unbound review answer",
        )
        return read(run / "receipt.json")["sessions"][0]

    require(
        set(addenda) == {f"{key}_{role}" for key in packets for role in "abc"}, "Incomplete supplement set"
    )
    for ref, receipt in locators.items():
        selected(work / "addenda" / ref, receipt)
    investigation = read(work / "investigation/verified.json")
    alignment = read(work / "alignment/verified.json")
    view = explore(work / "panel", independent=True)
    require(
        set(investigation)
        == {r["item"].replace(".", "_") for r in view["items"] if r["status"] == "investigate"},
        "Incomplete investigation",
    )
    require(
        set(alignment)
        == {
            f"group_{i}"
            for i, group in enumerate(roots)
            if (group["cross_report"] or group["status"] == "conflict") and len(group["members"]) >= 2
        },
        "Incomplete alignment",
    )
    for stage, records in [("investigation", investigation), ("alignment", alignment)]:
        for key, record in records.items():
            folder = work / stage / (packets[key] if stage == "investigation" else key)
            if stage == "alignment":
                root = roots[int(key.removeprefix("group_"))]
                require(
                    set(record["members"]) == set(root["members"])
                    and record["blind_status"] == root["status"],
                    "Group member drift",
                )
                material = {}
                for member in root["members"]:
                    item, index = member.rsplit("-", 1)
                    h = packets[item.replace(".", "_")]
                    packet = checked(work / "panel/inputs" / (h + ".json"), h)
                    material[member] = dict(
                        packet=h, claim=packet["focus"][int(index) - 1], lines=_lines(packet)
                    )
                if record.get("gap") == "oversize_comparison":
                    require(
                        len(canonical(material).encode()) > 1400000 and record["status"] == "unresolved",
                        "Unjustified alignment gap",
                    )
                    continue
            else:
                packet = checked(work / "panel/inputs" / (packets[key] + ".json"), packets[key])
                for i, step in enumerate(record["history"]):
                    action = step["action"]
                    validate_step = None
                    if action["tool"] == "rejected":
                        require(step["result"] is None, "Rejected action produced evidence")

                        def validate_step(raw):
                            return choose(raw, packet, {"picker", "finish", "sources", "trace"})

                    selected(folder / str(i), step["receipt"], action, validate=validate_step)
                material = dict(
                    packet=packet,
                    observations=[
                        dict(
                            tool=v["action"]["tool"],
                            result=v["result"],
                            intervention={k: v["action"][k] for k in ("node", "edits") if k in v["action"]},
                        )
                        for v in record["history"]
                        if v["result"] is not None
                    ],
                )
            for role, answer in zip(("reviewer", "challenger"), record["reviews"], strict=True):
                value = answer["value"]
                expected_prompt = None
                if stage == "investigation":
                    task = (
                        "独立核查适用义务、测试判据和机制。"
                        if role == "reviewer"
                        else "主动寻找相反解释、无效交易和不适用条款。"
                    )
                    expected_prompt, validate = review_request(folder / role, task, packet, material)
                else:

                    def validate(raw):
                        return check_alignment(raw, material)

                require(
                    selected(
                        folder / role,
                        answer["receipt"],
                        value,
                        validate=validate,
                        expected_prompt=expected_prompt,
                    )
                    == answer["session"]
                    and value["binding"] == fingerprint(material),
                    "Session or material drift",
                )
            pair = [r["value"] for r in record["reviews"]]
            require(
                (
                    reconcile(*pair) == record["parts"]
                    if stage == "investigation"
                    else resolution(*pair) == record["status"]
                ),
                "Review result drift",
            )
    return dict(
        runs=runs,
        panel=panel,
        roots=roots,
        alignment=alignment,
        investigation=investigation,
        sessions=len(seen) // 2,
        inputs=inputs,
    ), signals


def stage(work, dest, *, exclude_display=False):
    source = review_inventory(work, exclude_display=exclude_display)
    data, signals = evidence(work)
    dest.mkdir(parents=True, exist_ok=False)
    for path, checksum in data["inputs"].items():
        if path.startswith(("ut_project/dut/", "ut_project/results/")) or not path.startswith(
            ("ut_project/", data["runs"]["dut"] + "_RTL/", "specification.md")
        ):
            continue
        target = local_path(dest / "inputs", path)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(work / path, target)
        require(digest(target) == checksum, "Copy mismatch")
    for directory in ("env", "dut"):
        if (work / "ut_project" / directory).is_dir():
            (dest / "inputs/ut_project" / directory).mkdir(exist_ok=True)
    name = "ut_project/results/input_inventory.json"
    target = dest / "inputs" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(work / name, target)
    shutil.copyfile(work / "panel/catalog.json", dest / "catalog.json")
    if exclude_display:
        with (dest / "inventory-policy.json").open("x") as stream:
            json.dump({"exclude_delegation_display": True}, stream)
    require(source == source_files(work, dest), "Archive changed while reading")
    for name, item in [
        ("source", source),
        ("archive", data),
        ("signals", signals),
        ("inputs", inventory(dest / "inputs")),
    ]:
        with (dest / (name + ".json")).open("x") as stream:
            json.dump(item, stream, ensure_ascii=False, sort_keys=True)
    return data


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--exclude-delegation-display", action="store_true")
    args = parser.parse_args()
    data = stage(args.work.resolve(), args.dest.resolve(), exclude_display=args.exclude_delegation_display)
    print(data["runs"]["dut"], data["sessions"], len(data["runs"]["suite"]), len(data["roots"]))
