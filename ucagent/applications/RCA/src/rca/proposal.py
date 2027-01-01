"""Pre-register competing interventions before two isolated editors see the frozen plan."""

import ast
import difflib
import json
import re
from typing import Literal

from pydantic import Field, model_validator

from .review import _unique, Record, file, publish, read
from .tasks import ArtifactChecker, Task, install, require_multi
from .trial import digest


class Candidate(Record):
    id: Literal["A", "B"]
    hypothesis: str
    falsifier: str
    line: int = Field(ge=1)
    driver: str
    operation: Literal["replace", "clear"] = "replace"
    rhs: str | None = Field(default=None, max_length=240, pattern=r"^[A-Za-z_0-9~!&|^() \t]+$")
    guard: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z_0-9]*$")
    output: int = Field(ge=0, le=1)
    internal: int = Field(ge=0, le=1)
    recover: list[str]

    @model_validator(mode="after")
    def one_operation(self):
        if (self.rhs is not None) != (self.operation == "replace") or (self.guard is not None) != (
            self.operation == "clear"
        ):
            raise ValueError("Replace only an RHS or insert only an authorized guarded clear")
        return self


class Plan(Record):
    role: Literal["plan"]
    packet: str
    candidates: list[Candidate] = Field(min_length=2, max_length=2)


def code_only(text):
    """Blank comments and strings without changing line or character coordinates."""
    return re.sub(
        r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', lambda m: re.sub(r"[^\r\n]", " ", m[0]), text, flags=re.S
    )


def check_logic(old, new, driver, text):
    """Check dependency preservation exhaustively for small bitwise Boolean expressions."""
    try:
        exprs = [ast.parse(s.strip().replace("!", "~"), mode="eval").body for s in (old, new)]
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("Select simple bitwise expressions") from exc
    names = sorted({t.id for expr in exprs for t in ast.walk(expr) if isinstance(t, ast.Name)})
    visible = code_only(text)
    if (
        not 1 <= len(names) <= 10
        or driver in names
        or not set(names) <= set(re.findall(r"\b[A-Za-z_]\w*", visible))
    ):
        raise ValueError("Use only known signals without feedback")
    width = 1 << len(names)
    mask = (1 << width) - 1
    bits = {name: sum(1 << v for v in range(width) if v & (1 << i)) for i, name in enumerate(names)}

    def table(node):
        if isinstance(node, ast.Name):
            return bits[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Invert):
            return mask ^ table(node.operand)
        ops = {ast.BitAnd: int.__and__, ast.BitOr: int.__or__, ast.BitXor: int.__xor__}
        if isinstance(node, ast.BinOp) and type(node.op) in ops:
            return ops[type(node.op)](table(node.left), table(node.right))
        raise ValueError("Use only bitwise operators on signal names")

    before, after = map(table, exprs)
    if after in (0, mask, before):
        raise ValueError("Constant or equivalent intervention")
    for pos, name in enumerate(names):

        def depends(value):
            return (value ^ (value >> (1 << pos))) & (mask ^ bits[name])

        if depends(before) and not depends(after):
            raise ValueError("Dropped a functional dependency")


def clear_statement(lines, choice, brief):
    """Permit a single clearing assignment inside an existing, non-reset clocked guard."""
    if (
        not brief
        or not brief.get("protocol", {}).get("clear_guard")
        or choice.driver != brief["witness"]
        or choice.guard == choice.driver
        or re.search(r"reset|(?:^|_)rst(?:_|$)", choice.guard, re.I)
        or choice.guard == brief["clock"]
    ):
        raise ValueError("A guarded clear requires prior authorization and the registered witness")
    guard = re.fullmatch(
        r"([ \t]*)if\s*\(\s*([a-zA-Z_]\w*)\s*\)\s*begin[ \t]*(\r?\n)", lines[choice.line - 1]
    )
    if not guard or guard[2] != choice.guard:
        raise ValueError("Select the exact line of an existing if (signal) begin")
    # Work on tokens outside comments and strings. An earlier always block cannot license a later edit.
    source = "".join(lines)
    visible = code_only(source)
    offset = sum(map(len, lines[: choice.line - 1]))
    if visible[offset : offset + len(guard[0])] != guard[0]:
        raise ValueError("An inactive source line cannot authorize a clear")
    drivers = re.findall(r"(?m)^\s*(?:reg|logic)\s+" + re.escape(choice.driver) + r"\s*;", visible)
    blocks = list(re.finditer(r"\balways(?:_ff)?\s*@\s*\(([^)]+)\)\s*begin\b", visible[:offset]))
    if (
        len(drivers) != 1
        or not blocks
        or not re.match(r"\s*posedge\s+" + re.escape(brief["clock"]) + r"\b", blocks[-1][1])
    ):
        raise ValueError("The witness must be a scalar register in the selected clock domain")
    start = blocks[-1].start()
    depth = 0
    stack = []
    for token in re.finditer(r"\b(?:begin|end)\b", visible[start:]):
        if token[0] == "begin":
            opening = start + token.start()
            parent = re.split(r";|\b(?:begin|end)\b", visible[start:opening])[-1]
            stack.append(bool(re.search(r"\bif\s*\(.*(?:reset|\brst|_rst)", parent, re.I | re.S)))
        elif stack:
            stack.pop()
        if start + token.start() >= offset and start + token.start() < offset + len(guard[0]) and any(stack):
            raise ValueError("A clear must not be nested under a reset guard")
        depth += 1 if token[0] == "begin" else -1
        if not depth:
            end = start + token.end()
            if end > offset and re.search(r"\b" + re.escape(choice.driver) + r"\s*<=", visible[start:end]):
                return guard[1] + "  " + choice.driver + " <= 1'b0;" + guard[3]
            break
    raise ValueError("The guard must occur inside the clocked block that drives the witness")


