"""Export fresh, independently checkable inputs between native tasks. Never launch a tool or agent."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from .challenge import assess_challenge
from .group import assess_group, inventory as group_inventory
from .inquiry import assess_inquiry
from .proposal import Plan, assess_proposal, materialize, read_json
from .review import file, read, write_once
from .temporal import compare_recordings, losses, valid_samples
from .trial import assess_trial, digest, inventory


def verified(root, assess, dut, *, name="rca_output/summary.json"):
    summary = file(root, name)
    version = digest(summary)
    result = assess(root, dut)
    expected = (json.dumps(result, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode()
    if summary.read_bytes() != expected or digest(summary) != version:
        raise ValueError("Published evidence does not replay")
    return result, version


def create(root, name, raw):
    path = root / name
    if path.resolve() != path or not path.is_relative_to(root):
        raise ValueError("Unexpected handoff destination")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(raw)


def measured(root, trial, handshake, *, collected=False):
    name = "measurement.json" if collected else "rca_output/summary.json"
    kwargs = {"index": "trial-inputs.json"} if collected else {}
    if handshake is None:
        return verified(root, lambda path, dut: assess_trial(path, dut, **kwargs), trial.dut, name=name)
    traces = {}

    def recheck(path, dut):
        result = assess_trial(path, dut, handshake=handshake, **kwargs)
        traces.update(result["waves"][trial.target].pop("handshake"))
        return result

    run, version = verified(root, recheck, trial.dut, name=name)
    run["waves"][trial.target]["handshake"] = traces
    return run, version


def baseline(root, handshake, *, collected=False):
    trial, hashes = inventory(root, json.loads(file(root, "trial.json").read_bytes())["dut"])
    run, version = measured(root, trial, handshake, collected=collected)
    cases = run["full"]["cases"]
    failures = {node: row["location"] for node, row in cases.items() if row["status"] == "FAIL"}
    if (
        trial.target not in failures
        or set(failures) - set([trial.target, *trial.related])
        or set(failures) & set(trial.controls)
    ):
        raise ValueError(
            "Require a reproduced target, passing controls and registration of all baseline failures"
        )
    observed = run["waves"][trial.target]
    if set(observed["sample"].values()) - {"0", "1"}:
        raise ValueError("Need known binary values at the registered rising edge")
    selected = {
        "design.sv": trial.source,
        "specification.md": "specification.md",
        "target.py": "ut_project/" + trial.target.split("::")[0],
    }
    brief = dict(
        dut=trial.dut,
        source=trial.source,
        question=trial.question,
        target=trial.target,
        cycle=trial.cycle,
        baseline=version,
        signal=trial.signal,
        witness=trial.witness,
        before=observed["sample"],
        assertion=failures.pop(trial.target),
        other_failures=failures,
        controls=trial.controls,
        sha256={alias: hashes[path] for alias, path in selected.items()},
    )
    if trial.survey is not None:
        brief["survey"] = trial.survey.model_dump()
        if trial.qualifier and valid_samples(observed, trial.qualifier)[trial.cycle] != "1":
            raise ValueError("Select a baseline edge where the registered payload is valid")
    if trial.protocol:
        if losses(trial.protocol, observed):
            raise ValueError("Baseline does not reproduce the registered protected states")
        brief["protocol"] = trial.protocol.model_dump()
        brief["diagnostic_only"] = {k: c["diagnostic"] for k, c in cases.items() if c.get("diagnostic")}
        brief["clock"] = trial.clock
    if handshake is not None:
        pins = observed["handshake"]
        before = [pins[k][trial.cycle] for k in ("valid", "ready")]
        if set(before) - {"0", "1"} or str(int(before == ["1", "1"])) == observed["sample"][trial.signal]:
            raise ValueError("Selected edge must contradict the registered one-cycle handshake")
        brief["handshake"] = list(handshake)
    return trial, hashes, run, brief, selected


def transactions(wave):
    """Audit every registered one-edge obligation, including residual errors outside the target."""
    pins = wave["handshake"]
    missing, unexpected, unknown = [], [], []
    accepted = 0
    for index, (valid, ready, response) in enumerate(
        zip(pins["valid"], pins["ready"], wave["response"], strict=True)
    ):
        if {valid, ready, response} - {"0", "1"}:
            unknown.append(index)
            continue
        if valid == ready == "1":
            accepted += 1
            if response == "0":
                missing.append(index)
        elif response == "1":
            unexpected.append(index)
    return dict(
        edges=len(wave["response"]),
        accepted=accepted,
        responses=wave["response"].count("1"),
        missing=missing,
        unexpected=unexpected,
        unknown=unknown,
    )


def reconcile(report, run, variants, target):
    """Only the original recordings can support a final cross-cycle decision."""
    counts = {"baseline": transactions(run["waves"][target])}
    resolved = {}
    for key, item in report["variants"].items():
        row = transactions(variants[key]["waves"][target])
        counts[key] = row
        decision = item["disposition"]
        if decision == "mechanism_supported" and any(row[k] for k in ("missing", "unexpected", "unknown")):
            decision = "inconclusive"
        resolved[key] = dict(item, disposition=decision)
    return dict(report, variants=resolved, transactions=counts)


def feedback(job, trial, hashes, report, mapping):
    """Link the measured outcomes to source IDs after independent review. Never count aliases as trials."""
    assess = assess_inquiry if (job / "supplement.json").exists() else assess_group
    group, version = verified(job, assess, trial.dut)
    catalog, _, _ = group_inventory(job, trial.dut)
    if not isinstance(mapping, dict) or mapping.keys() != catalog.reports.keys():
        raise ValueError("Supply exactly one explicit mapping per report, null for unlinked reports")
    by_node = {}
    for member, node in mapping.items():
        if node is None:
            continue
        sources = catalog.reports[member].sources
        if node not in [trial.target, *trial.related] or hashes[trial.source] not in {
            catalog.sha256[name] for name, kind in sources.items() if kind == "rtl"
        }:
            raise ValueError("Report must cite the same RTL and a registered failure node")
        by_node.setdefault(node, []).append(member)
    if trial.target not in by_node:
        raise ValueError("At least one report must link to the target")
    rows = []
    for members in group["candidate_groups"]:
        nodes = {mapping[key] for key in members}
        outcomes = {}
        for key, item in report["variants"].items():
            effect = "unresolved"
            if None not in nodes and len(nodes) > 1 and item["disposition"] != "invalid_experiment":
                changes = {item["changes"][n] for n in nodes}
                if len(changes) > 1:
                    effect = "divergent"
                elif changes == {"recovered"} and item["disposition"] == "mechanism_supported":
                    effect = "joint_recovery"
            outcomes[key] = effect
        rows.append(dict(members=members, independent_nodes=len(nodes - {None}), outcomes=outcomes))
    return dict(
        group=version,
        by_node=by_node,
        unlinked=sorted(k for k, v in mapping.items() if v is None),
        groups=rows,
        unresolved=group["unresolved"],
    )


def export(
    root,
    dest,
    *,
    proposal=None,
    after=None,
    challenge=None,
    group=None,
    mapping=None,
    handshake=None,
    native=False,
    verify_only=False,
):
    """A packet, two isolated trial inputs, or a blind challenge. All original jobs stay untouched."""
    root = Path(root).resolve(strict=True)
    dest = Path(dest).absolute()
    if proposal:
        registered = read_json(Path(proposal).resolve(strict=True), "brief.json").get("handshake")
        if (native or handshake is not None) and (list(handshake) if handshake else None) != registered:
            raise ValueError("Cannot change the pre-registered handshake")
        handshake = registered
    trial, hashes, run, brief, selected = baseline(root, handshake, collected=native)
    inputs = [root]
    if proposal:
        proposal = Path(proposal).resolve(strict=True)
        inputs.append(proposal)
    if after:
        if not proposal or set(after) != {"A", "B"}:
            raise ValueError("Select the proposal and both independent trials")
        after = {k: Path(v).resolve(strict=True) for k, v in after.items()}
        inputs.extend(after.values())
    if challenge:
        if not after:
            raise ValueError("Supply both measured variants before closing an investigation")
        challenge = Path(challenge).resolve(strict=True)
        inputs.append(challenge)
    if group is not None or mapping is not None:
        if not challenge or not group or mapping is None:
            raise ValueError("Feedback requires a challenge, a completed group and a report mapping")
        group = Path(group).resolve(strict=True)
        if group != root or not native:
            inputs.append(group)
    if len(set(inputs)) != len(inputs) or any(dest.resolve().is_relative_to(p) for p in inputs):
        raise ValueError("Choose separate original, proposal, variant and destination directories")
    if not verify_only:
        dest.mkdir(parents=True, exist_ok=native)

    def emit(name, raw):
        if verify_only:
            if file(dest, name).read_bytes() != raw:
                raise ValueError(f"Changed handoff {name}")
        elif native:
            write_once(dest / name, raw)
        else:
            create(dest, name, raw)

    def record(name, value):
        emit(name, (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode())

    if not proposal:
        for alias, path in selected.items():
            raw = file(root, path).read_bytes()
            if sha256(raw).hexdigest() != hashes[path]:
                raise ValueError("Baseline input changed during planning export")
            emit(alias, raw)
        record("brief.json", brief)
        return
    registered, forecast = verified(proposal, assess_proposal, trial.dut)
    if (
        registered["baseline"] != brief["baseline"]
        or json.loads(file(proposal, "brief.json").read_bytes()) != brief
    ):
        raise ValueError("The forecast describes another baseline")
    plan, plan_hash = read(proposal, "rca_output/plan.json", Plan)
    if plan_hash != registered["plan"] or digest(file(proposal, "design.sv")) != hashes[trial.source]:
        raise ValueError("Proposal changed during handoff")
    variants = {}
    for choice in plan.candidates:
        key = choice.id
        source, patch = materialize(proposal, choice, trial.source)
        emit(key + ".patch", patch)
        if not after:
            for name, expected in hashes.items():
                data = file(root, name).read_bytes()
                if sha256(data).hexdigest() != expected:
                    raise ValueError("Baseline input changed during export")
                emit(f"{key}/{name}", source if name == trial.source else data)
            continue
        job = after[key]
        _, current = inventory(job, trial.dut)
        if current != {**hashes, trial.source: sha256(source).hexdigest()}:
            raise ValueError(f"Variant {key} changed unregistered input bytes")
        result, version = measured(job, trial, handshake)
        if (
            result["runtime"] != run["runtime"]
            or result["full"]["cases"].keys() != run["full"]["cases"].keys()
        ):
            raise ValueError("Runtime or full case inventory changed between trials")
        variants[key] = dict(
            trial=version,
            patch=sha256(patch).hexdigest(),
            choice=choice.model_dump(exclude_unset=True),
            cases=result["full"]["cases"],
            waves=result["waves"],
        )
        if trial.survey is not None:
            variants[key]["survey"] = compare_recordings(run, result, trial.target)
    if after:
        specification = file(root, "specification.md").read_bytes()
        if sha256(specification).hexdigest() != hashes["specification.md"]:
            raise ValueError("Specification changed during handoff")
        emit("specification.md", specification)
        record(
            "comparison.json",
            dict(
                dut=trial.dut,
                brief=brief,
                proposal=forecast,
                cases=run["full"]["cases"],
                waves=run["waves"],
                variants=variants,
            ),
        )

    if challenge:
        report, version = verified(challenge, assess_challenge, trial.dut)
        if report["packet"] != digest(dest / "comparison.json"):
            raise ValueError("Challenge used a different set of observations")
        if handshake:
            report = reconcile(report, run, variants, trial.target)
        result = dict(report, challenge=version, scope="local_counterfactual_only")
        if group:
            failures = {
                n
                for n, c in run["full"]["cases"].items()
                if c["status"] == "FAIL" and not c["selftest"] and not c.get("diagnostic")
            }
            if not isinstance(mapping, dict) or any(
                v is not None and (not isinstance(v, str) or v not in failures) for v in mapping.values()
            ):
                raise ValueError("Only measured DUT assertion failures can be linked")
            result["feedback"] = feedback(group, trial, hashes, report, mapping)
        record("closure.json", result)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--proposal", type=Path)
    parser.add_argument("--after", nargs=2, metavar=("A", "B"), type=Path)
    parser.add_argument("--challenge", type=Path)
    parser.add_argument("--group", type=Path)
    parser.add_argument("--mapping", type=Path)
    parser.add_argument(
        "--handshake",
        nargs=2,
        metavar=("VALID", "READY"),
        help="Register a one-edge valid/ready response obligation before predicting",
    )
    args = parser.parse_args()
    export(
        args.baseline,
        args.destination,
        handshake=args.handshake,
        proposal=args.proposal,
        challenge=args.challenge,
        group=args.group,
        mapping=read_json(args.mapping.absolute().parent, args.mapping.name) if args.mapping else None,
        after=dict(zip("AB", args.after, strict=True)) if args.after else None,
    )


if __name__ == "__main__":
    main()
