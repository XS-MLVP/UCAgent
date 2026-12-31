"""Pre-registered temporal obligations, independent of any model or waveform decoder."""

from typing import Literal
from pydantic import Field, model_validator

from .review import Record


class Survey(Record):
    """Request complete native I/O comparisons with optional diagnostic classifications."""

    qualifiers: dict[str, str] = Field(default_factory=dict)
    reset: str | None = None


def compare_recordings(before, after, target):
    """Report non-target effects. The target has its own more detailed prefix and timing checks."""
    left, right = before["full"], after["full"]
    selected = {n for n, r in left["cases"].items() if not r["selftest"]}
    if target not in selected or any(
        {n for n, r in job["cases"].items() if not r["selftest"]} != selected
        or job["recordings"].keys() != selected
        for job in (left, right)
    ):
        raise ValueError("Incomplete survey of native recordings")
    inputs, outputs, static = [], {}, []
    for node in sorted(selected):
        a, b = (part["recordings"][node]["signature"] for part in (left, right))
        if a.keys() != b.keys() or not {"edges", "inputs", "outputs"} <= a.keys():
            raise ValueError("Mismatched survey signatures")
        if node == target:
            continue
        if a["edges"] == b["edges"] == 0:
            static.append(node)
            continue
        if a["edges"] != b["edges"] or a["inputs"] != b["inputs"]:
            inputs.append(node)
        if a["outputs"] != b["outputs"]:

            def same(k):
                return k in a and a[k] == b[k]

            if same("outside_reset") and node not in inputs:
                reason = "reset_only"
            elif same("qualified") and node not in inputs:
                reason = "inactive_payload_only"
            else:
                reason = "other"
            outputs[node] = reason
    return dict(native_cases=len(selected), static=static, input_changes=inputs, output_changes=outputs)


def payload_valid(brief):
    """Only an explicitly registered output qualifier can identify a payload."""
    return brief.get("survey", {}).get("qualifiers", {}).get(brief["signal"])


def valid_samples(wave, name):
    values = wave.get("pins", {}).get(name, {}).get("post_edge", [])
    if not values or len(values) != len(wave["response"]):
        raise ValueError("Missing settled samples of the registered payload qualifier")
    return values


def payload_effects(brief, left, right):
    """A settled payload change is not by itself a dropped transaction."""
    name = payload_valid(brief)
    original, updated = (valid_samples(wave, name) for wave in (left, right))
    cycle = brief["cycle"]
    if cycle >= min(len(original), len(updated)) or original[cycle] != "1":
        raise ValueError("Only an originally valid payload can be tested at the registered edge")
    lost, extra = [], []
    changes = dict(qualifier=name, inactive=[], active=[], unknown=[])
    for i, (a, b) in enumerate(zip(original, updated)):
        changed = left["response"][i] != right["response"][i]
        if {a, b} - {"0", "1"}:
            if changed or a != b or i == cycle:
                changes["unknown"].append(i)
        elif a != b:
            (lost if a == "1" else extra).append(i)
        elif i != cycle and changed:
            changes["active" if a == "1" else "inactive"].append(i)
    return lost, extra, changes


class Protected(Record):
    signal: str
    cycle: int = Field(ge=0)
    value: int = Field(ge=0, le=1)
    phase: Literal["pre_edge", "post_edge"] = "post_edge"


class Protocol(Record):
    witness_policy: Literal["restore", "preserve", "contrast"] = "restore"
    additional_pins: list[str] = Field(default_factory=list)
    protected: list[Protected] = Field(default_factory=list)
    focused: bool = False
    allow_extension: bool = False
    clear_guard: bool = False

    @model_validator(mode="after")
    def distinct(self):
        seen = {(p.signal, p.cycle, p.phase) for p in self.protected}
        if len(seen) != len(self.protected) or len(set(self.additional_pins)) != len(self.additional_pins):
            raise ValueError("Select unique signals and one expectation per phase and edge")
        if self.clear_guard and not self.protected:
            raise ValueError("Protect a normal operation before authorizing a register clear")
        return self

    def pins(self):
        return sorted(set(self.additional_pins) | {p.signal for p in self.protected})


def losses(protocol, wave):
    """Reject incomplete captures instead of treating a missing value as an intact function."""
    missing = []
    for item in protocol.protected:
        values = wave.get("pins", {}).get(item.signal, {}).get(item.phase, [])
        if item.cycle >= len(values):
            raise ValueError("No measured sample for a protected signal")
        if values[item.cycle] != str(item.value):
            missing.append(item.model_dump())
    return missing


def prefix(protocol, left, right):
    """Compare the complete historical prefix before crediting an extended call."""
    if not protocol.allow_extension or right["edges"] <= left["edges"]:
        return None
    n = left["edges"]

    def equal(key):
        if len(left[key]) != n or len(right[key]) != right["edges"]:
            raise ValueError("Incomplete per-edge signatures")
        return left[key] == right[key][:n]

    return dict(
        cycles=right["edges"] - n, inputs=equal("edge_inputs"), other_outputs=equal("edge_other_outputs")
    )