def statement(text, choice, brief=None):
    lines = text.splitlines(keepends=True)
    if choice.line > len(lines):
        raise ValueError("Assignment outside the top module")
    if choice.operation == "clear":
        return clear_statement(lines, choice, brief)
    lhs = r"([ \t]*(?:(?:assign|wire|logic)[ \t]+)?([A-Za-z_]\w*)[ \t]*(?:<=|=)[ \t]*)"
    tail = r"([^;]+)(;[ \t]*\r?\n?)"
    row = lines[choice.line - 1]
    context = code_only(text).splitlines(keepends=True)
    if context[choice.line - 1] != row:
        raise ValueError("A commented assignment cannot authorize an intervention")
    match = re.fullmatch(lhs + tail, row)
    if match and match[2] == choice.driver:
        prefix, old, suffix = match[1], match[3], match[4]
    else:
        prev = re.fullmatch(lhs + r"\r?\n", lines[choice.line - 2]) if choice.line > 1 else None
        body = re.fullmatch(r"([ \t]*)" + tail, row)
        if (
            not prev
            or not body
            or prev[2] != choice.driver
            or context[choice.line - 2] != lines[choice.line - 2]
        ):
            raise ValueError(f"Select a single RHS for the registered driver at line {choice.line}")
        prefix, old, suffix = body.groups()
    if len(old) > 240:
        raise ValueError("RHS exceeds the supported bitwise subset")
    check_logic(old, choice.rhs, choice.driver, text)
    return prefix + choice.rhs + suffix


def read_json(root, name):
    return json.loads(file(root, name).read_bytes(), object_pairs_hook=_unique)


def copy_inputs(ctx, names):
    for name in [*names, "packet.json", "rca_output"]:
        path = ctx.workspace / name
        if path.is_symlink() or path.exists() and (not path.is_dir() or any(path.iterdir())):
            raise ValueError("Use a fresh workspace with no prior artifacts")
    hashes = {}
    for name in names:
        source = file(ctx.source, name)
        if not ctx.includes(source):
            raise ValueError(f"Select the complete evidence packet including {name}")
        hashes[name] = digest(source)
        ctx.copy(source, ctx.workspace / name)
        if digest(file(ctx.workspace, name)) != hashes[name]:
            raise ValueError("Input changed while staging")
    publish(ctx.workspace / "packet.json", dict(packet=hashes[names[0]], sha256=hashes))


def check_packet(root, names, dut):
    hashes = {name: digest(file(root, name)) for name in names}
    content = read_json(root, names[0])
    if content["dut"] != dut or read_json(root, "packet.json") != dict(
        packet=hashes[names[0]], sha256=hashes
    ):
        raise ValueError("Selected intervention evidence changed")
    if names == PROPOSAL and content.get("sha256") != {k: hashes[k] for k in names[1:]}:
        raise ValueError("Forecast inputs differ from the measured baseline")
    return content, hashes[names[0]]


PROPOSAL = ["brief.json", "design.sv", "specification.md", "target.py"]


def prepare_proposal(ctx):
    copy_inputs(ctx, PROPOSAL)


def configure_proposal(cfg, context):
    require_multi(cfg, context)
    return install(cfg, proposal_tasks())


