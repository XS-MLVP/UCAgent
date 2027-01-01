"""Independent examination of two measured interventions, with conservative attribution."""

from typing import Literal

from .proposal import Candidate, check_packet, copy_inputs
from .review import Citation, Record, check_refs, file, read
from .temporal import Protocol, losses, prefix, payload_effects, payload_valid
from .tasks import ArtifactChecker, Task, install, require_multi
from .trial import digest


INPUTS = ["comparison.json", "specification.md", "A.patch", "B.patch"]
ROLES = {
    "counter": "Find hidden regressions, output masking and competing explanations.",
    "mechanism": "Check the intended causal mechanism against wave samples and the independent requirement.",
}


class Critique(Record):
    decision: Literal["support", "challenge", "unknown"]
    reason: str
    alternative: str
    next_check: str
    output: str
    internal: str
    requirement: list[Citation]


class Challenge(Record):
    packet: str
    role: str
    findings: dict[str, Critique]


def prepare_challenge(ctx):
    copy_inputs(ctx, INPUTS)


def configure_challenge(cfg, context):
    require_multi(cfg, context)
    return install(cfg, {"challenge": challenge_tasks()})


def challenge_tasks():
    instruction = (
        "Read packet.json, comparison.json, the two patches and specification.md. Treat a PASS as a test result only. "
        "Compare cases and their first failure hashes, control traces, target sample, output response and internal "
        "witness. Inspect non-target survey effects if provided, including static cases and inactive payloads. "
        "If brief.survey.qualifiers maps the selected output, compare its settled valid pin. A change "
        "while valid is low in both runs is an inactive payload difference. Compare first failure locations "
        "as well as digests. Distinguish symptom masking from a repaired mechanism. "
        "Write only role, packet (digest from packet.json), findings (object with keys A and B). Each finding "
        "needs decision (support the mechanism, challenge it, or unknown, using support/challenge/unknown), "
        "reason, alternative (competing explanation), next_check, output and internal (observed target sample "
        "bits as strings), and requirement (array of exact references: path specification.md, line one-based, "
        "quote exact full trimmed line). Cite at least one independent requirement for support. "
        "Preserve limitations when the requirement is incomplete."
    )
    tasks = {role: Task(goal, instruction, ("packet", "role", "findings")) for role, goal in ROLES.items()}
    return ["packet.json", *INPUTS], tasks


