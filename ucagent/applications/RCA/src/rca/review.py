"""Read only a declared text packet. Assess citations, never infer execution from text."""

from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ucagent import Checker


ROLES = {
    "design": "Check the implementation path and look for a requirement that rules out the allegation.",
    "test": "Check stimulus legality, timing and whether the observation supports the stated trigger.",
    "counter": "Actively find a counterexample, a different mechanism or an unreachable consumer.",
}
# Source kind, evidence for the allegation, evidence against the allegation.
AXES = {
    "driver": ("rtl", "explains", "rules_out"),
    "obligation": ("requirement", "forbids", "permits"),
    "trigger": ("observation", "shown", "excluded"),
    "consumer": ("consumer", "reachable", "blocked"),
}


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True, str_min_length=1)


SourceKind = Literal["rtl", "requirement", "observation", "consumer", "context", "dependency"]


class Case(Record):
    dut: str
    claim: str
    sources: dict[str, SourceKind]


class Citation(Record):
    path: str
    line: int = Field(ge=1)
    quote: str


class Finding(Record):
    state: str
    basis: str
    refs: list[Citation]


class Opinion(Record):
    packet: str
    role: str = Field(pattern=r"^(?:r[123]_)?(?:design|test|counter)$")
    findings: dict[str, Finding]
    counterexample: str


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs) or any(key.strip() != key for key in data):
        raise ValueError("Duplicate or untrimmed JSON key")
    return data


def file(root, name):
    """Only regular, unaliased files under the supplied input or output view."""
    path = root / name
    if not path.is_relative_to(root) or path.resolve(strict=True) != path or not path.is_file():
        raise ValueError(f"Expected a regular local file at {name}")
    return path


def read(root, name, schema):
    try:
        raw = file(root, name).read_bytes()
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        return schema.model_validate(doc), sha256(raw).hexdigest()
    except ValidationError as exc:
        # Retry feedback can reach other roles. Do not include submitted text.
        code = exc.errors(include_input=False)[0]["type"]
        raise ValueError(f"{name}: invalid {schema.__name__} fields ({code})") from exc
    except (ValueError, OSError) as exc:
        raise ValueError(f"Check {name} for a missing file or invalid JSON") from exc


def load_case(root, dut, *, evidence_root=None):
    case, version = read(root, "case.json", Case)
    if case.dut != dut or "rtl" not in case.sources.values():
        raise ValueError("case.json must identify the selected DUT and at least one RTL file")
    for name in case.sources:
        selected_file(evidence_root or root, name, "evidence")
    return case, version


def selected_file(root, name, folder):
    path = Path(name)
    if (
        path.as_posix() != name
        or path.parts[:1] != (folder,)
        or any(p.startswith(".") for p in path.parts)
        or any(c in name for c in "*?[]\\\x00\n\r")
    ):
        raise ValueError(f"List exact regular files below {folder}/")
    return file(root, name)


def snapshot(root, case, version):
    """Keep long texts out of planning prompts and bind every review to the copied bytes."""
    contents = {}
    hashes = {"case.json": version}
    for name in sorted(case.sources):
        raw = file(root, name).read_bytes()
        if not raw.strip() or b"\0" in raw:
            raise ValueError(f"{name} must contain nonempty UTF-8 text")
        hashes[name] = sha256(raw).hexdigest()
        contents[name] = raw.decode("utf-8").splitlines()
    if len(set(hashes.values())) != len(hashes):
        raise ValueError("List each distinct source once. Do not reuse RTL as a requirement.")
    packet = sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    return {"packet": packet, "sha256": hashes}, contents


