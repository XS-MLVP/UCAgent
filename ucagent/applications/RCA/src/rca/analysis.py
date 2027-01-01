"""Native analysis stages. Master owns every delegation, retry and transition."""

from dataclasses import replace
from itertools import combinations
from pathlib import Path

from .group import group_tasks
from .inquiry import assess_inquiry, collector_profile, supplement
from .panel import (
    FOLLOW_UP,
    measured_lines,
    fingerprint,
    gaps,
    intake,
    panel_result,
    sources,
    split_claims,
    stage_collection,
)
from .proposal import read_json
from .probes import add_probes, intervene, verify_intervention
from .review import AXES, ROLES, publish, write_once, file
from .series import overlap, rounds
from .tasks import ArtifactChecker, Task, install, require_multi
from .trial import configure_trial, assess_trial, inventory as trial_inventory


SPLIT = Task(
    "Split the original Markdown reports into individually falsifiable claims.",
    "Read intake.json and each listed report. Use only role, packet (the intake packet digest), claims (array). "
    "Each entry has report (the exact report ID), start, end (one-based inclusive integer line range), "
    "claim (single allegation, no verdict). Include every nonblank line, including headings, in at least one range. "
    "Keep distinct mechanisms separate. Use the original order. Do not combine reports.",
    ("role", "packet", "claims"),
)


def panel_tasks(prefix, *, recheck=False):
    prompt = (
        f"Read {prefix}/packet.json and {prefix}/catalog.json. Inspect selected evidence using the same {prefix}/ "
        "prefix in file tools. Set packet to the digest in packet.json. Set claims to an object keyed by EVERY "
        "claim ID in catalog.reports. Each value contains counterexample (a testable alternative) and findings. "
        "Use exactly the following axes (required evidence kind and state choices): "
        + ", ".join(f"{k} ({kind}, {yes}/{no}/unknown)" for k, (kind, yes, no) in AXES.items())
        + ". Every finding has state, basis and refs. Each reference has path (the catalog evidence/source alias "
        "such as evidence/source1.txt, keep evidence/ and omit only the round prefix), line (one-based) and quote (exact entire trimmed line). "
        "Cite an RTL line for driver even if unknown. For missing evidence mark unknown with a specific gap and "
        "refs=[]. Do not infer obligations from implementation. Submit only role, packet and claims."
    )
    keys = ("role", "packet", "claims")
    if recheck:
        keys += ("supplement",)
        prompt = prompt.replace("Submit only role, packet and claims.", "")
        prompt += (
            f" Also read {prefix}/supplement.json. Set the fourth top-level field supplement to its digest. "
            f"Read {prefix}/measurements.txt. Only cited members can use their exact measurements.txt line as a trigger. "
            "Cite this file as measurements.txt. Keep missing axes unknown."
        )
    return {
        name: Task(purpose, prompt, keys, name) for name, purpose in (FOLLOW_UP if recheck else ROLES).items()
    }


