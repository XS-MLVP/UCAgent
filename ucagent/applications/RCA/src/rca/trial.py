"""Stage a selected testbench and verify artifacts produced through official UCAgent tools."""

from hashlib import file_digest, sha256
import json
from pathlib import Path
from typing import Literal

from pydantic import Field

from ucagent.core.plugins import load_plugin

from .review import Record, _unique, file, publish, read
from .temporal import Protocol, Survey
from .tasks import ArtifactChecker


class Trial(Record):
    dut: str = Field(pattern=r"^[A-Za-z_][A-Za-z_0-9]*$")
    question: str
    files: list[str] = Field(min_length=1)
    source: str
    dependencies: list[str]
    headers: list[str] = Field(default_factory=list)
    seed: int = Field(ge=0)
    simulator: Literal["verilator", "vcs"] = "verilator"
    jobs: int = Field(default=1, ge=1, le=32)
    target: str
    controls: list[str] = Field(min_length=1)
    related: list[str]
    scope: str
    clock: str
    cycle: int = Field(ge=0)
    signal: str
    witness: str
    cursor: int | None = Field(default=None, ge=0)

    protocol: Protocol | None = None
    survey: Survey | None = None
    stimulus: list[str] = Field(default_factory=list)

    @property
    def targets(self):
        others = [] if self.protocol and self.protocol.focused else self.related
        return [self.target, *others, *self.controls]

    @property
    def qualifier(self):
        return self.survey.qualifiers.get(self.signal) if self.survey else None

    def window(self):
        if not self.stimulus or self.cursor is None:
            return None

        def qualify(names):
            return [self.scope + "." + n for n in names]

        return dict(
            targets=self.targets,
            query=dict(
                test_case_name=self.target,
                begin_time=max(0, self.cursor - 4),
                end_time=self.cursor + 1,
                at_time=self.cursor,
                signal_groups=dict(
                    clocks=qualify([self.clock]),
                    inputs=qualify(self.stimulus),
                    outputs=qualify([self.signal, self.qualifier] if self.qualifier else [self.signal]),
                    internal=qualify([self.witness]),
                ),
            ),
        )

    def recipe(self):
        return dict(
            source_file=self.source,
            top=self.dut,
            simulator=self.simulator,
            filelist=self.dependencies,
            jobs=self.jobs,
        )


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def inventory(root, dut):
    trial, spec = read(root, "trial.json", Trial)
    registered = [trial.target, *trial.related, *trial.controls]
    if (
        trial.dut != dut
        or len(set(registered)) != len(registered)
        or len(set(trial.stimulus)) != len(trial.stimulus)
        or len({trial.clock, trial.signal, trial.witness}) != 3
        or trial.scope.split(".")[-1] != dut
        or any(
            "::" not in node or node.startswith(("/", "-")) or ".." in Path(node).parts for node in registered
        )
    ):
        raise ValueError("Use distinct exact node IDs and signals from the selected DUT")
    hdl = [trial.source, *trial.dependencies]
    if trial.qualifier in (trial.signal, trial.witness, trial.clock):
        raise ValueError("Register a separate output bit as the payload qualifier")
    if trial.protocol:
        allowed = {trial.signal, trial.witness, *trial.protocol.additional_pins}
        if set(trial.protocol.pins()) - allowed:
            raise ValueError("Register every extra protected signal in additional_pins")
        if any(
            x.signal == trial.signal and x.cycle == trial.cycle and x.phase == "post_edge"
            for x in trial.protocol.protected
        ):
            raise ValueError("The target cannot be frozen to its old value")
    if (
        len(set(trial.files)) != len(trial.files)
        or len(set(hdl)) != len(hdl)
        or not set(hdl) <= set(trial.files)
        or not set(trial.headers) <= set(trial.files)
        or len(set(trial.headers)) != len(trial.headers)
        or not {"ut_project/workspace.json", "specification.md"} <= set(trial.files)
    ):
        raise ValueError("List the selected RTL, testbench and specification exactly once")
    hashes = {"trial.json": spec}
    for name in trial.files:
        p = Path(name)
        if (
            p.as_posix() != name
            or not p.parts
            or any(seg.startswith(".") or seg == "__pycache__" for seg in p.parts)
            or any(c in name for c in "*?[]\\\r\n\x00")
        ):
            raise ValueError("List exact regular project files")
        if name in trial.headers:
            allowed = p.parts[0] == dut + "_RTL" and p.suffix in (".svh", ".vh")
        elif name in hdl:
            allowed = p.parts[0] == dut + "_RTL" and p.suffix in (".v", ".sv")
        else:
            allowed = (
                name
                in {
                    "specification.md",
                    "ut_project/workspace.json",
                    "ut_project/conftest.py",
                    "ut_project/pytest.ini",
                    "ut_project/toffee.toml",
                }
                or p.parts[:2] in (("ut_project", "tests"), ("ut_project", "env"), ("ut_project", "docs"))
                and p.suffix in (".md", ".py", ".txt", ".yaml", ".json", ".csv")
            )
        if not allowed:
            raise ValueError("Do not import previous results, binaries or unrelated project files")
        hashes[name] = digest(file(root, name))
    if hashes["specification.md"] in {hashes[name] for name in hdl}:
        raise ValueError("An RTL file cannot supply its own design obligation")
    return trial, hashes


