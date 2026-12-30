"""Extract individual DUT coverage points from URG modinfo text reports."""

from dataclasses import dataclass
from pathlib import Path
import re


_DUT_INSTANCE = "tb_top.dut"
_SCOPE = re.compile(r"^Module( Instance)? : (\S+)[ \t]*$", re.MULTILINE)
_METRIC = re.compile(r"^(\w+) Coverage for (?:Module|Instance) : .+$", re.MULTILINE)
_LINE = re.compile(r"^(\d+)\s+(\d+)/(\d+)\s+(.*)$")
_SOURCE_LINE = re.compile(r"^(\d+)\s+(.+)$")
_COND_LINE = re.compile(r"^LINE\s+(\d+)\b")
_EXPRESSION = re.compile(r"^(?:SUB-)?EXPRESSION\s+(.+)$")
_OUTCOME = re.compile(r"^(.+?)\s+(Not Covered|Covered)$")
_TOGGLE = re.compile(r"^(\S+)\s+(Yes|No)\s+(Yes|No)\s+(Yes|No)(?:\s+.*)?$")
_RANGE = re.compile(r"^(.*)\[(\d+):(\d+)\]$")
_FSM = re.compile(r"^State, Transition and Sequence Details for FSM :: (.+)$")
_STATE = re.compile(r"^(\S+)\s+(\d+)\s+(Not Covered|Covered)$")
_ASSERT = re.compile(r"^(\S+)\s+(\d+)\s+(\d+)\s+(\d+)(?:\s+(\d+))?$")


@dataclass(frozen=True)
class Point:
    key: str
    label: str
    covered: int
    total: int = 1
    line: int | None = None
    failures: int = 0


def _line_points(lines: list[str]):
    for line in lines:
        if match := _LINE.fullmatch(line):
            number, covered, total, statement = match.groups()
            yield Point(number, statement.removeprefix("==>").strip(), int(covered), int(total), int(number))


def _condition_points(lines: list[str]):
    number, expression = None, ""
    for line in lines:
        if match := _COND_LINE.match(line):
            number, expression = int(match[1]), ""
        elif match := _EXPRESSION.fullmatch(line):
            expression = " ".join(match[1].split())
        elif number is not None and expression and (match := _OUTCOME.fullmatch(line)):
            outcome = " ".join(match[1].split())
            label = f"{expression} => {outcome}"
            yield Point(f"{number}:{label}", label, int(match[2] == "Covered"), line=number)


def _branch_points(lines: list[str]):
    number, statement = None, ""
    in_table = entered_rows = False
    for line in lines:
        if in_table and (result := _OUTCOME.fullmatch(line)):
            entered_rows = True
            outcome = " ".join(result[1].split())
            if number is not None:
                yield Point(f"{number}:{outcome}", f"{statement} => {outcome}", int(result[2] == "Covered"),
                            line=number)
        elif in_table and entered_rows and not line:
            number, statement, in_table, entered_rows = None, "", False, False
        elif in_table:
            continue
        elif line == "Branches:":
            in_table = True
        elif number is None and (match := _SOURCE_LINE.fullmatch(line)):
            number, statement = int(match[1]), match[2]


def _toggle_points(lines: list[str]):
    for line in lines:
        if not (match := _TOGGLE.fullmatch(line)):
            continue
        signal, _, falling, rising = match.groups()
        if range_match := _RANGE.fullmatch(signal):
            name, first, last = range_match.groups()
            low, high = sorted((int(first), int(last)))
            signals = (f"{name}[{bit}]" for bit in range(low, high + 1))
        else:
            signals = (signal,)
        for bit_signal in signals:
            for value, direction in ((falling, "1->0"), (rising, "0->1")):
                yield Point(f"{bit_signal}:{direction}", f"{bit_signal} {direction}", int(value == "Yes"))


def _fsm_points(lines: list[str]):
    machine, kind = "", ""
    for line in lines:
        if match := _FSM.fullmatch(line):
            machine, kind = match[1], ""
        elif line.split(" ", 1)[0] in {"states", "transitions", "sequences"}:
            kind = line.split()[0]
        elif machine and kind and (match := _STATE.fullmatch(line)):
            name, number, status = match.groups()
            yield Point(f"{machine}:{kind}:{name}", f"{machine} {name}", int(status == "Covered"), line=int(number))


