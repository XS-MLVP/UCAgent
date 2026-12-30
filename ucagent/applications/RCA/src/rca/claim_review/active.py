"""Receipt-bound investigation after a frozen ABC panel. No authority to publish."""

from .locations import rtl_top
from hashlib import sha256
import json

from toffee_ut.workspace.paths import direct_path, local_path

from ..validation import fingerprint
from .citations import _lines, correction_request, inspect_panel, supplement_panel
from .delegated import seal
from .explore import explore
from .online import (
    AlignmentCitationError, ReviewCitationError, batch, digest, read, rejected_alignment,
    rejected_intervention, rejected_review,
)
from .picker import InvalidIntervention, probe, vectors
from .receipts import LOCATOR_GUARD, READ_ONLY, REVIEW_GUARD, canonical, checked, verify_run
from .supplements import discover


def registry(work, standards, row, packet):
    paths = {
        v: direct_path(local_path(work, k))
        for k, v in checked(work / "inputs.lock", read(work / "record.json")["inputs"]).items()
    }
    paths.update({digest(direct_path(p)): p for p in standards.glob("*.adoc")})
    refs = {}
    for key, src in packet["sources"].items():
        ref = row["references"][key]
        if ref["digest"] != src["digest"] or ref["digest"] not in paths:
            raise ValueError("Unregistered packet source")
        refs[key] = dict(ref, source=ref["digest"])
    catalog = dict(packet=row["packet"], references=refs)

    def reader(h):
        return paths[h].read_bytes()

    options = dict(catalog=catalog, read_source=reader)
    inspect_panel(packet, dict(spec_refs=[], rtl_refs=[], test_refs=[]), **options)
    return options


def sources(work, roots, trust=None):
    """Index allowed archives. Only a separately pinned build record can attest source lineage."""
    out = []
    for root in roots:
        for archive in (root, root / work.name / "native", root / work.name):
            if not (archive / (rtl_top(work, work.name) + "_RTL")).is_dir():
                continue
            result = discover(work, archive, work.name)
            for pair in result["sources"]:
                binding = None
                if trust:
                    file, checksum = trust
                    build = checked(direct_path(file), checksum)
                    rtl = work / (rtl_top(work, work.name) + "_RTL")
                    inventory = {
                        str(p.relative_to(rtl)): digest(direct_path(p))
                        for p in rtl.rglob("*")
                        if p.suffix.lower() in {".v", ".sv", ".vh", ".svh"}
                    }
                    if (
                        build.get("unit") == work.name
                        and build.get("rtl") == inventory
                        and build.get("design_revision") == pair["design"]["revision"]
                        and build.get("design_sha256") == pair["design"]["sha256"]
                        and build.get("build_command")
                        and build.get("toolchain")
                    ):
                        binding = checksum
                data = dict(
                    material=pair,
                    build_receipt=binding,
                    scope="operator_attested_build" if binding else "matching_inventory_only",
                )
                if data not in out:
                    out.append(data)
    return out


def dispatch(work, stage, requests, call, seen):
    if not requests:
        return {}
    if stage != "reassessment":
        for key, (role, prompt, folder, validate) in requests.items():
            # Keep the exact wire format for an already-started legacy assignment.
            prior = folder / "1/request.json"
            if prior.exists() and read(prior)["input"][-1]["content"][0]["text"] == prompt:
                continue
            requests[key] = role, READ_ONLY + prompt, folder, validate
    batch(work, stage, requests, call)
    values = {}
    for key, (_, prompt, folder, validate) in requests.items():
        doc = read(folder / "sealed.json")
        run = folder / str(doc["attempt"])
        raw = verify_run(run, doc["receipt"], prompt, seen)
        try:
            value = validate(raw)
        except ReviewCitationError:
            if stage != "reassessment":
                raise
            value = rejected_review(raw)
        except InvalidIntervention:
            if stage != f"investigate-{folder.name}":
                raise
            value = rejected_intervention(raw)
        except AlignmentCitationError:
            if stage != "alignment":
                raise
            # batch() has independently replayed the entire exhausted attempt history.
            value = rejected_alignment(raw)
        if value != doc["value"]:
            raise ValueError("Unbound supplementary response")
        values[key] = dict(
            value=value, receipt=doc["receipt"], session=read(run / "receipt.json")["sessions"][0]
        )
    return values