def proposal_tasks():
    planning = Task(
        "Pre-register two distinguishable one-line RTL probes.",
        "Read brief.json and packet.json first. Find the assignments to signal and witness with SearchText in design.sv. "
        "Check the relevant specification and assertion in target.py. Do not expand the whole design. "
        "Use only role, packet (digest from packet.json), candidates (array ordered A then B). "
        "Each needs id, hypothesis, falsifier, driver (exact signal or witness name, one each), line (one-based integer), "
        "rhs (new right-hand expression only, without semicolon), output and internal (predicted settled signal "
        "and witness at the registered cycle as integer bits) and recover (array of OTHER failing node IDs predicted "
        "to recover, [] for unchanged). Each must predict correction of the output. Make opposite internal predictions. "
        "Keep all original dependencies, use only existing names and bitwise &, |, ^, ~. "
        "No changes to tests. Only when brief.protocol.clear_guard is true, one candidate may use operation=clear "
        "instead of replace: driver must be the witness, line the existing if (signal) begin inside its "
        "clocked block, guard the exact condition signal, omit rhs. This inserts only a nonblocking clear. "
        "Check registered protected cycles and witness_policy. Treat excluded unrelated diagnostics as unchanged. "
        "For a two-line assignment give the RHS line number. Give specific falsifiers. Submit as soon as you have checked both sites.",
        ("role", "packet", "candidates"),
    )
    edits = {
        f"edit_{key.lower()}": Task(
            f"Implement candidate {key} only.",
            f"Read rca_output/plan.json and verify the original assignment in design.sv for {key}. "
            "For operation=clear write only the registered witness name followed by the exact text <= 1'b0; "
            "with one space before and after <=. For replace copy only the RHS line with the exact new rhs. "
            "Keep the original assignment operator if it is on this line, "
            "assign keyword if present, and final semicolon. Do not copy the rest of the design.",
            None,
        )
        for key in ("A", "B")
    }
    return {
        "predict": (["packet.json", *PROPOSAL], {"plan": planning}),
        "edit": (["design.sv", "rca_output/plan.json", "frozen.json"], edits),
    }


def forecast(root, dut):
    brief, packet = check_packet(root, PROPOSAL, dut)
    plan, version = read(root, "rca_output/plan.json", Plan)
    a, b = plan.candidates
    if (
        plan.packet != packet
        or [a.id, b.id] != ["A", "B"]
        or a.line == b.line
        or a.hypothesis == b.hypothesis
        or {a.driver, b.driver} != {brief["signal"], brief["witness"]}
        or a.internal == b.internal
    ):
        raise ValueError(
            "Require A and B at distinct registered assignments with opposing witness predictions"
        )
    source = file(root, "design.sv").read_bytes().decode()
    for choice in plan.candidates:
        if (
            choice.output != 1 - int(brief["before"][brief["signal"]])
            or len(choice.recover) != len(set(choice.recover))
            or not set(choice.recover)
            <= (set(brief["other_failures"]) - set(brief.get("diagnostic_only", {})))
        ):
            raise ValueError("Predict target recovery and list only distinct other failures")
        statement(source, choice, brief)
    return dict(dut=dut, packet=packet, plan=version, baseline=brief["baseline"])


def materialize(root, choice, source_path):
    """Apply only the independently submitted line. Derive a conventional patch with context."""
    text = file(root, "design.sv").read_bytes().decode()
    lines = text.splitlines(keepends=True)
    required = statement(text, choice, read_json(root, "brief.json"))
    submitted = file(root, f"rca_output/edit_{choice.id.lower()}.sv").read_bytes().decode().strip()
    if submitted != required.strip():
        raise ValueError(f"Candidate {choice.id} must exactly implement the frozen assignment")
    updated = lines.copy()
    if choice.operation == "clear":
        updated.insert(choice.line, required)
    else:
        updated[choice.line - 1] = required
    patch = "".join(difflib.unified_diff(lines, updated, "a/" + source_path, "b/" + source_path))
    return "".join(updated).encode(), patch.encode()


def assess_proposal(root, dut):
    frozen = forecast(root, dut)
    if read_json(root, "frozen.json") != frozen:
        raise ValueError("Original forecast changed after the prediction gate")
    plan, _ = read(root, "rca_output/plan.json", Plan)
    edits = {}
    for choice in plan.candidates:
        materialize(root, choice, read_json(root, "brief.json")["source"])
        edits[choice.id] = digest(file(root, f"rca_output/edit_{choice.id.lower()}.sv"))
    return dict(**frozen, edits=edits, scope="proposals_only")


class ForecastChecker(ArtifactChecker):
    """Commit the forecast before enabling the isolated editors."""

    destination = "frozen.json"
    assess = staticmethod(forecast)


class ProposalChecker(ArtifactChecker):
    """Confirm both independent one-statement edits reproduce their registered predictions."""

    assess = staticmethod(assess_proposal)