def configure_analysis(cfg, context):
    """Expand the selected number of full rounds into the framework's ordinary stage plan."""
    require_multi(cfg, context, "ut_project")
    root = Path(context["WORKSPACE"]).resolve()
    dut = context["DUT"]
    spec, index = intake(root, dut)
    count = rounds(cfg.get_value("runtime_options.rca_rounds", 1))
    if index["trial"]:
        configure_trial(cfg, context)
    stages, files, tools, scopes = [], {}, {}, {}
    writable = ["rca_output"]

    def stage(phase, description, instruction):
        name = f"r{number}_{phase}"
        stages.append(
            dict(
                name=name,
                desc=description,
                task=[instruction],
                checker=[
                    dict(
                        name=f"verify_{name}",
                        clss="AnalysisChecker",
                        args=dict(dut=dut, number=number, count=count, phase=phase),
                    )
                ],
            )
        )
        return name

    def reviewers(phase, description, definition, folder=""):
        inputs, tasks = definition
        name = f"r{number}_{phase}"
        roles = {}
        for role, task in tasks.items():
            key = f"r{number}_challenge_{role}" if phase == "challenge" else f"r{number}_{role}"
            roles[key] = replace(
                task,
                folder=folder,
                identity=role if folder else key,
                default_profile=task.default_profile or role,
            )
        prefix = f"{folder}/" if folder else ""
        outputs = [
            prefix + "rca_output/" + (t.identity or k) + (".json" if t.keys else ".sv")
            for k, t in roles.items()
        ]
        labels = ", ".join(f"{role} writes {path}" for role, path in zip(roles, outputs, strict=True))
        stage(
            phase,
            description,
            f"One scope=task plan. Each name is both contract and profile. {labels}. "
            "Omit inputs and depends_on. Keep the opinions independent.",
        )
        stages[-1]["output_files"] = outputs
        files[name] = ([prefix + n for n in inputs], roles)
        if folder:
            writable.append(prefix + "rca_output")

    def operation(phase, folder, instruction, profile):
        name = stage(
            phase,
            "Investigate using verified native tools in a separate workspace.",
            f"Delegate one scope=stage task with profile r{number}_{phase}. "
            "Omit contract, inputs and outputs. " + instruction,
        )
        scopes[name] = dict(directory=folder, profile=name)
        tools[name] = profile
        for child in ("dut", "results", "evidence", "logs"):
            writable.append(f"{folder}/ut_project/{child}")

    configured = cfg.get_value("multi.sub.profiles.collector", {})
    configured = configured.as_dict() if hasattr(configured, "as_dict") else configured
    for number in range(1, count + 1):
        base = f"rounds/{number}/base"
        reviewers(
            "split",
            "Decompose the selected reports.",
            (["intake.json", *spec.reports.values()], {"split": SPLIT}),
        )
        inputs = ["catalog.json", "packet.json", *sources(spec)]
        reviewers(
            "review",
            "Three independent reviews of every claim.",
            ([f"{base}/{n}" for n in inputs], panel_tasks(base)),
        )
        goal = "Read gaps.json and catalog.json. Check the strongest alternative using original evidence. "
        goal += (
            "Reproduce the registered target in trial.json and retain an actual WaveInfo cursor."
            if spec.probe
            else "Choose RTL2Spec evidence or an available registered regression to address the gaps."
        )
        collector = collector_profile(configured, index["trial"])
        collector["system"] += (
            " " + goal + " For RTL2Spec use generic_preflight and generic_evidence with config Generic."
        )
        if index["trial"]:
            collector["system"] += REGRESSION
        operation("collect", base, goal, collector)
        reviewers(
            "reassess",
            "Independent reassessment and attempted falsification after collection.",
            (
                [f"{base}/{n}" for n in [*inputs, "supplement.json", "measurements.txt"]],
                panel_tasks(base, recheck=True),
            ),
        )
        group_inputs, group_roles = group_tasks(sources(spec), active=True)
        note = (
            " Read measurements.txt and remaining.json for updated evidence and open axes. "
            "Only explicitly linked members may cite their own measurements.txt line as observation. "
            "Cite it as measurements.txt. Use only the requested fields."
        )
        reviewers(
            "group",
            "Compare root-cause partitions independently with the verified supplement.",
            (
                group_inputs + ["measurements.txt", "remaining.json"],
                {k: replace(v, instructions=v.instructions + note) for k, v in group_roles.items()},
            ),
            base,
        )
        if spec.probe:
            add_probes(number, reviewers, operation, configured, REGRESSION)

    install(cfg, files)
    cfg.un_freeze()
    try:
        cfg.set_value("stage", stages)
        cfg.set_value("write_dirs", list(dict.fromkeys(writable)))
        profiles = cfg.get_value("multi.sub.profiles").as_dict()
        cfg.set_value("multi.sub.profiles", {**profiles, **tools})
        cfg.set_value("multi.super.delegation.stage_profiles", {k: k for k in tools})
        cfg.set_value("multi.super.delegation.scoped_stages", scopes)
    finally:
        cfg.freeze()
    return {}


REGRESSION = (
    " Read trial.json. If window.json is provided, use its targets and copy its query exactly into WaveInfo "
    "adding run from the targeted result. For measured evidence use UTProject inspect, BuildToffeeDUT with NO arguments, "
    "RunToffee full then targeted using waveforms=true for BOTH runs and the exact targets in window.json. If there is no window file, "
    "use target then related then controls, omitting related only for protocol.focused. Keep all failures. "
    "Call WaveInfo on the targeted run and exact target. Use at_time at the registered cursor with a small "
    "window and signal_groups (clocks, inputs including reset if present, outputs including signal, internal "
    "including witness) with full scope paths. Omit signal_query. Check, journal and SubmitTaskResult."
)


def require_record(root, name, expected):
    """Check a public stage handoff without changing the accepted file."""
    if fingerprint(read_json(root, name)) != fingerprint(expected):
        raise ValueError(f"Changed native handoff {name}")
    return expected


def reproduced(base, spec):
    """Only a measured pass may make registered probes inapplicable."""
    trial, _ = trial_inventory(base, spec.dut)
    cases = read_json(base, "measurement.json")["full"]["cases"]
    if any(cases[k]["status"] != "PASS" for k in trial.controls):
        raise ValueError("A registered baseline control failed")
    target = cases[trial.target]
    if target["status"] not in {"PASS", "FAIL"} or target.get("diagnostic") or target["selftest"]:
        raise ValueError("An incomplete or auxiliary target is not a controlled observation")
    return target["status"] == "FAIL"


