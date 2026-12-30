"""Pre-register a probe against a reproduced trace. No model or tool dispatch."""

import ast
import difflib
import json
import re

from ..claim_review.wave_context import decode_wave_context
from ..delta import inventory
from ..validation import fingerprint
from .archive import read, require

FIELDS = ("hypothesis", "driver", "condition", "consumer", "obligation", "falsifier")


def write(path, value):
    if path.absolute() != path.resolve():
        raise ValueError("Cannot write an artifact through a linked path")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
    path.chmod(0o444)


def prediction(original, target, controls, cycle, signal, witness, protocol=None):
    archive = read(original / "archive.json")
    runs = archive["runs"]
    require(inventory(original / "inputs") == read(original / "inputs.json"), "Original input drift")
    require(
        target in runs["rows"]
        and controls
        and len(set(controls)) == len(controls)
        and all(runs["suite"].get(n) == "PASS" for n in controls),
        "Invalid selection",
    )
    ctx = read(original / "signals.json")[target]
    if protocol and protocol.get("extra_witness"):
        from .signals import extend

        item = read(original.parent / "witness.json")
        require(item["target"] == target, "Different witness target")
        ctx = extend(ctx, item["contexts"]["replay"])
    rows = decode_wave_context(ctx)["rows"]
    require(
        type(cycle) is int
        and 0 <= cycle < len(rows)
        and signal != witness
        and ctx["directions"][signal] == "Output"
        and ctx["directions"][witness] == "Implicit"
        and all(ctx["widths"][k] == 1 for k in (signal, witness)),
        "Expected output and internal bit",
    )
    values = rows[cycle]["settled"]
    require(all(values[k] in (0, 1) for k in (signal, witness)), "Unknown state")
    keys = [k for k in values if k in (signal, witness) or k.endswith(("_req_ready", "_req_valid", "lqFull"))]
    if protocol:
        keys.extend(k for k in protocol.get("additional_pins", ()) if k not in keys)
    window = [
        {p: {k: row[p][k] for k in keys} for p in ("before", "settled")} | {"cycle": row["cycle"]}
        for row in rows[max(0, cycle - 2) : cycle + 2]
    ]
    claim = dict(
        probe_only=True,
        dut=runs["dut"],
        seed=runs["seed"],
        target=target,
        controls=controls,
        original=runs["original"],
        replay=runs["replay"],
        inputs=fingerprint(archive["inputs"]),
        failures={n: r["full"]["first"] for n, r in runs["rows"].items()},
        cycle=cycle,
        phase="settled",
        signal=signal,
        witness=witness,
        window=window,
        before=values[signal],
        witness_before=values[witness],
        schema=dict(
            candidates=[
                dict(
                    id="A",
                    line="原始顶层 sv 的十进制行号，整数",
                    **{k: "非空字符串" for k in FIELDS},
                    expected=1 - values[signal],
                    witness_expected="整数 0 或 1，预测该内部信号在上述采样点的值",
                    other_failures="unchanged 或 recovered",
                )
            ]
        ),
        constraints="顶层单行赋值 RHS 的一个布尔表达式，使用已有信号，禁止常量、宏和新增语句。"
        "A、B 各一个，针对同一 target 的不同因果解释，作用行不同，均预测目标首错消失。"
        "独立预测内部状态和其余失败，写明正常路径为何保留。不得据此确认设计义务或系统可达性。",
    )

    if protocol:
        require(
            protocol.get("witness_policy") in ("restore", "preserve", "contrast"), "Unknown witness policy"
        )
        require(protocol.get("focused") is True, "Expected focused target selection")
        from .signals import observation_window

        claim["protocol"] = protocol
        claim["native_window"] = observation_window(ctx, cycle, signal, witness, protocol)
        if protocol.get("clear_guard"):
            claim["schema"]["candidates"][0]["operation"] = "replace 或 clear"
        claim["schema"]["candidates"][0]["other_failures"] = (
            "unchanged 或 recovered；若只预测部分其他失败恢复可用对象 {recovered:[完整失败节点名,...]}，未列出的默认 unchanged"
        )
        claim["failures"] = {
            n: f if n == target else dict(first_sha256=fingerprint(f), location=f[1])
            for n, f in claim["failures"].items()
        }
        claim["constraints"] += protocol["guidance"]
    return claim


def freeze(claim, plan, baseline):
    require(claim["probe_only"] is True and set(plan) == {"candidates"}, "Probe only")
    items = plan["candidates"]
    require(
        isinstance(items, list)
        and len(items) == 2
        and [v["id"] for v in items] == ["A", "B"]
        and items[0]["line"] != items[1]["line"]
        and items[0]["hypothesis"] != items[1]["hypothesis"],
        "Need distinct competing interventions",
    )
    for v in items:
        other = v.get("other_failures")
        if isinstance(other, dict):
            require(
                set(other) == {"recovered"}
                and type(other["recovered"]) is list
                and other["recovered"]
                and set(other["recovered"]) <= set(claim["failures"]) - {claim["target"]}
                and len(other["recovered"]) == len(set(other["recovered"])),
                "Invalid cross-failure prediction",
            )
        if v.get("operation") == "clear":
            require(
                claim.get("protocol", {}).get("clear_guard") is True and v["driver"] == claim["witness"],
                "Only the declared witness register may receive a guarded clear",
            )
        require(
            v.keys() == claim["schema"]["candidates"][0].keys()
            and all(isinstance(v[k], str) and v[k].strip() for k in FIELDS)
            and type(v["line"]) is int
            and v["line"] > 0
            and type(v["expected"]) is int
            and v["expected"] == 1 - claim["before"]
            and type(v["witness_expected"]) is int
            and v["witness_expected"] in (0, 1)
            and v.get("operation", "replace") in ("replace", "clear")
            and (isinstance(other, dict) or other in ("unchanged", "recovered")),
            "Invalid prediction",
        )
    require(
        any(items[0][k] != items[1][k] for k in ("witness_expected", "other_failures")),
        "Indistinguishable predictions",
    )
    return dict(claim=claim, candidates=items, baseline=fingerprint(baseline))