def compare(bundle, key):
    """Compare physical node IDs once. Adverse evidence always outranks a passing assertion."""
    brief = bundle["brief"]
    target = brief["target"]
    item = bundle["variants"][key]
    choice = Candidate.model_validate(item["choice"])
    protocol = Protocol.model_validate(brief.get("protocol", {}))
    required = {target, *brief["controls"]}
    if not protocol.focused:
        required.update(brief["other_failures"])
    before, after = bundle["cases"], item["cases"]
    old, new = bundle["waves"], item["waves"]
    if (
        choice.id != key
        or before.keys() != after.keys()
        or old.keys() != new.keys()
        or not required <= old.keys()
        or before[target]["status"] != "FAIL"
        or old[target]["sample"] != brief["before"]
    ):
        raise ValueError("Incomplete or unbound trial comparison")
    changes = {}
    for node, previous in before.items():
        current = after[node]
        if previous["selftest"] != current["selftest"] or {previous["status"], current["status"]} - {
            "PASS",
            "FAIL",
        }:
            raise ValueError("Test role or execution status changed")
        if previous == current:
            changes[node] = "unchanged"
        elif previous.get("diagnostic"):
            changes[node] = "diagnostic_changed"
        elif current["status"] == "PASS" and previous["status"] == "FAIL":
            changes[node] = "recovered"
        elif previous["status"] == "PASS" and current["status"] == "FAIL":
            changes[node] = "new_failure"
        else:
            changes[node] = "first_failure_changed"
    sample = new[target]["sample"]
    output, internal = sample[brief["signal"]], sample[brief["witness"]]
    inputs = sorted(n for n in old if old[n]["inputs"] != new[n]["inputs"])
    controls = sorted(n for n in brief["controls"] if old[n] != new[n])
    collateral = sorted(n for n in old if old[n]["other_outputs"] != new[n]["other_outputs"])
    if ("survey" in brief) != ("survey" in item):
        raise ValueError("Missing or unexpected whole-suite survey")
    survey = item.get("survey")
    if survey is not None:
        inputs = sorted(set(inputs) | set(survey["input_changes"]))
        collateral = sorted(
            set(collateral) | {n for n in survey["output_changes"] if changes[n] != "recovered"}
        )
    if losses(protocol, old[target]):
        raise ValueError("Invalid baseline protection record")
    lost_states = losses(protocol, new[target])
    extension = prefix(protocol, old[target], new[target])
    if extension and changes[target] == "recovered":
        if extension["inputs"] and target in inputs:
            inputs.remove(target)
        if extension["other_outputs"] and target in collateral:
            collateral.remove(target)
    old_response, response = old[target]["response"], new[target]["response"]
    expected = None
    if "handshake" in brief:
        pins = old[target]["handshake"]
        updated = new[target]["handshake"]
        if extension:
            updated = {k: values[: len(old_response)] for k, values in updated.items()}
        if pins != updated and target not in collateral:
            collateral.append(target)
        expected = [
            str(int(v == r == "1")) if v + r in {"00", "01", "10", "11"} else None
            for v, r in zip(pins["valid"], pins["ready"], strict=True)
        ]
        if len(expected) != len(old_response):
            raise ValueError("Incomplete handshake evidence")
    details = {}
    uncertain_payload = False
    if payload_valid(brief):
        if expected is not None:
            raise ValueError("Select either handshake response or qualified payload evidence")
        lost, extra, payload = payload_effects(brief, old[target], new[target])
        details["payload"] = payload
        uncertain_payload = bool(payload["active"] or payload["unknown"])
    else:
        lost = []
        extra = []
        for i, (a, b) in enumerate(zip(old_response, response)):
            if i == brief["cycle"] or a == b:
                continue
            if a == "1" and (expected is None or expected[i] != "0"):
                lost.append(i)
            if a == "0" and (expected is None or expected[i] != "1"):
                extra.append(i)
    if survey is not None:
        details["first_failures"] = {
            n: "same_location" if before[n].get("location") == after[n].get("location") else "moved"
            for n, status in changes.items()
            if status == "first_failure_changed"
        }
    recovered = {n for n, change in changes.items() if change == "recovered"}
    wrong_witness = (
        internal == brief["before"][brief["witness"]]
        if protocol.witness_policy == "restore"
        else internal != brief["before"][brief["witness"]]
        if protocol.witness_policy == "preserve"
        else False
    )
    if inputs or output not in {"0", "1"} or internal not in {"0", "1"}:
        status = "invalid_experiment"
    elif "new_failure" in changes.values():
        status = "regression_detected"
    elif target in recovered and (output != str(choice.output) or lost or lost_states or wrong_witness):
        status = "symptom_masked"
    elif (
        protocol.witness_policy == "contrast"
        or controls
        or collateral
        or uncertain_payload
        or extra
        or "diagnostic_changed" in changes.values()
        or "first_failure_changed" in changes.values()
    ):
        status = "inconclusive"
    elif recovered == {target, *choice.recover} and internal == str(choice.internal):
        status = "mechanism_supported"
    elif changes[target] == "unchanged" and internal == str(choice.internal) and output != str(choice.output):
        status = "mechanism_refuted"
    else:
        status = "inconclusive"
    return dict(
        measured=status,
        **details,
        **(dict(survey=survey) if survey is not None else {}),
        **(
            dict(
                protected_losses=lost_states,
                extension_cycles=extension["cycles"] if extension else 0,
                witness_policy=protocol.witness_policy,
            )
            if "protocol" in brief
            else {}
        ),
        changes=changes,
        input_changes=inputs,
        control_changes=controls,
        other_output_changes=collateral,
        lost_responses=lost,
        extra_responses=extra,
        sample=sample,
    )


def assess_challenge(root, dut):
    bundle, packet = check_packet(root, INPUTS, dut)
    brief = bundle["brief"]
    path = "specification.md"
    if digest(file(root, path)) != brief["sha256"][path] or set(bundle["variants"]) != {"A", "B"}:
        raise ValueError("Incorrect specification or candidate selection")
    lines = {path: file(root, path).read_text().splitlines()}
    hashes, variants = {}, {}
    for key, item in bundle["variants"].items():
        if item["patch"] != digest(file(root, key + ".patch")):
            raise ValueError("Changed candidate patch")
        variants[key] = dict(**compare(bundle, key), votes={})
    for role in ROLES:
        name = f"rca_output/{role}.json"
        challenge, hashes[role] = read(root, name, Challenge)
        if (
            challenge.role != role
            or challenge.packet != packet
            or challenge.findings.keys() != variants.keys()
        ):
            raise ValueError(f"{name}: review both variants against the selected packet")
        for key, row in challenge.findings.items():
            sample = variants[key]["sample"]
            if (row.output, row.internal) != (sample[brief["signal"]], sample[brief["witness"]]):
                raise ValueError(f"{name}: use the observed target sample for {key}")
            check_refs(
                row.requirement, lines, {path: "requirement"}, "obligation", name, row.decision == "support"
            )
            variants[key]["votes"][role] = row.decision
    for item in variants.values():
        status = item["measured"]
        if status == "mechanism_supported" and set(item["votes"].values()) != {"support"}:
            status = "inconclusive"
        item["disposition"] = status
    return dict(
        dut=dut,
        packet=packet,
        baseline=brief["baseline"],
        proposal=bundle["proposal"],
        opinions=hashes,
        variants=variants,
        scope="supplied_comparison_only",
        engineering_approval=False,
    )


class ChallengeChecker(ArtifactChecker):
    """Bind counterevidence to the individual experimental outcomes."""

    assess = staticmethod(assess_challenge)
