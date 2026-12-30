"""Prepare a compact, immutable review workspace from one sealed root group."""

from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
import shutil

from ..claim_review.active import local_limit_receipt
from ..claim_review.citations import _lines
from ..claim_review.receipts import READ_ONLY, canonical, checked, verify_run
from ..validation import fingerprint
from .archive import read, require, digest, inventory
from .contract import write

STAGES = ("panel", "investigate", "counter", "merge")


def previous_group(work, index):
    group = read(work / "group/verified.json")[index]
    seal = read(work / "group/sealed.json")
    task = work / "group" / str(seal["attempt"])
    prompt = read(task / "request.json")["input"][-1]["content"][0]["text"]
    raw = verify_run(task, seal["receipt"], prompt, set())
    require(
        seal["prompt"] == sha256(prompt.encode()).hexdigest() and raw == seal["value"],
        "Unbound prior grouping",
    )
    require(
        any(
            set(row["members"]) == set(group["members"])
            and row["driver"] == group["driver"]
            and row["obligation"] == group["obligation"]
            for row in raw
        ),
        "No signed group match",
    )
    catalog = {row["item"]: row for row in read(work / "panel/catalog.json")}
    packets = {}
    members = {}
    for key in group["members"]:
        item, part = key.rsplit("-", 1)
        h = catalog[item]["packet"]
        if item not in packets:
            packets[item] = checked(work / "panel/inputs" / (h + ".json"), h)
        claim = packets[item]["focus"][int(part) - 1]
        members[key] = dict(packet=h, claim=claim, lines=_lines(packets[item]))
    legacy = {}
    for role, focus in (
        ("reviewer", "寻找同一来源的共同因果链。"),
        ("challenger", "主动寻找可分离的场景与不同根因。"),
    ):
        # Reconstruct solely for verifying the historical local rejection. Never send this payload.
        prompt = (
            READ_ONLY
            + focus
            + "禁止调用工具或执行命令。仅比较范围，不推测投票。只返回 JSON 包含 binding 和 axes。axes 包含 driver、obligation、"
            "condition、consumer 四项，各包含 match (same/different/unknown)、basis 以及 refs 对象。"
            "明确判定时 refs 必须以每个成员编号为键，对应其材料中存在的行编号，证据不足用 unknown。\n"
            + canonical(dict(binding=fingerprint(members), members=members))
        )
        folder = work / "alignment" / f"group_{index}" / role
        meta = dict(characters=len(prompt), sha256=sha256(prompt.encode()).hexdigest())
        if (folder / "1/receipt.json").exists() and not (folder / "sealed.json").exists():
            meta["local_rejection"] = local_limit_receipt(folder, prompt)
        legacy[role] = meta
    return group, packets, members, legacy


def rebuild(prepared):
    """Losslessly reconstruct both the file inventory and packet contents before accepting citations."""
    registration = read(prepared / "claim.json")
    catalog = read(prepared / registration["index"])
    rebuilt = {}
    for item, record in catalog.items():
        body = read(prepared / record["path"])
        sources = {}
        for label, desc in body["sources"].items():
            info = record["sources"][label]
            path = prepared / info["file"]
            require(desc["digest"] == info["digest"], "Different indexed source")
            if info["kind"] == "source":
                require(digest(path) == desc["digest"], "Changed indexed file")
                lines = dict(enumerate(path.read_text().splitlines(), 1))
            else:
                lines = {
                    int(line.partition(" ")[0][1:]): line.partition(" ")[2]
                    for line in path.read_text().splitlines()
                }
            raw = "\n".join(f"{label}L{idx} {lines[idx][:length]}" for idx, length in desc["lines"])
            sources[label] = {k: v for k, v in desc.items() if k not in ("lines", "trailing")}
            sources[label]["text"] = raw + ("\n" if desc["trailing"] else "")
        body["sources"] = sources
        body["native"] = [read(prepared / v["file"]) for v in body["native"]]
        require(
            sha256(canonical(body).encode()).hexdigest() == record["sha256"], f"Non-reversible packet {item}"
        )
        rebuilt[item] = body
    for key, m in registration["members"].items():
        item, part = key.rsplit("-", 1)
        require(
            m["item"] == item
            and m["packet"] == catalog[item]["path"]
            and m["claim"] == rebuilt[item]["focus"][int(part) - 1],
            "Different member mapping",
        )
    return rebuilt