def publish(path, data):
    """Accept an identical completion replay. Never replace a different result."""
    write_once(path, (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode())


def write_once(path, raw):
    """Publish immutable input or output bytes. Identical retries are idempotent."""
    if path.resolve() != path:
        raise ValueError("Unexpected link in the review destination")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Link a complete file without replacing a concurrent publication.
    with NamedTemporaryFile(dir=path.parent) as staged:
        staged.write(raw)
        staged.flush()
        try:
            os.link(staged.name, path)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != raw:
                raise ValueError(f"Preserve {path.name} and start a new task for revised evidence")


def check_refs(refs, lines, sources, axis, name, decisive):
    kind = AXES[axis][0]
    cited = set()
    for ref in refs:
        key = ref.path, ref.line
        # Master can pass diagnostics to retries. Only echo registered input coordinates.
        if ref.path not in sources or ref.path not in lines:
            raise ValueError(f"{name}: {axis} needs the exact selected evidence path including evidence/")
        source = lines[ref.path]
        location = f"{name}: {axis} at {ref.path}:{ref.line}"
        if key in cited:
            raise ValueError(f"{location} is cited twice")
        if ref.line > len(source):
            raise ValueError(
                f"{location} exceeds the file length ({len(source)}). Use the staged file's line number."
            )
        if source[ref.line - 1].strip() != ref.quote:
            raise ValueError(f"{location} needs the exact trimmed line including any excerpt prefix")
        cited.add(key)
    if (axis == "driver" or decisive) and not any(sources[path] == kind for path, _ in cited):
        hint = " to anchor the review" if axis == "driver" else " or mark it unknown"
        raise ValueError(f"{name}: cite {kind} for {axis}{hint}")


def count_findings(states, findings, sources, lines, name):
    """Apply the same citation and voting rules in single and batch reviews."""
    if findings.keys() != AXES.keys():
        raise ValueError(f"{name}: review all four evidence axes")
    for axis, (_, supports, refutes) in AXES.items():
        finding = findings[axis]
        if finding.state not in (supports, refutes, "unknown"):
            raise ValueError(f"{name}: {axis} requires {supports}, {refutes} or unknown")
        check_refs(finding.refs, lines, sources, axis, name, finding.state != "unknown")
        states[axis][finding.state] += 1


def agreement_for(states):
    agreement = {
        axis: next(iter(counts)) if len(counts) == 1 else "disputed" for axis, counts in states.items()
    }
    disposition = "unresolved"
    if any(agreement[k] == negative for k, (_, _, negative) in AXES.items()):
        disposition = "counterevidence"
    elif all(agreement[k] == positive for k, (_, positive, _) in AXES.items()):
        disposition = "candidate_for_engineering_review"
    return agreement, disposition


def assess(root, dut, *, roles=ROLES):
    case, version = load_case(root, dut)
    index, lines = snapshot(root, case, version)
    if json.loads(file(root, "packet.json").read_bytes(), object_pairs_hook=_unique) != index:
        raise ValueError("Input packet changed. Prepare a fresh task.")
    states = {axis: Counter() for axis in AXES}
    hashes = {}
    for role in roles:
        name = f"rca_output/{role}.json"
        opinion, hashes[role] = read(root, name, Opinion)
        if (
            opinion.role != role
            or opinion.packet != index["packet"]
            or opinion.findings.keys() != AXES.keys()
        ):
            raise ValueError(f"{name}: check role, packet and the four required axes")
        count_findings(states, opinion.findings, case.sources, lines, name)
    agreement, disposition = agreement_for(states)
    return dict(
        dut=dut,
        packet=index["packet"],
        opinions=hashes,
        votes=states,
        agreement=agreement,
        disposition=disposition,
        reproduction="not_verified",
        repair="not_tested",
    )


class ReviewChecker(Checker):
    """Accept only complete, source-bound opinions after Master finishes collecting them."""

    def __init__(self, dut, cfg=None, **kwargs):
        super().__init__()
        self.dut_name = dut
        self.count = cfg.get_value("runtime_options.rca_rounds", 1) if cfg is not None else 1

    def do_check(self, is_complete=False, **kwargs):
        """Check each complete panel against the original packet and compare independent rounds."""
        try:
            root = Path(self.workspace).resolve()
            from .series import study

            result = study(root, self.dut_name, self.count)
            if is_complete:
                publish(root / "rca_output/summary.json", result)
            return True, result
        except (OSError, ValueError) as exc:
            return False, dict(
                error_code="RCA_INVALID_REVIEW",
                error=str(exc)[:350],
                next_action="Read case.json and packet.json, then correct the indicated opinion.",
            )