def remedy(work, standards, call, seen):
    panel = work / "panel"
    requests, checks, results = {}, {}, {}
    for row, sealed in zip(read(panel / "catalog.json"), read(panel / "sealed.json"), strict=True):
        h = row["packet"]
        packet = checked(panel / "inputs" / (h + ".json"), h)
        options = registry(work, standards, row, packet)
        for role, v in zip("abc", sealed["opinions"], strict=True):
            op = v["opinion"]
            status = inspect_panel(packet, op, **options)["status"]
            key = row["item"].replace(".", "_") + "_" + role
            results[key] = dict(status=status, packet=h, original=fingerprint(op))
            if status != "needs_citation":
                continue
            ticket = correction_request(packet, op, **options)
            prompt = (
                "只校正文中已出现的错误定位，不猜测，不补充论证。仅输出 JSON "
                '{"ticket":"原票据","corrections":[{"ref":"原编号","target":"同源编号","quote":"唯一原文"}]}。'
                "不能唯一定位时 corrections 为空。\n" + canonical(ticket)
            )

            def validate(value, ticket=ticket):
                if (
                    set(value) != {"ticket", "corrections"}
                    or value["ticket"] != ticket["ticket"]
                    or not isinstance(value["corrections"], list)
                ):
                    raise ValueError("Different locator request")
                return value

            requests[key] = ("rca_locator", prompt, work / "addenda" / key, validate)
            checks[key] = (packet, op, options)
    for key, answer in dispatch(work, "locators", requests, call, seen).items():
        packet, op, options = checks[key]
        try:
            view = supplement_panel(packet, op, answer["value"], **options)
        except (ValueError, TypeError, KeyError):
            view = None
        results[key].update(locator=answer["receipt"], separate_view=view)
    seal(work / "addenda/verified.json", results)
    return results


def choose(action, packet, tools):
    if (
        not isinstance(action, dict)
        or action.get("tool") not in tools
        or not all(isinstance(action.get(k), str) and action[k].strip() for k in ("hypothesis", "falsifier"))
    ):
        raise ValueError("Unknown investigation or missing falsifier")
    name = action["tool"]
    fields = {"tool", "hypothesis", "falsifier"}
    if name == "picker":
        fields.update({"node", "edits"})
        (sample,) = [n for n in packet["native"] if n["node"] == action["node"] and n["status"] == "FAIL"]
        if not isinstance(action["edits"], list) or any(
            set(e) != {"cycle", "pin", "value"} for e in action["edits"]
        ):
            raise ValueError("Expected only registered edits")
        if set(action) != fields:
            raise ValueError("Unexpected investigation arguments")
        vectors(sample["clock_data"], action["edits"])
    if set(action) != fields:
        raise ValueError("Unexpected investigation arguments")
    return action


def decision(answer, packet, extra):
    if (
        set(answer) != {"binding", "parts"}
        or answer.get("binding") != fingerprint(extra)
        or len(answer["parts"]) != len(packet["focus"])
    ):
        raise ValueError("Stale or partial reassessment")
    lines = _lines(packet)
    for i, part in enumerate(answer["parts"], 1):
        if (
            type(part["i"]) is not int
            or part["i"] != i
            or part["obligation"] not in ("violated", "allowed", "unspecified", "inapplicable", "conflicting")
            or part["test"] not in ("valid", "invalid", "unknown")
            or not all(
                isinstance(part[k], str) and part[k].strip()
                for k in ("driver", "condition", "consumer", "basis", "counterexample")
            )
            or not isinstance(part["citations"], list)
        ):
            raise ValueError("Incomplete reassessment")
        refs = set()
        for cite in part["citations"]:
            ref = cite["ref"]
            if ref in refs or ref not in lines or not lines[ref].strip() or cite["quote"] != lines[ref]:
                raise ValueError("Unverified supplementary reference")
            refs.add(ref)
        if part["obligation"] in ("allowed", "violated") and not {"S", "R"} <= {k[0] for k in refs}:
            raise ValueError("Missing applicable rule or mechanism")
        if part["test"] == "invalid" and not any(k.startswith("T") for k in refs):
            raise ValueError("Missing test evidence")
    return answer