def verify_round(root, spec, index, number):
    folder = root / f"rounds/{number}"
    base = folder / "base"
    catalog, split = split_claims(root, spec, index, number)
    require_record(folder, "split.json", split)
    require_record(base, "catalog.json", catalog.model_dump())
    panel = panel_result(root, base, spec.dut, number)
    require_record(folder, "panel.json", panel)
    require_record(base, "gaps.json", gaps(panel))
    proof = read_json(base, "supplement.json")
    expected, linked = measured_lines(spec, split, proof)
    if file(base, "measurements.txt").read_bytes() != expected:
        raise ValueError("Changed links to measured nodes")
    reviewed = panel_result(root, base, spec.dut, number, proof=proof, observations=linked)
    require_record(folder, "reassessment.json", reviewed)
    require_record(base, "remaining.json", gaps(reviewed))
    group = assess_inquiry(base, spec.dut, observations=linked)
    require_record(base, "rca_output/summary.json", group)
    facts = read_json(base, "supplement.json")["facts"]
    if index["trial"]:
        require_record(base, "trial-inputs.json", read_json(root, "trial-inputs.json"))
    if spec.probe and "measurement" not in facts:
        raise ValueError("Missing measured intervention baseline")
    if "measurement" in facts:
        require_record(base, "measurement.json", assess_trial(base, spec.dut, index="trial-inputs.json"))
    result = dict(
        number=number, split=split, panel=panel, investigation=facts, reassessment=reviewed, group=group
    )
    if spec.probe:
        if not reproduced(base, spec):
            if any((folder / n).exists() for n in ("proposal", "variants", "challenge", "final")):
                raise ValueError("Unexpected intervention for a target that did not fail")
            result["intervention"] = dict(status="not_reproduced", engineering_approval=False)
        else:
            result["intervention"] = verify_intervention(root, spec, number, split)
    return result


def probe_effects(closure):
    """Compare observations by physical node, independent of candidate label and report aliases."""
    if closure.get("status") == "not_reproduced":
        return {("not_reproduced", "", "")}
    return {
        (node, item["changes"][node], item["disposition"])
        for item in closure["variants"].values()
        for node in closure["feedback"]["by_node"]
    }


def metrics(records):
    """Compare report-level effects and common-source partitions without equating local claim IDs."""
    views = []
    for row in records:
        claims = row["split"]["claims"]
        supported = {
            claims[k]["report"]
            for k, v in row["panel"]["claims"].items()
            if v["disposition"] == "candidate_for_engineering_review"
        }
        groups = {
            tuple(sorted({claims[k]["report"] for k in cluster}))
            for cluster in row["group"]["candidate_groups"]
        }
        reassessed = {
            claims[k]["report"]
            for k, v in row["reassessment"]["claims"].items()
            if v["disposition"] == "candidate_for_engineering_review"
        }
        views.append(
            dict(
                supported_reports=supported,
                reassessed_reports=reassessed,
                report_groups=groups,
                unresolved_reports={claims[k]["report"] for k in row["group"]["unresolved"]},
                investigation_kinds=set(row["investigation"]) - {"packet"},
                **({"probe_effects": probe_effects(row["intervention"])} if "intervention" in row else {}),
            )
        )
    return [
        dict(rounds=[i + 1, j + 1], **{k: overlap(views[i][k], views[j][k]) for k in views[i]})
        for i, j in combinations(range(len(views)), 2)
    ]


def assess_analysis(root, dut, *, count=None):
    spec, index = intake(root, dut)
    require_record(root, "intake.json", index)
    count = rounds(read_json(root, "rounds.json")["count"] if count is None else count)
    require_record(root, "rounds.json", dict(count=count, packet=index["packet"]))
    if {p.name for p in (root / "rounds").iterdir()} != {str(i) for i in range(1, count + 1)}:
        raise ValueError("Incorrect round inventory")
    records = [verify_round(root, spec, index, i) for i in range(1, count + 1)]
    return dict(
        dut=dut,
        packet=index["packet"],
        rounds=records,
        comparisons=metrics(records),
        engineering_approval=False,
    )


