"""Read-only diagnostics. A panel, source match or timing lead never signs a verdict."""

from rca.run_records import reference as run_reference
from collections import Counter
from hashlib import sha256
import json
import re

from .panel_queue import panel_followups, structural_leads, screen_packet
from ..validation import fingerprint
from .wave_context import decode_wave_context


def classify(ops, count):
    parts = []
    for i in range(count):
        votes = Counter(op["parts"][i]["verdict"] for op in ops)
        if set(votes) - {"test", "refuted", "rtl", "open"}:
            raise ValueError("Unknown atomic verdict")
        result = next((key for key, n in votes.items() if n >= 2), "open")
        parts.append(
            dict(
                i=i + 1,
                votes=dict(votes),
                result=result,
                conflict="rtl" in votes and bool({"test", "refuted"} & votes.keys()),
            )
        )
    gaps = set()
    if len(ops) < 2:
        gaps.add("no_quorum")
    if any(p["conflict"] for p in parts):
        gaps.add("opposing_votes")
    if any(p["result"] == "open" for p in parts):
        gaps.add("unresolved_part")
    for op in ops:
        if op["mechanism"] != "established":
            continue
        if op["contract"] not in ("violated", "allowed"):
            gaps.add("contract_" + op["contract"])
        if op.get("layers", {}).get("path") == "contradicted":
            gaps.add("path_conflict")
    if {"violated", "allowed"} <= {op["contract"] for op in ops}:
        gaps.add("contract_conflict")
    return parts, gaps


def _sources(paths):
    if len(paths) > 12:
        raise ValueError("At most 12 operator-selected source files")
    docs = {}
    for path in paths:
        if (
            path.suffix.lower() not in {".md", ".adoc", ".scala", ".sv", ".v", ".rst"}
            or path.is_symlink()
            or not path.is_file()
            or path.stat().st_size > 4_000_000
        ):
            raise ValueError("Select a regular design source up to 4 MB")
        raw = path.read_bytes()
        docs.setdefault(sha256(raw).hexdigest(), (path.name, raw.decode().splitlines()))
    return docs


def _trace(packet, lead):
    lines = {s.split()[0]: s for s in packet["sources"][lead["source"]]["text"].splitlines() if s.strip()}
    pins = [
        lines[lead[k][-1]].split("<=", 1)[1].split(";", 1)[0].strip() for k in ("valid_path", "bits_path")
    ]
    observations = []
    for node in packet["native"]:
        clock = node.get("clock_data") or {}
        if clock:
            decode_wave_context(clock)
        delta = clock.get("io_delta", {})
        if not all(pin in delta for pin in pins):
            observations.append(dict(node=node["node"], status="missing_pin"))
            continue
        observations.append(
            dict(
                node=node["node"],
                wave=clock.get("wave_sha256"),
                io_delta={p: delta[p][:64] for p in pins},
                truncated=any(len(delta[p]) > 64 for p in pins),
            )
        )
    return dict(
        lead=lead,
        pins=pins,
        observations=observations,
        hypothesis="控制与载荷可能对应不同事件，检查实际消费及外部影响。",
        falsifier="核对使能、保持、旁路及上游限制，检查实际消费是否仍对应同一事件。",
        controls=["isolated", "consecutive_distinct", "same_payload", "stall", "remove_prior"],
    )


