"""Verify archived split and panel records. Live reviews run through native UCAgent stages."""

import json
import re
import time
from hashlib import sha256
from subprocess import TimeoutExpired

from .delegated import seal
from .full_review import load_native, partition, rebuild, sections, split_prompt
from .managed import verify_managed
from .picker import InvalidIntervention
from .receipts import (
    TRANSPORT_RETRIES,
    atomic_checks,
    checked,
    grouping_prompt,
    majority,
    prompt_for,
    verify_panel,
    verify_blocked_review,
    verify_run,
    verify_transport_failure,
)
from .reproduction import verify_reproduction
from .supplements import ForeignGroupMember, group_receipt, validate_grouping


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def alignment_history(folder, attempt, prompt, selected):
    """Bind later original attempts after a parser upgrade recovered an earlier answer."""
    later = sorted(int(p.name) for p in folder.iterdir() if p.name.isdecimal() and int(p.name) > attempt)
    if not later:
        return {}
    if (folder.parent.parent.name != "alignment" or later[-1] > 5
            or later != list(range(attempt + 1, later[-1] + 1))):
        raise ValueError("Unexpected surplus attempts")
    seen = set()
    archive = {}
    for i in [attempt, *later]:
        run = folder / str(i)
        if run.is_symlink() or any((run / f).is_symlink() for f in ("receipt.json", "request.json", "events.json")):
            raise ValueError("Linked alignment history")
        h = selected if i == attempt else digest(run / "receipt.json")
        verify_run(run, h, prompt, seen)
        if i != attempt:
            archive[str(i)] = h
    return archive


def rejected_intervention(value):
    return dict(tool="rejected", gap="invalid_picker_intervention", node=value["node"])


class ReviewCitationError(ValueError):
    """Bound reassessment with unavailable source locations."""


def rejected_review(value):
    return dict(binding=value["binding"], gap="invalid_review_citations",
                parts=[dict(i=p["i"], gap="invalid_review_citations") for p in value["parts"]])


class AlignmentCitationError(ValueError):
    """A bound comparison used locations outside a member's packet."""


def rejected_alignment(value):
    return dict(binding=value["binding"], gap="invalid_member_citations")