def _check_expression(previous, proposed, driver, source):
    """Reject a vacuous edit in the supported one-bit, bitwise expression subset."""

    def parse(expr):
        require(
            len(expr) <= 240 and re.fullmatch(r"[a-zA-Z_0-9~!&|^() \t]+", expr),
            "Expected a small Boolean expression",
        )
        try:
            return ast.parse(expr.strip().replace("!", "~"), mode="eval").body
        except SyntaxError as exc:
            raise ValueError("Invalid Boolean RHS") from exc

    old, new = map(parse, (previous, proposed))
    names = sorted({t.id for root in (old, new) for t in ast.walk(root) if isinstance(t, ast.Name)})
    visible = re.sub(r'//[^\n]*|/\*.*?\*/|"[^"]*"', " ", source, flags=re.S)
    require(
        0 < len(names) <= 10
        and driver not in names
        and set(names) <= set(re.findall(r"\b[A-Za-z_]\w*", visible)),
        "Unknown signal or feedback",
    )
    width = 1 << len(names)
    mask = (1 << width) - 1
    bits = {n: sum(1 << v for v in range(width) if v & (1 << pos)) for pos, n in enumerate(names)}

    def table(expr):
        if isinstance(expr, ast.Name):
            return bits[expr.id]
        if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Invert):
            return mask ^ table(expr.operand)
        if isinstance(expr, ast.BinOp) and isinstance(expr.op, (ast.BitAnd, ast.BitXor, ast.BitOr)):
            fn = {ast.BitAnd: int.__and__, ast.BitXor: int.__xor__, ast.BitOr: int.__or__}
            return fn[type(expr.op)](table(expr.left), table(expr.right))
        raise ValueError("Expected bitwise logic on existing signals")

    before, after = table(old), table(new)
    require(after not in (0, mask, before), "Constant or equivalent RHS")
    for i, name in enumerate(names):
        # Pair input combinations differing only in this operand.
        def depends(value):
            return (value ^ (value >> (1 << i))) & (mask ^ bits[name])

        require(not depends(before) or depends(after), "Dropped a functional dependency")


def registered_assignment(rows, choice):
    """One statement in an existing sequential guard, or one bitwise expression."""
    line = choice["line"] - 1
    require(0 <= line < len(rows), "Assignment outside the top RTL")
    if choice.get("operation") == "clear":
        guard = re.fullmatch(r"([ \t]*)if \(([a-zA-Z_]\w*)\) begin[ \t]*(\r?\n)", rows[line])
        driver = choice["driver"]
        require(
            guard
            and guard[2] == choice["condition"]
            and guard[2] not in ("reset", "clock")
            and re.fullmatch(r"[A-Za-z_]\w*", driver)
            and re.search(r"(?m)^\s*reg\s+" + re.escape(driver) + r"\s*;", "".join(rows))
            and any(re.match(r"\s*" + re.escape(driver) + r"\s*<=", v) for v in rows),
            "Expected an existing simple guard and an internal register",
        )
        blocks = list(re.finditer(r"(?m)^\s*always(?:_ff)?\s*@\s*\(([^)]+)\)", "".join(rows[:line])))
        require(blocks and "posedge" in blocks[-1][1], "Expected a clocked guard")
        return rows[line] + guard[1] + "  " + driver + " <= 1'h0;" + guard[3]
    assignment = re.compile(
        r"([ \t]*(?:(?:assign|wire)[ \t]+)?([a-zA-Z_]\w*)[ \t]*(?:<=|=)[ \t]*)([^;]+)(;[ \t]*\r?\n?)"
    )
    match = assignment.fullmatch(rows[line])
    if not match and line and re.fullmatch(r"[ \t]*(?:wire|assign)\s+[A-Za-z_]\w*\s*=\s*", rows[line - 1]):
        match = assignment.fullmatch(rows[line - 1].rstrip() + " " + rows[line].lstrip())
        require(match and choice["driver"] == match[2], "Different split declaration")
        prefix = rows[line][: len(rows[line]) - len(rows[line].lstrip())]
    else:
        require(match and choice["driver"] == match[2], "Registered driver mismatch")
        prefix = match[1]
    _check_expression(match[3], choice["condition"], match[2], "".join(rows))
    return prefix + choice["condition"] + match[4]


def patch(source, edited, choice, dut):
    before, after = inventory(source), inventory(edited)
    name = f"{dut}_RTL/{dut}.sv"
    require(
        before.keys() == after.keys() and [k for k in before if before[k] != after[k]] == [name],
        "Only the top RTL may change",
    )
    left, right = [(root / name).read_bytes().decode().splitlines(True) for root in (source, edited)]
    line = choice["line"] - 1
    change = registered_assignment(left, choice)
    require(
        right == left[:line] + change.splitlines(True) + left[line + 1 :],
        "Edited RHS differs from prediction",
    )
    return "".join(difflib.unified_diff(left, right, "a/" + name, "b/" + name))