def located_decision(answer, packet, extra):
    """Keep the model's exact locations. Resolve text only from the frozen packet."""
    if (set(answer) != {"binding", "parts"} or answer["binding"] != fingerprint(extra)
            or not isinstance(answer["parts"], list) or len(answer["parts"]) != len(packet["focus"])
            or any(type(p["i"]) is not int or p["i"] != i or "gap" in p
                   for i, p in enumerate(answer["parts"], 1))):
        raise ValueError("Stale or partial reassessment")
    lines = _lines(packet)
    parts = []
    for part in answer["parts"]:
        refs = part["citations"]
        if not isinstance(refs, list) or any(type(r) is not str for r in refs):
            raise ValueError("Malformed supplementary locator")
        if len(set(refs)) != len(refs) or any(not lines.get(r, "").strip() for r in refs):
            raise ReviewCitationError("Unknown supplementary locator")
        parts.append(dict(part, citations=[dict(ref=r, quote=lines[r]) for r in refs]))
    return decision(dict(answer, parts=parts), packet, extra)


def review_request(folder, task, packet, extra):
    prefix = (
        task + "不推测其他人的判断。源码同版候选不等于构建证明，控制差异不证明义务。仅返回 JSON，"
        "包含 binding 和逐项 parts。每项包含 i（从1开始）、obligation（violated/allowed/unspecified/inapplicable/conflicting）、"
        "test（valid/invalid/unknown）、driver、condition、consumer、basis、counterexample、citations。"
    )
    binding = "\n" + canonical(dict(binding=fingerprint(extra), material=extra))
    required = "明确义务须引 S 和 R，测试无效须引 T。"
    old = prefix + "citations 为 ref、quote 数组，quote 逐字复制编号空格后的整行。" + required + binding
    fresh = LOCATOR_GUARD + prefix + (
        'citations 是不重复的行号字符串数组，例如 ["S1L23","R1L3"]。仅选 packet.sources 内非空行，'
        '不得照抄示例、摘录原文或使用范围。系统将按编号提取整行。无适用依据保留未知。'
    ) + required + binding
    sealed = folder / "sealed.json"
    prior = folder / "1/request.json"
    if sealed.exists():
        signature = read(sealed)["prompt"]
    elif prior.exists():
        original = read(prior)["input"][-1]["content"][0]["text"]
        signature = sha256(original.encode()).hexdigest()
    else:
        signature = sha256(fresh.encode()).hexdigest()
    if signature == sha256(fresh.encode()).hexdigest():
        return fresh, lambda value: located_decision(value, packet, extra)
    if signature == sha256(old.encode()).hexdigest():
        prompt = old if sealed.exists() else REVIEW_GUARD + old
    elif signature == sha256((REVIEW_GUARD + old).encode()).hexdigest():
        prompt = REVIEW_GUARD + old
    else:
        raise ValueError("Unknown reassessment request")
    return prompt, lambda value: decision(value, packet, extra)


def reconcile(left, right):
    if left["binding"] != right["binding"]:
        raise ValueError("Different review scope")
    results = []
    for a, b in zip(left["parts"], right["parts"], strict=True):
        if left.get("gap") == "invalid_review_citations" or right.get("gap") == "invalid_review_citations":
            if a["i"] != b["i"]:
                raise ValueError("Different review indices")
            results.append(dict(i=a["i"], contracts=[], tests=[], status="unresolved", gap="invalid_review_citations"))
            continue
        contracts = {a["obligation"], b["obligation"]}
        state = "unresolved"
        if len(contracts) > 1 or "conflicting" in contracts:
            state = "conflict"
        elif contracts <= {"violated", "allowed"}:
            state = "needs_signed_audit"
        results.append(
            dict(i=a["i"], contracts=sorted(contracts), tests=sorted({a["test"], b["test"]}), status=state)
        )
    return results


def experiment_path(work, packet):
    # The signed source tree is never the destination of a Picker experiment.
    import re

    if not re.fullmatch(r"[0-9a-f]{64}", packet):
        raise ValueError("Invalid experiment packet")
    return work.parent / "counterfactuals" / work.name / packet