def _assert_points(lines: list[str]):
    kind = None
    for line in lines:
        if line == "Assertion Details":
            kind = "assert"
        elif line.startswith("Cover Directives for"):
            kind = "sequence" if "Sequence" in line else "property"
        elif kind and (match := _ASSERT.fullmatch(line)):
            name, _, successes, fourth, fifth = match.groups()
            if kind == "assert" and fifth is None:
                continue
            if kind != "assert" and fifth is not None:
                continue
            failures = int(fourth) if kind == "assert" else 0
            yield Point(f"{kind}:{name}", name, int(int(successes) > 0), failures=failures)


_PARSERS = {
    "Line": ("line", _line_points),
    "Cond": ("cond", _condition_points),
    "Branch": ("branch", _branch_points),
    "Toggle": ("tgl", _toggle_points),
    "FSM": ("fsm", _fsm_points),
    "Assert": ("assert", _assert_points),
}


def _module_files(body: str) -> list[str]:
    source_section = body.partition("Source File(s) :")[2].partition("Module self-instances :")[0]
    return [str(Path(line.strip()).resolve()) for line in source_section.splitlines()
            if line.strip().startswith("/")]


def _module_instances(body: str) -> list[str]:
    table = body.partition("Module self-instances :")[2].partition("\n\n\n")[0]
    return re.findall(r"(?m)^[ \t]*(?:--|[0-9.]+)[ \t]+.*?[ \t]+(\S+)[ \t]*$", table)


def _instance_module(body: str) -> str | None:
    header = re.search(r"^Module :[ \t]*$", body, re.MULTILINE)
    summary = body[header.end():].partition("\nParent :")[0] if header else ""
    for line in summary.splitlines():
        tokens = line.split()
        if tokens and re.fullmatch(r"--|[0-9.]+", tokens[0]):
            return tokens[-1]
    return None


def _coverage_points(instance: str, body: str, files: list[str]):
    sections = _METRIC.split(body)
    for i in range(1, len(sections), 2):
        if sections[i] not in _PARSERS:
            continue
        metric, parse = _PARSERS[sections[i]]
        for point in parse([line.strip() for line in sections[i + 1].splitlines()]):
            file = files[0] if len(files) == 1 else None
            if point.total < 1 or point.line is not None and file is None:
                continue
            locator = f"{Path(file).name}:" if file and point.line is not None else ""
            if point.failures:
                status = "failed"
            elif point.covered == point.total:
                status = "hit"
            elif point.covered:
                status = "partial"
            else:
                status = "unhit"
            yield {
                "id": f"{metric}:{instance}:{locator}{point.key}",
                "metric": metric,
                "instance": instance,
                "file": file,
                "line": point.line,
                "detail": point.label,
                "covered": point.covered,
                "total": point.total,
                "status": status,
            }


def urg_dut_points(source: Path) -> list[dict]:
    """Use individual instance details, or module details for a sole instance."""
    text = source.read_text(encoding="utf-8", errors="replace")
    modules, instances = {}, {}
    matches = list(_SCOPE.finditer(text))
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[match.end():end]
        if match[1]:
            instance = match[2]
            if instance == _DUT_INSTANCE or instance.startswith(_DUT_INSTANCE + "."):
                instances[instance] = body
        else:
            modules[match[2]] = body

    rows = {}
    ambiguous = set()
    for instance, body in instances.items():
        module = _instance_module(body)
        meta = modules.get(module, "")
        if not _METRIC.search(body) and _module_instances(meta) == [instance]:
            body = meta
        for row in _coverage_points(instance, body, _module_files(meta)):
            identifier = row["id"]
            previous = rows.get(identifier)
            if previous and previous != row:
                ambiguous.add(identifier)
            rows[identifier] = row
    return [row for identifier, row in rows.items() if identifier not in ambiguous]