def explore(folder, sources=(), budget=12, *, isolation=None, replies=None, independent=False):
    if not 0 <= budget <= 64:
        raise ValueError("Per-item budget must be 0..64")
    docs = _sources(sources)
    rows = json.loads((folder / "sealed.json").read_bytes())
    if not isinstance(rows, list):
        raise ValueError("Expected a frozen split panel")
    items = []
    if isolation is not None and not isinstance(isolation, dict):
        raise ValueError("Expected packet-keyed control plans")
    controls = dict(isolation or {})
    if controls and not budget:
        raise ValueError("Control requires investigation budget")

    by_packet = {}
    if independent:
        from .receipts import verify_panel
        by_packet = {v["packet"]: (v, row["opinions"]) for v, row in
                     zip(verify_panel(folder)["items"], rows, strict=True)}

    def inspect(meta, packet, ops, previous):
        if independent:
            item, opinions = by_packet[meta["packet"]]
            ops = [v["opinion"] for v in opinions]
        parts, gaps = classify(ops, len(packet["focus"]))
        if independent:
            gaps.difference_update({"no_quorum", "unresolved_part", "opposing_votes"})
            for part, evidence in zip(parts, item["parts"], strict=True):
                votes = set(evidence["votes"])
                part.update(evidence, conflict="rtl" in votes and bool(votes & {"test", "refuted"}))
                if evidence["valid"] < 2:
                    gaps.add("no_quorum")
                if evidence["valid"] < 3:
                    gaps.add("invalid_evidence")
                if part["conflict"]:
                    gaps.add("opposing_votes")
                if part["result"] == "open":
                    gaps.add("unresolved_part")
        cited = {r for op in ops for part in op["parts"] for r in part["refs"] if r.startswith("R")}
        leads = list(structural_leads(packet["sources"], cited))
        for lead in screen_packet(packet):
            if lead not in leads:
                leads.append(lead)
        if leads:
            gaps.add("transaction_alignment")
        control = None
        if meta["packet"] in controls:
            control = verify_control(folder.resolve().parent, packet, controls.pop(meta["packet"]))
            gaps.add("review_control")
        remaining = budget - int(control is not None)
        steps = []
        searches = []
        if gaps:
            for lead in leads[:remaining]:
                steps.append(_trace(packet, lead))
            tokens = {
                pin.removesuffix("_valid").removeprefix("io_") for step in steps for pin in step["pins"][:1]
            }
            signals = tokens.copy()
            tokens.update(re.findall(r"\b[A-Za-z][A-Za-z0-9_]{3,63}\b", " ".join(packet["focus"])))
            tokens -= {"valid", "bits", "ready", "data", "addr", "test", "assert"}
            for digest, (name, lines) in sorted(docs.items()):
                if len(steps) + len(searches) >= remaining:
                    break
                matches = []
                for n, line in enumerate(lines):
                    words = set(re.findall(r"[A-Za-z][A-Za-z0-9_]*", line))
                    if tokens & words:
                        matches.append(
                            dict(
                                line=n + 1,
                                text=line[:400],
                                following=lines[n + 1][:400] if n + 1 < len(lines) else "",
                            )
                        )

                def priority(hit):
                    text = hit["text"]
                    direct = bool(set(re.findall(r"[A-Za-z][A-Za-z0-9_]*", text)) & signals)
                    comment = text.lstrip().startswith(("//", "/*", "*", "#", "--"))
                    return (not direct, not comment, hit["line"])

                matches.sort(key=priority)
                searches.append(dict(source=name, sha256=digest, matches=matches[:16], total=len(matches)))
        exhausted = bool(gaps) and len(steps) + len(searches) < len(leads) + len(docs)
        request = None
        if gaps:
            request = dict(
                control=control,
                packet=meta["packet"],
                claims=packet["focus"],
                traces=steps,
                searches=searches,
                instruction="独立核对适用义务、测试判据、消费条件及相反解释。源码匹配未经版本认证。",
            )
        items.append(
            dict(
                item=meta["item"],
                dut=meta["dut"],
                packet=meta["packet"],
                parts=parts,
                legacy_parts=previous,
                gaps=sorted(gaps),
                budget_exhausted=exhausted,
                status="investigate" if gaps else "no_trigger",
                blind_request=request,
                request_digest=fingerprint(request) if request else None,
            )
        )

    verified = panel_followups(folder, rows, inspect_item=inspect)
    if controls:
        raise ValueError("Control plan refers to unknown packet")
    if replies is not None:
        if not isinstance(replies, dict) or not replies or set(replies) - {i["packet"] for i in items}:
            raise ValueError("Unknown or empty reply batch")
        for item in items:
            if item["packet"] in replies:
                item["review"] = review_request(item, replies[item["packet"]])
    return dict(
        scope="investigation_only",
        input_digest=verified["input_digest"],
        items=items,
        examined=len(items),
        pending=sum(bool(x["gaps"]) for x in items),
    )