def investigate(work, archives, call, seen, *, steps=2, trust=None, offline=False):
    if type(steps) is not int or not 1 <= steps <= 4:
        raise ValueError("Expected 1..4 steps")
    panel = work / "panel"
    view = explore(panel, independent=True)
    evidence = sources(work, archives, trust)
    active = {}
    for row in view["items"]:
        if row["status"] != "investigate":
            continue
        h = row["packet"]
        packet = checked(panel / "inputs" / (h + ".json"), h)
        tools = {"finish": None}
        if evidence:
            tools["sources"] = evidence
        traces = row["blind_request"]["traces"]
        if traces:
            tools["trace"] = traces
        if any(
            n.get("clock_data") and n["status"] == "FAIL" and n["clock_data"]["edges"] <= 1024
            for n in packet["native"]
        ):
            tools["picker"] = None
        active[row["item"].replace(".", "_")] = dict(
            packet=packet, tools=tools, history=[], folder=work / "investigation" / h
        )
    for turn in range(steps):
        requests = {}
        for key, x in active.items():
            if not x["tools"] or set(x["tools"]) == {"finish"}:
                continue
            prompt = (
                "从可用工具中选一项核查机制与相反解释。sources 查同版候选声明，trace 查控制和载荷路径，"
                "picker 改动一个失败节点的实际输入，finish 结束。仅返回 JSON，包含 tool、hypothesis、falsifier。"
                "仅 picker 再加 node 及 edits 数组，元素为 cycle、pin、value。周期从 0 开始，使用 settled 驱动值，"
                "不得修改复位或时钟，最多16处。不得执行代码。\n"
                + canonical(dict(packet=x["packet"], available=sorted(x["tools"]), observations=x["history"]))
            )
            requests[key] = (
                "rca_investigator",
                prompt,
                x["folder"] / str(turn),
                lambda value, x=x: choose(value, x["packet"], x["tools"]),
            )
        for key, answer in dispatch(work, f"investigate-{turn}", requests, call, seen).items():
            x = active[key]
            action = answer["value"]
            tool = action["tool"]
            if tool == "rejected":
                x["history"].append(dict(action=action, result=None, receipt=answer["receipt"]))
                x["tools"].pop("picker")
                continue
            result = x["tools"].pop(tool)
            if tool == "finish":
                x["tools"].clear()
            if tool == "picker":
                dest = experiment_path(work, x["folder"].name)
                result = probe(work, dest, action["node"], action["edits"], execute=not offline)
            x["history"].append(dict(action=action, result=result, receipt=answer["receipt"]))
    requests = {}
    for key, x in active.items():
        extra = dict(
            packet=x["packet"],
            observations=[
                dict(
                    tool=v["action"]["tool"],
                    result=v["result"],
                    intervention={k: v["action"][k] for k in ("node", "edits") if k in v["action"]},
                )
                for v in x["history"]
                if v["result"] is not None
            ],
        )
        for role, task in (
            ("reviewer", "独立核查适用义务、测试判据和机制。"),
            ("challenger", "主动寻找相反解释、无效交易和不适用条款。"),
        ):
            folder = x["folder"] / role
            prompt, validate = review_request(folder, task, x["packet"], extra)
            requests[key + "_" + role] = ("rca_" + role, prompt, folder, validate)
    replies = dispatch(work, "reassessment", requests, call, seen)
    result = {}
    for key, x in active.items():
        reviews = [replies[key + "_" + r] for r in ("reviewer", "challenger")]
        result[key] = dict(
            history=x["history"],
            reviews=reviews,
            parts=reconcile(*(r["value"] for r in reviews)),
            remaining=sorted(set(x["tools"]) - {"finish"}),
        )
    seal(work / "investigation/verified.json", result)
    return result


AXES = ("driver", "obligation", "condition", "consumer")


def check_alignment(answer, material):
    if (
        answer.get("binding") != fingerprint(material)
        or set(answer["axes"]) != set(AXES)
        or set(answer) != {"binding", "axes"}
    ):
        raise ValueError("Changed cross-report scope")
    for row in answer["axes"].values():
        if row["match"] not in ("same", "different", "unknown") or not row["basis"].strip():
            raise ValueError("Missing alignment evidence")
        refs = row.get("refs", {})
        if not isinstance(refs, dict) or set(refs) - set(material):
            raise AlignmentCitationError("Unknown alignment member")
        if row["match"] != "unknown" and set(refs) != set(material):
            raise AlignmentCitationError("Each decisive axis must cover all group members")
        for member, ref in refs.items():
            values = ref if isinstance(ref, list) else [ref]
            lines = material[member]["lines"]
            if (not values or any(type(v) is not str or not lines.get(v, "").strip() for v in values)
                    or len(values) != len(set(values))):
                raise AlignmentCitationError("Unknown alignment reference")
    return answer


def resolution(a, b):
    if a["binding"] != b["binding"]:
        raise ValueError("Different comparison scopes")
    if any(x.get("gap") == "invalid_member_citations" for x in (a, b)):
        return "unresolved"
    matches = {k: [v["axes"][k]["match"] for v in (a, b)] for k in AXES}
    if any(v == ["different", "different"] for v in matches.values()):
        return "separate_scopes"
    if all(v == ["same", "same"] for v in matches.values()):
        return "same_scope_needs_engineering_review"
    return "unresolved"