def staged_inventory(root, dut, *, inquiry=False):
    """Reject extra editable inputs, including an unregistered fixture outside the original file list."""
    trial, hashes = inventory(root, dut)
    expected = set(trial.files)
    expected.remove("specification.md")
    stack = [root / (dut + "_RTL"), root / "ut_project"]
    actual = set()
    while stack:
        path = stack.pop()
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            raise ValueError("Unexpected link in the registered source tree")
        if inquiry and name in ("ut_project/evidence", "ut_project/logs"):
            continue
        if name in ("ut_project/dut", "ut_project/results"):
            continue
        if path.is_dir():
            stack.extend(path.iterdir())
        else:
            actual.add(name)
    if actual != expected:
        raise ValueError("Unregistered or missing files in the staged RTL or testbench")
    return trial, hashes


def prepare_trial(ctx, *, index="packet.json"):
    trial, hashes = inventory(ctx.source, ctx.dut_name)
    for name in (
        "trial.json",
        index,
        "rca_output",
        trial.dut + "_RTL",
        "ut_project",
        "specification.md",
    ):
        path = ctx.workspace / name
        if path.is_symlink() or path.exists() and (not path.is_dir() or any(path.iterdir())):
            raise ValueError("Select a fresh trial workspace")
    for name in hashes:
        if not ctx.includes(ctx.source / name):
            raise ValueError("Include every registered source")
        ctx.copy(ctx.source / name, ctx.workspace / name)
    for name in ("dut", "results", "env"):
        (ctx.workspace / "ut_project" / name).mkdir(exist_ok=True)
    if staged_inventory(ctx.workspace, trial.dut)[1] != hashes:
        raise ValueError("Trial inputs changed during preparation")
    publish(ctx.workspace / index, hashes)
    if trial.window():
        publish(ctx.workspace / "window.json", trial.window())


def configure_trial(cfg, context):
    if context["OUT"] != "ut_project":
        raise ValueError("Use a fresh ut_project output")
    root = Path(context["WORKSPACE"]).resolve()
    trial, _ = staged_inventory(root, context["DUT"])
    cfg.un_freeze()
    try:
        for key, value in dict(
            ut_native_build_recipe=trial.recipe(),
            ut_run_seed=trial.seed,
            ut_target_nodes=trial.targets,
            ut_preserve_runs=True,
            ut_record_observations=True,
            ut_require_waveforms=True,
        ).items():
            key = f"runtime_options.{key}"
            configured = cfg.get_value(key, None)
            if hasattr(configured, "as_dict"):
                configured = configured.as_dict()
            if configured is not None and json.dumps(configured, sort_keys=True) != json.dumps(
                value, sort_keys=True
            ):
                raise ValueError(f"Conflicting registered setting {key}")
            cfg.set_value(key, value)
    finally:
        cfg.freeze()
    return {}


def assess_trial(root, dut, *, index="packet.json", handshake=None):
    try:
        load_plugin("toffee-ut")
        from toffee_ut import verify_native_regression
    except ImportError as exc:
        raise ValueError("Enable a compatible --app toffee-ut with its waveform reader") from exc
    trial, hashes = staged_inventory(root, dut, inquiry=index == "trial-inputs.json")
    if json.loads(file(root, index).read_bytes(), object_pairs_hook=_unique) != hashes:
        raise ValueError("Trial inputs differ from the staged packet")
    pins = set(trial.protocol.pins()) if trial.protocol else set()
    if trial.qualifier:
        if handshake:
            raise ValueError("A payload cannot also be the handshake response-valid indicator")
        pins.add(trial.qualifier)
    result = verify_native_regression(
        root,
        dut,
        recipe=trial.recipe(),
        seed=trial.seed,
        targets=trial.targets,
        diagnostic_nodes=trial.related if trial.protocol and trial.protocol.focused else (),
        pins=sorted(pins),
        edge_signatures=bool(trial.protocol and trial.protocol.allow_extension),
        survey=trial.survey.model_dump() if trial.survey is not None else None,
        scope=trial.scope,
        clock=trial.clock,
        output=trial.signal,
        witness=trial.witness,
        cycle=trial.cycle,
        handshake=handshake,
    )
    if not set(trial.related) <= result["full"]["cases"].keys():
        raise ValueError("A related node was missing from the full regression")
    if (
        trial.window()
        and json.loads(file(root, "window.json").read_bytes(), object_pairs_hook=_unique) != trial.window()
    ):
        raise ValueError("Changed waveform request")
    if trial.cursor is not None and result["waves"][trial.target]["time"] != trial.cursor:
        raise ValueError("Registered cursor does not match the measured rising edge")
    if staged_inventory(root, dut, inquiry=index == "trial-inputs.json")[1] != hashes:
        raise ValueError("Trial inputs changed during verification")
    return dict(
        dut=dut,
        packet=sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(),
        scope="measured_run_only",
        **result,
    )


class TrialChecker(ArtifactChecker):
    """Accept recorded failures as observations, never as a bug classification."""

    assess = staticmethod(assess_trial)

    def preview(self, result):
        """Keep large run inventories in the public artifact, outside the model context."""
        from collections import Counter

        return {
            name: dict(
                run=result[name]["run"],
                counts=dict(Counter(row["status"] for row in result[name]["cases"].values())),
            )
            for name in ("full", "targeted")
        }