def verify_control(work, packet, plan):
    """Rebuild reproduction and effect from archived native records, never trust caller verdicts."""
    from toffee_ut.workspace.paths import direct_path, local_path
    from rca.run_records import archived_run
    from rca.case_review import first_failure
    from .isolation import IsolationCheck, verify_isolation
    from .wave_context import signed_wave_context

    if not isinstance(plan, dict):
        raise ValueError("Expected a registered control plan")
    project = plan.get("project", "ut_project")
    direct_path(local_path(work, project))
    node = plan["node"]
    matches = [n for n in packet["native"] if n["node"] == node]
    if len(matches) != 1 or matches[0]["status"] != "FAIL":
        raise ValueError("Select one failing packet node")
    cfg = IsolationCheck.model_validate(plan["check"])
    if len(cfg.pairs) > 24:
        raise ValueError("At most 24 control pairs")
    replay = direct_path(local_path(work, plan["replay_workspace"]))
    original = archived_run(work, project, plan["original_run"], current=False, historical=True)
    repeat = archived_run(replay, project, plan["replay_run"], current=False, historical=True)
    a, b = original["record"], repeat["record"]
    if (
        packet["run_signature"] != run_reference(a)
        or run_reference(a) == run_reference(b)
        or any(a[k] != b[k] for k in ("runtime", "source_after", "extra_inputs", "seed", "dut"))
    ):
        raise ValueError("Original and replay are not an independent matched pair")
    traces = []
    for folder, archive in [(work, original), (replay, repeat)]:
        sample = archive["cases"]["cases"][node]
        failure = first_failure(sample["phases"]["call"].get("failure") or "")
        if sample["status"] != "FAIL" or not failure:
            raise ValueError("Missing reproduced first failure")
        ctx = signed_wave_context(folder, project, a["dut"], archive, node)
        if archive is original and ctx != matches[0]["clock_data"]:
            raise ValueError("Different original waveform")
        traces.append((failure, fingerprint(decode_wave_context(ctx)["rows"])))
    if traces[0] != traces[1]:
        raise ValueError("Replay first failure or trace changed")
    case = dict(
        nodeid=node,
        signed_rtl=[k[10:] for k in a["source_after"] if k.startswith("workspace:") and k.endswith(".sv")],
        original_signature=run_reference(a),
        reproduced_failure=True,
        seed=a["seed"],
        native_classes=[x["class"] for x in original["cases"]["cases"][node]["native_duts"]],
    )
    result = verify_isolation(work, project, a["dut"], original, case, cfg)
    return dict(node=node, replay=run_reference(b), plan_digest=fingerprint(plan), **result)


def review_request(item, replies):
    """Check evidence references and disagreement. Session independence needs external receipts."""
    request = item["blind_request"]
    if not request or not isinstance(replies, list) or not 1 <= len(replies) <= 3:
        raise ValueError("Expected one to three responses to an open request")
    excerpts = {(s["sha256"], m["line"]): m["text"] for s in request["searches"] for m in s["matches"]}
    seen = set()
    results = []
    for reply in replies:
        session = reply["session"]
        if (
            not isinstance(session, str)
            or not session.strip()
            or session.strip() in seen
            or reply["request_digest"] != item["request_digest"]
        ):
            raise ValueError("Stale or duplicate review")
        seen.add(session.strip())
        if [p["i"] for p in reply["parts"]] != list(range(1, len(request["claims"]) + 1)):
            raise ValueError("Review coverage mismatch")
        for p in reply["parts"]:
            if (
                p["contract"] not in {"allowed", "violated", "unspecified", "conflicting", "unverified"}
                or p["test"]
                not in {"valid", "invalid_stimulus", "invalid_oracle", "invalid_sampling", "unknown"}
                or not all(isinstance(p[k], str) and p[k].strip() for k in ("basis", "counterexample"))
            ):
                raise ValueError("Missing independent contract, test or competing explanation")
            if p["contract"] in ("allowed", "violated") and not p["citations"]:
                raise ValueError("A decisive obligation requires an independent source")
            for ref in p["citations"]:
                quote = ref["quote"]
                if (
                    not isinstance(quote, str)
                    or not quote.strip()
                    or type(ref["line"]) is not int
                    or excerpts.get((ref["sha256"], ref["line"])) != quote
                ):
                    raise ValueError("Unmatched source quotation")
    for i in range(len(request["claims"])):
        contracts = sorted({r["parts"][i]["contract"] for r in replies})
        tests = sorted({r["parts"][i]["test"] for r in replies})
        status = "unresolved"
        if len(contracts) > 1 or "conflicting" in contracts:
            status = "conflict"
        elif len(seen) >= 2 and contracts[0] in ("allowed", "violated") and not item["budget_exhausted"]:
            status = "needs_signed_audit"
        results.append(dict(i=i + 1, contracts=contracts, tests=tests, status=status))
    return dict(parts=results, responses_digest=fingerprint(replies), session_independence="unverified")
