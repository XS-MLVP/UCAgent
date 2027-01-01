"""RCA transitions between registered hypotheses and tool-owned measurements."""

from .challenge import INPUTS, assess_challenge, challenge_tasks
from .handoff import export
from .proposal import PROPOSAL, assess_proposal, forecast, proposal_tasks
from .review import file, publish
from .trial import assess_trial, digest, inventory


def add_probes(number, reviewers, operation, configured, instructions):
    prefix = f"rounds/{number}"
    for phase, definition in proposal_tasks().items():
        reviewers(
            phase,
            "Freeze predictions first. Each editor changes only its own statement.",
            definition,
            prefix + "/proposal",
        )
    for label in "AB":
        goal = "Measure one isolated RTL variant. Never edit a test, publish or refresh."
        profile = dict(
            description=goal,
            system=goal + instructions,
            allowed_tools=[
                "ReadTextFile",
                "SearchText",
                "GetFileInfo",
                "UTProject",
                "BuildToffeeDUT",
                "RunToffee",
                "WaveInfo",
                "CoverageInfo",
            ],
            **{k: configured[k] for k in ("agent", "command") if k in configured},
        )
        operation("trial_" + label.lower(), prefix + "/variants/" + label, goal, profile)
    reviewers(
        "challenge",
        "Independently attempt to falsify both proposed mechanisms.",
        challenge_tasks(),
        prefix + "/challenge",
    )


def packet(path, names):
    hashes = {name: digest(file(path, name)) for name in names}
    publish(path / "packet.json", dict(packet=hashes[names[0]], sha256=hashes))


def transfer(folder, spec, split, phase, *, verify_only=False):
    """Each step uses the checked outputs of earlier stages, never an execution log."""
    base, proposal, variants, challenge = (folder / n for n in ("base", "proposal", "variants", "challenge"))
    after = {k: variants / k for k in "AB"}
    options = dict(native=True, handshake=spec.handshake, verify_only=verify_only)
    if phase == "group":
        export(base, proposal, **options)
        if not verify_only:
            packet(proposal, PROPOSAL)
    elif phase == "edit":
        export(base, variants, proposal=proposal, **options)
        if not verify_only:
            for job in after.values():
                for name in ("dut", "results", "env"):
                    (job / "ut_project" / name).mkdir(exist_ok=True)
                trial, hashes = inventory(job, spec.dut)
                publish(job / "packet.json", hashes)
                if trial.window():
                    publish(job / "window.json", trial.window())
    elif phase == "trial_b":
        export(base, challenge, proposal=proposal, after=after, **options)
        if not verify_only:
            packet(challenge, INPUTS)
    elif phase == "challenge":
        mapping = {key: spec.nodes.get(info["report"]) for key, info in split["claims"].items()}
        return export(
            base,
            folder / "final",
            proposal=proposal,
            after=after,
            challenge=challenge,
            group=base,
            mapping=mapping,
            **options,
        )


def intervene(root, spec, number, split, phase, complete):
    folder = root / "rounds" / str(number)
    path = folder / "proposal"
    if phase == "predict":
        plan = forecast(path, spec.dut)
        if complete:
            publish(path / "frozen.json", plan)
        return
    if phase == "edit":
        result = assess_proposal(path, spec.dut)
    elif phase in ("trial_a", "trial_b"):
        path = folder / "variants" / phase[-1].upper()
        result = assess_trial(path, spec.dut)
    elif phase == "challenge":
        path = folder / "challenge"
        result = assess_challenge(path, spec.dut)
    elif phase != "group":
        raise ValueError("Unregistered probe phase")
    if complete:
        if phase != "group":
            publish(path / "rca_output/summary.json", result)
        transfer(folder, spec, split, phase)


def verify_intervention(root, spec, number, split):
    folder = root / "rounds" / str(number)
    result = transfer(folder, spec, split, "challenge", verify_only=True)
    for key in "AB":
        if digest(file(folder, f"variants/{key}.patch")) != digest(file(folder, f"final/{key}.patch")):
            raise ValueError("A published variant patch changed")
    return result