def invoke(folder, prompt, call, validate, *, ballot=False, readonly=False):
    """Never retry a valid dissent or an ineligible citation. Reuse only a rechecked sealed answer."""
    target = folder / ("result.json" if ballot else "sealed.json")
    remaining = 4 if ballot else 5
    failures = 0
    sessions = set()
    frozen = readonly or target.exists()
    if frozen and (target.is_symlink() or not target.is_file()):
        raise ValueError("Missing sealed response")
    for attempt in range(1, remaining + TRANSPORT_RETRIES + 1):
        if not remaining or failures > TRANSPORT_RETRIES:
            break
        run = folder / str(attempt)
        marker = folder / f"incomplete-{attempt}.json"
        if run.is_symlink():
            raise ValueError("Linked attempt")
        fresh = not run.exists()
        if fresh:
            if frozen:
                raise ValueError("Missing attempt history")
            try:
                call(run, prompt)
            except PermissionError:
                raise
            except (AssertionError, TimeoutError, TimeoutExpired, OSError):
                if not run.is_dir():
                    raise
        receipt = run / "receipt.json"
        remaining -= 1
        if not receipt.exists():
            if (run / "events.json").exists() or (frozen and not marker.is_file()):
                raise ValueError(f"Incomplete transport at {run}")
            request = run / "request.json"
            seal(
                marker,
                dict(
                    prompt=sha256(prompt.encode()).hexdigest(),
                    request=digest(request) if request.exists() else None,
                ),
            )
            continue
        if marker.exists() or receipt.is_symlink():
            raise ValueError("Changed incomplete attempt")
        meta = read(receipt)
        if meta.get("status") in (401, 402, 403):
            raise PermissionError("Gateway authorization failed")
        if any(meta.get(k, v) != v for k, v in (
            ("model", "deepseek-flash"), ("reported_model", "deepseek-flash"),
            ("effort", "max"), ("returned_effort", "max")
        )):
            raise ValueError("Invalid attempt route or tool calls")
        for sid in meta.get("sessions", []):
            if sid in sessions:
                raise ValueError("Repeated attempt session")
            sessions.add(sid)
        if meta.get("calls", 0) != 0:
            if ballot:
                raise ValueError("Invalid attempt route or tool calls")
            verify_blocked_review(run, meta, prompt)
            continue
        if not meta.get("completed") or not meta.get("output"):
            verify_transport_failure(run, meta, prompt)
            failures += 1
            remaining += 1
            if fresh and failures <= TRANSPORT_RETRIES:
                time.sleep(min(5 * 2 ** (failures - 1), 180))
            continue
        h = digest(receipt)
        try:
            value = verify_run(run, h, prompt, set())
        except json.JSONDecodeError:
            continue
        foreign_group = False
        try:
            parsed = validate(value)
        except ForeignGroupMember:
            if remaining or ballot or folder.name != "group":
                continue
            foreign_group = True
            parsed = value
        except ReviewCitationError:
            if (remaining or ballot or folder.parent.parent.name != "investigation"
                    or folder.name not in {"reviewer", "challenger"}):
                continue
            parsed = rejected_review(value)
        except InvalidIntervention:
            if (remaining or ballot or folder.parent.parent.name != "investigation"
                    or folder.name not in {"0", "1", "2", "3"}):
                continue
            parsed = rejected_intervention(value)
        except AlignmentCitationError:
            if remaining or ballot or folder.parent.parent.name != "alignment":
                continue
            # No sixth answer. Preserve the last signed response solely as rejection evidence.
            parsed = rejected_alignment(value)
        except (ValueError, AttributeError, KeyError, IndexError, TypeError, AssertionError):
            continue
        doc = (
            dict(dir=str(attempt), receipt=h, finding=parsed)
            if ballot
            else dict(attempt=attempt, receipt=h, prompt=meta["prompt"], value=parsed)
        )
        if foreign_group:
            doc["gap"] = "foreign_group_member"
        if not ballot and folder.parent.parent.name == "alignment":
            archive = alignment_history(folder, attempt, prompt, h)
            if archive:
                doc["unselected"] = archive
        if frozen:
            if read(target) != doc:
                raise ValueError("Altered selection")
        else:
            seal(target, doc)
        return h
    raise RuntimeError(f"Missing qualified response at {folder}")


def batch(work, stage, requests, call, *, ballot=False):
    if len(requests) > 126:
        entries = list(requests.items())
        for start in range(0, len(entries), 126):
            batch(
                work, f"{stage}-{start // 126 + 1}", dict(entries[start : start + 126]), call, ballot=ballot
            )
        return

    def execute(ref, profile, prompt, *, readonly=False):
        role, text, path, validate = requests[ref]
        if role != profile or text != prompt:
            raise ValueError("Task mismatch")
        return invoke(path, prompt, call, validate, ballot=ballot, readonly=readonly)

    jobs = {ref: (role, prompt) for ref, (role, prompt, _, _) in requests.items()}
    root = work / "delegation" / stage
    complete = root / "complete.json"
    if not complete.exists():
        raise ValueError("Cannot replay a missing historical batch. For a new review use rca:review.")
    manifest = read(complete)
    if manifest["stage"] != stage or not re.fullmatch("[a-f0-9]{32}", manifest["run"]):
        raise ValueError("Invalid delegation")
    run = root / manifest["run"]
    done = manifest["rows"]
    if run.is_symlink() or set(done) != set(jobs) or read(run / "verified.json") != done:
        raise ValueError("Incomplete batch")
    verify_managed(run, jobs, done)
    subs = set()
    for ref, (role, prompt) in jobs.items():
        row = done[ref]
        if (
            row["profile"] != role
            or not re.fullmatch("[a-f0-9]{32}", row["sub"])
            or row["sub"] in subs
            or read(run / f"out/{ref}.json") != row
            or (run / f"inputs/{ref}.txt").read_bytes() != prompt.encode()
            or row["digest"] != execute(ref, role, prompt, readonly=True)
        ):
            raise ValueError("Stale batch")
        subs.add(row["sub"])


