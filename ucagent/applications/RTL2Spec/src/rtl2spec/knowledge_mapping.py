"""Bind curated document candidates to one operation in verified RTL evidence."""

import re
from collections import defaultdict
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .evidence import XIANGSHAN_SCHEMA_VERSION, local_path, validate_evidence
from .generic_evidence import validate_generic_evidence
from ._standard import load_catalog
from .review import review_sources
from .sv_frontend import assignment_facts, expression_tokens, port_shape


def simple_operand(tokens):
    return len(tokens) == 1 or (
        len(tokens) == 3
        and tokens[0].isdecimal()
        and tokens[1].lower() in {"'b", "'d", "'h", "'o"}
    )


def update_patterns(subject, rows, shapes):
    """Find structural clues only; even a constant-clear branch need not be reset."""
    update = rows[-1]
    guards = update["guards"]
    data = update["rhs"]
    width = shapes[subject][2:]
    if len(rows) == 1 and update['process'] == 'continuous' and width.isdecimal() and '?' in data:
        tokens = expression_tokens(data)
        if len(tokens) != 5 or tokens[1::2] != ('?', ':'):
            return []
        operands = tokens[::2]
        if (len(set(operands)) != 3 or subject in operands
                or not all(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*', name) for name in operands)
                or shapes.get(operands[0], 'I/1') != 'I/1'
                or any(shapes.get(name, f'I/{width}') != f'I/{width}' for name in operands[1:])):
            return []
        return [{'subject': subject, 'pair': 'mux_select.boundary', 'line': update['start_line'],
                 'input': data, 'clock': None, 'guards': [], 'select': operands[0],
                 'branches': list(operands[1:]), 'signals': [name for name in operands if name in shapes]}]
    if (
        not width.isdecimal()
        or len(rows) > 2
        or any(
            row["operator"] != "<=" or row["process"] not in {"always", "always_ff"}
            for row in rows
        )
    ):
        return []
    event = expression_tokens(update["event"], event=True)
    if len(event) != 5 or event[:3] != ("@", "(", "posedge") or event[-1] != ")":
        return []
    clock = event[3]
    if shapes.get(clock) != "I/1":
        return []
    controls = [clock]
    if len(rows) == 2:
        if not guards or guards[0]["branch"] != "else":
            return []
        first = guards[0]["condition"]
        if (
            rows[0]["guards"] != [{"condition": first, "branch": "then"}]
            or rows[0]["event"] != update["event"]
            or shapes.get(first) != "I/1"
            or first == clock
        ):
            return []
        controls.append(first)
        guards = guards[1:]
    if len(guards) > 1 or (guards and guards[0]["branch"] != "then"):
        return []
    gate = expression_tokens(guards[0]["condition"]) if guards else ()
    rhs = expression_tokens(data)
    patterns = []
    if (
        len(rhs) >= 3
        and rhs[0] == subject
        and rhs[1] in {"+", "-"}
        and simple_operand(rhs[2:])
        and rhs[-1].replace("_", "").lstrip("0") == "1"
    ):
        patterns.append("counter_step.boundary")
    elif (
        gate[:2] == (subject, "==") and simple_operand(gate[2:]) and simple_operand(rhs)
    ):
        patterns.append("state_next.state_edge")
    elif shapes.get(data) == f"I/{width}" and data not in controls:
        if (
            len(gate) == 1
            and shapes.get(gate[0]) == "I/1"
            and gate[0] not in controls + [data]
        ):
            patterns.extend(
                ["register_load.back_to_back", "register_hold.unselected_change"]
            )
            if len(rows) == 2:
                if rows[0]["rhs"] in {"0", "'0", "1'b0"}:
                    patterns.extend(
                        ["reset_value.simultaneous", "register_load.after_reset"]
                    )
                else:
                    patterns.append("update_priority.simultaneous")
        elif (
            len(gate) == 3
            and gate[1] == "&&"
            and {shapes.get(gate[0]), shapes.get(gate[2])} == {"I/1", "O/1"}
            and not {gate[0], gate[2]}.intersection([*controls, data, subject])
        ):
            patterns.extend(["sink_transfer.back_to_back", "sink_transfer.wait_resume"])
    signals = list(
        dict.fromkeys(
            token
            for token in (*controls[1:], *gate, *rhs)
            if token in shapes and token != clock
        )
    )
    return [
        {
            "subject": subject,
            "pair": pair,
            "line": (rows[0] if pair == "reset_value.simultaneous" else update)[
                "start_line"
            ],
            "input": data,
            "clock": clock,
            "guards": update["guards"],
            "signals": signals,
        }
        for pair in patterns
    ]


def inspect_candidates(text: str, module: str, ports: list[dict]) -> tuple[list[dict], dict]:
    """Report extraction limits separately from successful scans without known patterns."""
    shapes = {port["name"]: port_shape(port) for port in ports}
    try:
        facts = assignment_facts(text, module)
    except ValueError as exc:
        return [], {"status": "failed", "assignment_count": None, "candidate_count": None,
                    "reason": str(exc)[:240]}
    drivers = defaultdict(list)
    for fact in facts:
        if shapes.get(fact["lhs"], "").startswith("O/"):
            drivers[fact["lhs"]].append(fact)
    candidates = []
    skipped = []
    for subject, rows in drivers.items():
        try:
            candidates.extend(update_patterns(subject, rows, shapes))
        except ValueError:
            skipped.append(subject)
    status = "partial" if skipped else "matched" if candidates else "no_match"
    return candidates, {"status": status, "assignment_count": len(facts), "candidate_count": len(candidates),
                        "skipped_count": len(skipped), "first_skipped": skipped[:5]}


class Operation(BaseModel):
    """Describe one interface, its proposed meaning and individual scenario permissions."""

    model_config = ConfigDict(
        strict=True,
        extra="forbid",
        str_strip_whitespace=True,
        str_min_length=1,
        hide_input_in_errors=True,
    )
    kind: Literal["enabled_register", "ready_valid_sink"]
    ports: dict[str, str]
    source: Literal["rtl", "spec", "conflict", "unknown"]
    basis: str = Field(max_length=500)
    scenarios: dict[str, Literal["allowed", "forbidden", "unknown"]] = Field(
        default_factory=dict
    )


def check_ports(operation: Operation, ports: list[dict]) -> int:
    """Require independent scalar controls and same-width, packed payloads."""
    roles = {"clock", "reset", "data", "result"}
    if operation.kind == "enabled_register":
        roles.add("enable")
    else:
        roles.update({"valid", "ready", "commit"})
    names = operation.ports
    if names.keys() != roles or len(set(names.values())) != len(roles):
        raise ValueError(
            f"{operation.kind} 需要互不重复的端口：{', '.join(sorted(roles))}"
        )
    by_name = {port["name"]: port for port in ports}
    missing = set(names.values()) - by_name.keys()
    if missing:
        raise ValueError(f"本配置没有顶层端口：{', '.join(sorted(missing))}")
    width = by_name[names["data"]]["width"]
    for role, name in names.items():
        direction = "O" if role in {"result", "commit", "ready"} else "I"
        expected = f"{direction}/{width if role in {'data', 'result'} else 1}"
        actual = port_shape(by_name[name])
        if expected != actual:
            raise ValueError(f"{role}={name} 需要 {expected}，实际为 {actual}")
    return width


def match_drivers(operation: Operation, facts: list[dict]) -> list[int]:
    """Match only direct reset and update branches, not arbitrary logical equivalents."""
    names = operation.ports
    targets = {names["result"]}
    if operation.kind == "ready_valid_sink":
        targets.add(names["commit"])
        accepts = [
            (names["valid"], "&&", names["ready"]),
            (names["ready"], "&&", names["valid"]),
        ]
    else:
        accepts = [(names["enable"],)]
    lines = []
    for target in sorted(targets):
        drivers = [fact for fact in facts if fact["lhs"] == target]
        if len(drivers) != 2:
            return []
        reset, update = drivers
        for fact in drivers:
            if (
                fact["process"] not in {"always_ff", "always"}
                or fact["operator"] != "<="
                or not fact["guards"]
                or fact["event_guard_depth"] != 0
                or expression_tokens(fact["event"], event=True)
                != ("@", "(", "posedge", names["clock"], ")")
            ):
                return []
            lines.extend([fact["event_line"], fact["start_line"], fact["end_line"]])
        if (
            reset["event_line"] != update["event_line"]
            or reset["rhs"] not in {"'0", "0", "1'b0"}
            or reset["guards"] != [{"condition": names["reset"], "branch": "then"}]
            or update["guards"][0] != {"condition": names["reset"], "branch": "else"}
        ):
            return []
        guards = update["guards"][1:]
        if target == names["result"]:
            if (
                len(guards) != 1
                or guards[0]["branch"] != "then"
                or update["rhs"] != names["data"]
                or expression_tokens(guards[0]["condition"]) not in accepts
            ):
                return []
        elif guards or expression_tokens(update["rhs"]) not in accepts:
            return []
    return sorted(set(lines))


def instantiate(
    root: Path,
    module: str,
    config: str,
    output_dir: str,
    *,
    generic: bool,
    analysis: bool,
    operation: dict,
) -> dict:
    """Suggest prose and checks without writing artifacts or attesting to a specification."""
    request = Operation.model_validate(operation)
    catalog = load_catalog()
    rules = {
        key: rule
        for key, rule in catalog["behaviors"].items()
        if rule.get("mapping", {}).get("kind") == request.kind
    }
    pairs = [pair for pair in catalog["bindings"] if pair["behavior"] in rules]
    unknown = request.scenarios.keys() - {pair["scenario"] for pair in pairs}
    if unknown:
        raise ValueError(
            f"{request.kind} 没有以下场景配对：{', '.join(sorted(unknown))}，请单独分析。"
        )
    if generic:
        manifest, ports = validate_generic_evidence(root, module, config, output_dir)
    else:
        manifest, ports = validate_evidence(
            root,
            module,
            config,
            output_dir,
            expected_schema=XIANGSHAN_SCHEMA_VERSION if analysis else 2,
        )
    width = check_ports(request, ports)
    view = f"{output_dir}/evidence/{module}.preprocessed.sv"
    path = local_path(root, view)
    sources = review_sources(root, manifest, output_dir)
    result = {
        "notice": catalog["notice"],
        "config": config,
        "source": request.source,
        "basis": request.basis,
        "evidence": {"path": view, "lines": [], "sha256": sources[view]},
        "design": {},
        "verification": [],
        "open": [],
        "excluded": [],
        "manual": [],
    }
    if request.source in {"conflict", "unknown"}:
        result["open"].append(
            "依据冲突或缺失：核实协议角色、时序和结果判据后再生成候选。"
        )
        return result
    try:
        facts = assignment_facts(
            path.read_text(encoding="utf-8"), module, reset_port=request.ports["reset"]
        )
        lines = match_drivers(request, facts)
    except ValueError as exc:
        result["open"].append(f"无法分析 {view}：{str(exc)[:240]}。核对预处理视图，逐项人工复核。")
        return result
    if not lines:
        result["open"].append(
            "未匹配上升沿、同步高有效清零及直接更新分支。复查端口、控制条件与赋值，按实际逻辑单独描述。"
        )
        return result
    result["evidence"]["lines"] = lines
    if request.source == "rtl":
        result["open"].append("仅由 RTL 推导，需用独立规格确认行为和场景合法性。")
    mask = (1 << min(width, 32)) - 1
    values = dict(
        request.ports,
        width=width,
        first=f"0x{0x55555555 & mask:X}",
        second=f"0x{0xAAAAAAAA & mask:X}",
    )
    result["design"] = {
        key: rule["mapping"]["design"].format_map(values) for key, rule in rules.items()
    }
    for pair in pairs:
        behavior, scenario = pair["behavior"], pair["scenario"]
        key = f"{behavior}.{scenario}"
        decision = request.scenarios.get(scenario, "unknown")
        if decision == "forbidden":
            result["excluded"].append(key)
        elif decision == "unknown":
            result["open"].append(f"{key}：请确认是否允许{pair['name']}。")
        elif "template" not in pair:
            result["manual"].append(f"{key}：{pair['name']}，按本模块实际时序另写。")
        else:
            draft = {
                field: text.format_map(values)
                for field, text in pair["template"].items()
            }
            result["verification"].append(
                {
                    "behavior": behavior,
                    "scenario": scenario,
                    "fault": pair["fault"],
                    "coverage": pair["coverage"],
                    **draft,
                }
            )
    return result