class AnalysisChecker(ArtifactChecker):
    """Stage only checked artifacts for the next native stage."""

    def __init__(self, dut, phase="split", number=1, count=1, **kwargs):
        super().__init__(dut, **kwargs)
        self.phase, self.number, self.count = phase, number, rounds(count)
        self._stop_probes = False
        self._registered = False

    def on_init(self):
        if self.phase == "group" and not self._registered:
            self.stage.append_on_complete_callback(self._finish_round)
            self._registered = True
        return super().on_init()

    def _finish_round(self, stage):
        if self._stop_probes:
            requested = {
                f"r{self.number}_{name}" for name in ("predict", "edit", "trial_a", "trial_b", "challenge")
            }
            for step in self.stage_manager.stages:
                if step.name in requested:
                    step.set_skip(True)

    def do_check(self, is_complete=False, **kwargs):
        """Recompute the current stage. Only Complete may create its immutable handoff."""
        try:
            root = Path(self.workspace).resolve()
            phases = {
                "split",
                "review",
                "collect",
                "reassess",
                "group",
                "predict",
                "edit",
                "trial_a",
                "trial_b",
                "challenge",
            }
            if self.phase not in phases or not 1 <= self.number <= self.count:
                raise ValueError("Unregistered phase or round")
            spec, index = intake(root, self.dut_name)
            require_record(root, "intake.json", index)
            folder = root / "rounds" / str(self.number)
            base = folder / "base"
            catalog, split = split_claims(root, spec, index, self.number)
            if self.phase == "split":
                if is_complete:
                    publish(root / "rounds.json", dict(count=self.count, packet=index["packet"]))
                    publish(folder / "split.json", split)
                    stage_collection(root, base, catalog, index)
            else:
                require_record(folder, "split.json", split)
                require_record(base, "catalog.json", catalog.model_dump())
                if index["trial"]:
                    require_record(base, "trial-inputs.json", read_json(root, "trial-inputs.json"))
                if self.phase != "review":
                    original = require_record(
                        folder, "panel.json", panel_result(root, base, spec.dut, self.number)
                    )
                    require_record(base, "gaps.json", gaps(original))
                if self.phase == "review":
                    result = panel_result(root, base, spec.dut, self.number)
                    if is_complete:
                        publish(folder / "panel.json", result)
                        publish(base / "gaps.json", gaps(result))
                elif self.phase == "collect":
                    proof = supplement(base, spec.dut)
                    if spec.probe and "measurement" not in proof["facts"]:
                        raise ValueError(
                            "The requested intervention needs a measured baseline and a WaveInfo cursor"
                        )
                    if is_complete:
                        if "measurement" in proof["facts"]:
                            publish(
                                base / "measurement.json",
                                assess_trial(base, spec.dut, index="trial-inputs.json"),
                            )
                        publish(base / "supplement.json", proof)
                        write_once(base / "measurements.txt", measured_lines(spec, split, proof)[0])
                elif self.phase == "reassess":
                    proof = require_record(base, "supplement.json", supplement(base, spec.dut))
                    expected, linked = measured_lines(spec, split, proof)
                    if file(base, "measurements.txt").read_bytes() != expected:
                        raise ValueError("Invalid measurement handoff")
                    reviewed = panel_result(
                        root, base, spec.dut, self.number, proof=proof, observations=linked
                    )
                    if is_complete:
                        publish(folder / "reassessment.json", reviewed)
                        publish(base / "remaining.json", gaps(reviewed))
                elif self.phase == "group":
                    proof = read_json(base, "supplement.json")
                    expected, linked = measured_lines(spec, split, proof)
                    if file(base, "measurements.txt").read_bytes() != expected:
                        raise ValueError("Changed observation references")
                    reviewed = panel_result(
                        root, base, spec.dut, self.number, proof=proof, observations=linked
                    )
                    require_record(folder, "reassessment.json", reviewed)
                    require_record(base, "remaining.json", gaps(reviewed))
                    if spec.probe:
                        require_record(
                            base, "measurement.json", assess_trial(base, spec.dut, index="trial-inputs.json")
                        )
                        self._stop_probes = not reproduced(base, spec)
                    result = assess_inquiry(base, spec.dut, observations=linked)
                    if is_complete:
                        publish(base / "rca_output/summary.json", result)
                elif not spec.probe or not reproduced(base, spec):
                    raise ValueError("No applicable intervention was registered")
                if (
                    spec.probe
                    and not self._stop_probes
                    and self.phase not in ("review", "collect", "reassess")
                ):
                    intervene(root, spec, self.number, split, self.phase, is_complete)
            final = "challenge" if spec.probe and not self._stop_probes else "group"
            if is_complete and self.phase == final and self.number == self.count:
                publish(root / self.destination, assess_analysis(root, spec.dut, count=self.count))
            return True, dict(phase=self.phase, round=self.number, claims=len(catalog.reports))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return False, dict(
                error_code="RCA_INVALID_HANDOFF",
                error=str(exc)[:320],
                next_action="Check the current contract and retry only the rejected stage.",
            )