def extract(work, call):
    run, nodes = load_native(work)
    meta = read(work / "record.json")
    inputs = checked(work / "inputs.lock", meta["inputs"])
    docs = dict(sections(work))
    if not docs or set((work / "reports").glob("*.md")) != {
        work / "reports" / d["file"] for d in docs.values()
    }:
        raise ValueError("Missing report sections")
    if any(digest(work / k) != h for k, h in inputs.items()) or any(
        "reports/" + d["file"] not in inputs for d in docs.values()
    ):
        raise ValueError("Input manifest mismatch")
    verify_reproduction(work, run)
    seal(work / "nodes.json", nodes)

    def validate(parts):
        partition(parts, nodes, lambda *_: (b"", {}))
        return parts

    requests = {}
    for key, doc in docs.items():
        folder = work / "split" / key
        seal(folder / "original.json", doc)
        requests[key] = ("rca_extract", split_prompt(doc, nodes), folder, validate)
    batch(work, "split", requests, call)
    seal(work / "split.lock", {k: digest(work / "split" / k / "sealed.json") for k in docs})


def prepare(work, standards, seen):
    from .active import registry

    folder = work / "panel"
    catalog = []
    for row, raw in rebuild(work, standards, seen=seen):
        registry(work, standards, row, json.loads(raw))
        seal(folder / "inputs" / (row["packet"] + ".json"), raw)
        catalog.append(row)
    if not catalog or len({r["packet"] for r in catalog}) != len(catalog):
        raise ValueError("Empty or duplicate packets")
    seal(folder / "catalog.json", catalog)
    return catalog


def panel(work, catalog, call, legacy_parse, seen):
    folder = work / "panel"
    requests = {}
    for row in catalog:
        h = row["packet"]
        raw = (folder / "inputs" / (h + ".json")).read_bytes()
        if sha256(raw).hexdigest() != h:
            raise ValueError("Changed packet")

        def parse(op, row=row, raw=raw):
            atomic_checks(json.loads(raw), op)
            return legacy_parse(op, row)

        for role in "abc":
            ref = row["item"].replace(".", "_") + "_" + role
            requests[ref] = (
                "rca_initial_" + role,
                prompt_for(role, raw),
                folder / "reviews" / role / h,
                parse,
            )
    batch(work, "abc", requests, call, ballot=True)
    rows, primary, third = [], {}, {}
    for row in catalog:
        h = row["packet"]
        votes = []
        for role in "abc":
            path = folder / "reviews" / role / h / "result.json"
            (third if role == "c" else primary)[role + "/" + h] = digest(path)
            votes.append(read(path)["finding"])
        ops = [v["opinion"] for v in votes if not v["gaps"]]
        parts = [
            majority(
                o["parts"][i]["verdict"]
                for o in ops
                if o["parts"][i]["verdict"] != "rtl" or o["verdict"] == "rtl"
            )
            for i in range(row["count"])
        ]
        rows.append(
            dict(
                packet=h,
                item=row["item"],
                opinions=votes,
                parts=parts,
                verdict=majority(o["verdict"] for o in ops),
            )
        )
    seal(folder / "primary.lock.json", primary)
    seal(folder / "resolution.lock.json", third)
    seal(folder / "sealed.json", rows)
    verified = verify_panel(folder, seen=seen)
    seal(folder / "verified.json", verified)
    return verified


def group(work, catalog, verified, call, seen):
    items = []
    for row, result in zip(catalog, verified["items"], strict=True):
        parts = []
        for i, p in enumerate(result["parts"], 1):
            votes = set(p["votes"])
            parts.append(
                dict(i=i, result=p["result"], conflict="rtl" in votes and bool({"test", "refuted"} & votes))
            )
        items.append(dict(item=row["item"], dut=row["dut"], packet=row["packet"], parts=parts))
    prompt = grouping_prompt(work / "panel", items, independent=True)

    def validate(groups):
        return validate_grouping(items, groups)

    batch(work, "group", {"group": ("rca_group", prompt, work / "group", validate)}, call)
    result = group_receipt(work / "group", items, seen=seen, independent=True)
    seal(work / "group" / "verified.json", result)
    return result