MAX_INPUT_CHARS = 1_048_576


def local_limit_receipt(folder, prompt):
    """Bind an interrupted batch's local CLI rejection. No model request was sent."""
    if not folder.exists() and not folder.is_symlink():
        return None
    run = folder / "1"
    if (folder.is_symlink() or run.is_symlink() or set(folder.iterdir()) != {run}
            or {p.name for p in run.iterdir()} != {"receipt.json", "events.json"}
            or any(p.is_symlink() for p in run.iterdir())):
        raise ValueError("Unexpected oversize assignment history")
    meta = read(run / "receipt.json")
    sid, = meta["sessions"]
    if (len(prompt) <= MAX_INPUT_CHARS or meta["prompt"] != sha256(prompt.encode()).hexdigest()
            or meta["backend"] != "codex" or meta["process"] != "bwrap --unshare-all"
            or meta["exit_code"] != 1 or meta["calls"] or meta["finals"] or meta["usage"]
            or any(k in meta for k in ("output", "completed", "request", "status"))
            or not sid or read(run / "events.json") != [dict(thread_id=sid, type="thread.started")]
            or not meta["stderr"].startswith("Error: turn/start: turn/start failed: Input exceeds")
            or json.loads(meta["stderr"].partition("data: ")[2]) != dict(
                input_error_code="input_too_large", max_chars=MAX_INPUT_CHARS, actual_chars=len(prompt))):
        raise ValueError("Unverified local input limit")
    return dict(session=sid, receipt=digest(run / "receipt.json"), events=digest(run / "events.json"))


def arbitrate(work, groups, call, seen):
    panel = work / "panel"
    packets = {}
    for row in read(panel / "catalog.json"):
        h = row["packet"]
        packets[row["item"]] = (h, checked(panel / "inputs" / (h + ".json"), h))
    requests, scopes = {}, {}
    for i, group in enumerate(groups):
        if not group["cross_report"] and group["status"] != "conflict":
            continue
        if len(group["members"]) < 2:
            continue
        material = {}
        for member in group["members"]:
            key, n = member.rsplit("-", 1)
            h, packet = packets[key]
            source = _lines(packet)
            material[member] = dict(packet=h, claim=packet["focus"][int(n) - 1], lines=source)
        tag = f"group_{i}"
        scopes[tag] = dict(members=list(material), blind_status=group["status"])
        if len(canonical(material).encode()) > 1400000:
            scopes[tag].update(status="unresolved", gap="oversize_comparison")
            continue
        assignments = {}
        for role, task in (
            ("reviewer", "寻找同一来源的共同因果链。"),
            ("challenger", "主动寻找可分离的场景与不同根因。"),
        ):
            prompt = (
                task
                + "禁止调用工具或执行命令。仅比较范围，不推测投票。只返回 JSON 包含 binding 和 axes。axes 包含 driver、obligation、"
                "condition、consumer 四项，各包含 match (same/different/unknown)、basis 以及 refs 对象。"
                "明确判定时 refs 必须以每个成员编号为键，对应其材料中存在的行编号，证据不足用 unknown。\n"
                + canonical(dict(binding=fingerprint(material), members=material))
            )
            assignments[tag + "_" + role] = (
                "rca_" + role,
                prompt,
                work / "alignment" / tag / role,
                lambda value, material=material: check_alignment(value, material),
            )
        if any(len(READ_ONLY + job[1]) > MAX_INPUT_CHARS for job in assignments.values()):
            rejected = {}
            for role, prompt, folder, _ in assignments.values():
                receipt = local_limit_receipt(folder, READ_ONLY + prompt)
                if receipt:
                    rejected[role] = receipt
            scopes[tag].update(status="unresolved", gap="oversize_comparison", local_rejections=rejected)
            continue
        requests.update(assignments)
    replies = dispatch(work, "alignment", requests, call, seen)
    for tag, row in scopes.items():
        if "gap" in row:
            continue
        a, b = [replies[tag + "_" + r] for r in ("reviewer", "challenger")]
        row.update(status=resolution(a["value"], b["value"]), reviews=[a, b])
        if any("gap" in answer["value"] for answer in (a, b)):
            row["gap"] = "invalid_member_citations"
    seal(work / "alignment/verified.json", scopes)
    return scopes