def generic_inputs(prepared, unit):
    """Expose the copied DUT to the official Generic workflow, sharing only immutable local copies."""
    require(unit.isidentifier() and prepared.absolute() == prepared.resolve(), "Invalid Generic workspace")
    # RTL2Spec's Generic reader requires inputs/<DUT>. The view uses the local
    # immutable copies, no path or link into the operator's source workspace.
    base = prepared / (unit + "_RTL")
    view = prepared / "inputs" / unit
    view.mkdir(parents=True)
    files = []
    for source in sorted(base.rglob("*")):
        if source.suffix.lower() not in (".sv", ".v", ".vh", ".svh"):
            continue
        require(source.is_file() and source.resolve(strict=True) == source, "Unexpected Generic source")
        relative = source.relative_to(base)
        target = view / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.hardlink_to(source)
        if source.suffix.lower() in (".sv", ".v"):
            files.append(relative.as_posix())
    require(files, "A Generic view needs at least one source file")
    write(view / "rtl2spec.json", dict(files=files, include_dirs=[], defines={}, parameters={}))


def stage_group(work, index, project, job, guide=None):
    """The project is a pre-verified local source snapshot. Do not copy historic votes or conclusions."""
    group, packets, members, legacy = previous_group(work, index)
    upstream = checked(work / "inputs.lock", read(work / "record.json")["inputs"])
    local = inventory(project)
    require(
        all(upstream.get(k) == v for k, v in local.items() if k != "ut_project/results/input_inventory.json"),
        "Different project revision",
    )
    prepared = job / "prepared"
    shutil.copytree(project, prepared)
    files = {h: k for k, h in local.items()}
    sources = {}
    catalog = {}
    grouped = {}
    lookup = {}
    for item, packet in packets.items():
        body = {k: v for k, v in packet.items() if k not in ("sources", "native")}
        body["native"] = []
        for observation in packet["native"]:
            content = fingerprint(observation)
            dest = f"evidence/observations/{content}.json"
            if not (prepared / dest).exists():
                write(prepared / dest, observation)
            body["native"].append(dict(node=observation["node"], status=observation["status"], file=dest))
        locations = {}
        for label, src in packet["sources"].items():
            h = src["digest"]
            path = files.get(h, "evidence/excerpts/" + h + ".txt")
            rows = grouped.setdefault(h, {})
            order = []
            for token, line in _lines({"sources": {label: src}}).items():
                n = int(token.split("L")[-1])
                prior = rows.get(n, line)
                require(prior.startswith(line) or line.startswith(prior), "Conflicting revision")
                rows[n] = max((prior, line), key=len)
                order.append([n, len(line)])
            locations[label] = {
                **{k: v for k, v in src.items() if k != "text"},
                "lines": order,
                "trailing": src["text"].endswith("\n"),
            }
            sources[h] = path
            lookup[item, label] = dict(
                file=path,
                digest=h,
                kind="source" if h in files else "numbered excerpt",
                name=src["path"],
                rows=len(order),
            )
        body["sources"] = locations
        dest = f"evidence/packets/{item}.json"
        write(prepared / dest, body)
        catalog[item] = dict(
            path=dest,
            sha256=sha256(canonical(packet).encode()).hexdigest(),
            sources={k: lookup[item, k] for k in locations},
            failures=[v["node"] for v in body["native"] if v["status"] == "FAIL"],
        )
    for h, rows in grouped.items():
        p = prepared / sources[h]
        if h in files:
            lines = p.read_text().splitlines()
            require(
                all(n > 0 and lines[n - 1].startswith(line) for n, line in rows.items()),
                "Mismatched source line",
            )
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("".join(f"L{n} {text}\n" for n, text in sorted(rows.items())))

    # The catalog references canonical paths; only material absent from the verified
    # project needs a separate excerpt. Numeric ranges preserve per-packet scope.
    def ranges(numbers):
        runs = []
        for n in sorted(numbers):
            if runs and runs[-1][1] + 1 == n:
                runs[-1][1] = n
            else:
                runs.append([n, n])
        return ",".join(str(a) if a == z else f"{a}-{z}" for a, z in runs)

    table_rows = ["item\tlabel\tpath\tregistered original line numbers"]
    for item in sorted(packets):
        for alias, src in packets[item]["sources"].items():
            token_rows = _lines({"sources": {alias: src}})
            allowed = [int(t.split("L")[-1]) for t, v in token_rows.items() if v.strip()]
            table_rows.append(f"{item}\t{alias}\t{sources[src['digest']]}\t{ranges(allowed)}")
    (prepared / "evidence/map.tsv").write_text("\n".join(table_rows) + "\n")

    # Supply only the verified build assets, never historical run directories or live service state.
    unit = read(project / "ut_project/results/input_inventory.json")["dut"]
    for name, h in upstream.items():
        if name.startswith("ut_project/dut/" + unit + "/") and not name.endswith((".dat", ".pyc", ".fst")):
            src = work / name
            require(src.is_file() and not src.is_symlink() and digest(src) == h, "Unverified DUT asset")
            target = prepared / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as dst:
                dst.write(src.read_bytes())
            require(digest(target) == h, "Different transferred asset")
    generic_inputs(prepared, unit)
    (prepared / "rca_output").mkdir()
    # Index the signed observations without putting any source, trace values or verdicts in a prompt.
    traces = ["packet\tstatus\tpytest nodeid\tscope\tclock\tedges\tobservation file"]
    for item, entry in sorted(catalog.items()):
        seq = read(prepared / entry["path"])["native"]
        for row in seq:
            ctx = read(prepared / row["file"]).get("clock_data") or {}
            traces.append(
                "\t".join(
                    str(v)
                    for v in (
                        item,
                        row["status"],
                        row["node"],
                        ctx.get("scope", ""),
                        ctx.get("clock", ""),
                        ctx.get("edges", ""),
                        row["file"],
                    )
                )
            )
    (prepared / "evidence/observations.tsv").write_text("\n".join(traces) + "\n")
    (prepared / "evidence/TOOLS.md").write_text(
        "# 原生工具查询\n\n从 observations.tsv 找到完整 pytest nodeid。RunToffee 的 targets 必须使用完整名称。"
        "验证一个节点时只跑该节点，记录返回的 run。单个 FAIL 是观察值。\n\n"
        "WaveInfo 的目录查询可用 signal_query=** 或 **.信号名，单星号只匹配一级路径。"
        "采集数值时不传 signal_query、signal_offset、signal_limit、signal_metadata、events 或 cycle。"
        "如果接口要求所有默认参数，使用 signal_query=**、signal_offset=0、signal_limit=100、signal_metadata=false。"
        "使用 run、test_case_name、signal_groups、begin_time、end_time。signal_groups 内 clocks、inputs、outputs、internal 各列完整层次路径。"
        "至少一个输入和一个输出。时间范围为左闭右开，按时钟时间戳，不用周期号代替。"
        "只有返回的 timeline 属于数值证据。若连续三次未能取得，记录错误和缺口，回到已封存证据；不重试相同查询。\n"
    )
    if guide is not None:
        require(guide.is_file() and guide.name == "ut_waveform.md", "Use the official WaveInfo guide")
        (prepared / "guide_doc").mkdir(exist_ok=True)
        shutil.copyfile(guide, prepared / "guide_doc/ut_waveform.md")
    table = {
        key: dict(item=key.rsplit("-", 1)[0], claim=v["claim"], packet=catalog[key.rsplit("-", 1)[0]]["path"])
        for key, v in members.items()
    }
    write(prepared / "evidence/index.json", catalog)
    registration = dict(
        group=index,
        members=table,
        index="evidence/index.json",
        sources=len(sources),
        trace_index="evidence/observations.tsv",
        tool_help="evidence/TOOLS.md",
        axes=["driver", "obligation", "condition", "consumer"],
        scope="increment_only",
        confirmation_eligible=False,
    )
    write(prepared / "claim.json", registration)
    write(
        job / "origin.json",
        dict(
            group=index,
            group_sha256=fingerprint(group),
            legacy=legacy,
            sources=len(sources),
            references=sum(len(x["sources"]) for x in packets.values()),
            prompt_chars=len(canonical(registration)),
            source_lock=digest(work / "inputs.lock"),
        ),
    )
    require(rebuild(prepared) == packets, "Different frozen evidence")
    write(job / "input.json", inventory(prepared))
    print(
        "members",
        len(table),
        "sources",
        len(sources),
        "old",
        [v["characters"] for v in legacy.values()],
        "compact",
        len(canonical(registration)),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("work", type=Path)
    p.add_argument("group", type=int)
    p.add_argument("project", type=Path)
    p.add_argument("job", type=Path)
    p.add_argument("--wave-guide", type=Path)
    a = p.parse_args()
    stage_group(a.work, a.group, a.project, a.job, a.wave_guide)
