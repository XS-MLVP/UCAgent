"""Pre-register competing interventions before two isolated editors see the frozen plan."""

import ast
import difflib
import json
import re
from typing import Literal

from pydantic import Field

from .review import _unique, Record, file, publish, read
from .tasks import ArtifactChecker, Task, install, require_multi
from .trial import digest


class Candidate(Record):
    id: Literal["A", "B"]
    hypothesis: str
    falsifier: str
    line: int = Field(ge=1)
    driver: str
    rhs: str = Field(max_length=240, pattern=r"^[A-Za-z_0-9~!&|^() \t]+$")
    output: int = Field(ge=0, le=1)
    internal: int = Field(ge=0, le=1)
    recover: list[str]


class Plan(Record):
    role: Literal["plan"]
    packet: str
    candidates: list[Candidate] = Field(min_length=2, max_length=2)


def check_logic(old, new, driver, text):
    """Check dependency preservation exhaustively for small bitwise Boolean expressions."""
    try:
        exprs = [ast.parse(s.strip().replace("!", "~"), mode="eval").body for s in (old, new)]
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("Select simple bitwise expressions") from exc
    names = sorted({t.id for expr in exprs for t in ast.walk(expr) if isinstance(t, ast.Name)})
    visible = re.sub(r'//[^\n]*|/\*.*?\*/|"[^"]*"', " ", text, flags=re.S)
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


def statement(text, choice):
    lines = text.splitlines(keepends=True)
    if choice.line > len(lines):
        raise ValueError("Assignment outside the top module")
    match = re.fullmatch(
        r"([ \t]*(?:assign[ \t]+)?([A-Za-z_]\w*)[ \t]*(?:<=|=)[ \t]*)([^;]+)(;[ \t]*\r?\n?)",
        lines[choice.line - 1],
    )
    if not match or match[2] != choice.driver or len(match[3]) > 240:
        raise ValueError(f"Select one whole assignment to the registered driver at line {choice.line}")
    check_logic(match[3], choice.rhs, choice.driver, text)
    return match[1] + choice.rhs + match[4]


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
        "No constants or changes to tests. Give specific falsifiers. Submit as soon as you have checked both sites.",
        ("role", "packet", "candidates"),
    )
    edits = {
        f"edit_{key.lower()}": Task(
            f"Implement candidate {key} only.",
            f"Read rca_output/plan.json and verify the original assignment in design.sv for {key}. "
            "Copy only that line, replacing its RHS with the exact registered rhs. Keep the assignment operator, "
            "assign keyword if present, and final semicolon. Do not copy the rest of the design.",
            None,
        )
        for key in ("A", "B")
    }
    return install(
        cfg,
        {
            "predict": (["packet.json", *PROPOSAL], {"plan": planning}),
            "edit": (["design.sv", "rca_output/plan.json", "frozen.json"], edits),
        },
    )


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
            or not set(choice.recover) <= set(brief["other_failures"])
        ):
            raise ValueError("Predict target recovery and list only distinct other failures")
        statement(source, choice)
    return dict(dut=dut, packet=packet, plan=version, baseline=brief["baseline"])


def materialize(root, choice, source_path):
    """Apply only the independently submitted line. Derive a conventional patch with context."""
    text = file(root, "design.sv").read_bytes().decode()
    lines = text.splitlines(keepends=True)
    required = statement(text, choice)
    submitted = file(root, f"rca_output/edit_{choice.id.lower()}.sv").read_bytes().decode().strip()
    if submitted != required.strip():
        raise ValueError(f"Candidate {choice.id} must exactly implement the frozen assignment")
    updated = lines.copy()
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
