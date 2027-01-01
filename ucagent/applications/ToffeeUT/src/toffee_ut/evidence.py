"""Read-only verification of published native runs and measured rising-edge evidence."""

from hashlib import sha256
import json
from pathlib import Path

from .failure_review.replay_and_rebuild import first_failure
from .failure_review.review_workspace import native_binding
from .simulation.build_receipts import (
    native_build_records,
    package_files,
    selected_wrapper,
    validate_package_receipts,
)
from .simulation.pytest_runner import archived_run
from .simulation.run_state import read_run_state
from .simulation.waveform import WaveArgs, _inspect_checked, _selected_waveform, waveform_revision
from .tools.build_toffee_dut import BuildArgs, registered_build_options
from .waveforms.cycles import CycleSampler
from .waveforms.readers import open_capture
from .waveforms.signals import Trace
from .workspace.layout import project_layout
from .workspace.paths import digest, file_revision, local_path


def _hash(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _cases(checked, layout, seed, targets, diagnostic_nodes=()):
    record, cases = checked["record"], checked["cases"]
    selection = {"targets": layout["tests"] if targets is None else targets, "keyword": "", "markers": ""}
    if (
        record["dut"] != layout["dut"]
        or record["full_selection"] is not (targets is None)
        or record["selection"] != selection
        or cases["deselected"]
        or targets is not None
        and set(cases["cases"]) != set(targets)
        or any(type(v) is not int or v != seed for v in (record["seed"], cases["requested_seed"]))
    ):
        raise ValueError("Run does not match the complete requested selection, DUT or seed")
    wrapper = selected_wrapper(layout)
    assets = package_files(layout["root"].parent, layout["root"] / "dut" / layout["dut"])
    builds = native_build_records(checked["manifest"])
    results = {}
    for node, row in cases["cases"].items():
        status = row["status"]
        phases = {p: data["outcome"] for p, data in row["phases"].items()}
        expected = dict(setup="passed", call="passed" if status == "PASS" else "failed", teardown="passed")
        if (
            status not in ("PASS", "FAIL")
            or phases != expected
            or any(data.get("wasxfail") is not None for data in row["phases"].values())
        ):
            raise ValueError(f"Expected a complete functional pass or assertion failure for {node}")
        if row["selftest"]:
            if targets is not None:
                raise ValueError("A self-test cannot contribute DUT evidence")
        elif (
            type(row["declared_native_seed"]) is not int
            or row["declared_native_seed"] != seed
            or not native_binding(
                row["native_duts"],
                builds,
                class_name=wrapper["class"],
                source=wrapper["source"],
                assets=assets,
            )
        ):
            raise ValueError(f"Unverified native instance or seed for {node}")
        failure = row["phases"]["call"].get("failure", "")
        first = first_failure(failure) if status == "FAIL" and isinstance(failure, str) else None
        exception = failure.rstrip().rsplit(":", 1)[-1].strip() if first else ""
        diagnostic = status == "FAIL" and exception != "AssertionError"
        if status == "FAIL" and (
            not first
            or not first[1]
            or (
                diagnostic and (node not in diagnostic_nodes or exception not in {"TimeoutError", "KeyError"})
            )
        ):
            raise ValueError(f"Missing assertion location or first failure for {node}")
        results[node] = dict(
            status=status,
            selftest=row["selftest"],
            first=_hash(first) if first else None,
            location=list(first[1]) if first else None,
            **({"diagnostic": exception} if diagnostic else {}),
        )
    if record["returncode"] != int(any(row["status"] == "FAIL" for row in results.values())):
        raise ValueError("Test outcomes and return code disagree")
    return results


def _survey(samples, inputs, outputs, traces, survey, trace):
    """Preserve raw signatures. Optional qualification only helps diagnose a difference."""
    qualifiers = survey.get("qualifiers", {})
    reset = survey.get("reset")
    if (
        set(qualifiers) - outputs
        or set(qualifiers.values()) - outputs
        or any(k == v or traces[v].signal.width != 1 for k, v in qualifiers.items())
        or reset is not None
        and (reset not in inputs or traces[reset].signal.width != 1)
    ):
        raise ValueError("Select output payloads, single-bit output qualifiers and a single-bit input reset")
    result = {key: trace[key] for key in ("edges", "inputs", "outputs")}

    def qualified(row):
        values = row["values"]
        return {k: values[k] for k in outputs if k not in qualifiers or values[qualifiers[k]] != "0"}

    if qualifiers:
        result["qualified"] = _hash(
            {phase: [[r["time"], qualified(r)] for r in rows] for phase, rows in samples.items()}
        )
    if reset is not None:
        result["outside_reset"] = _hash(
            {
                phase: [
                    [r["time"], {k: r["values"][k] for k in outputs}]
                    for r in rows
                    if r["values"][reset] != "1"
                ]
                for phase, rows in samples.items()
            }
        )
    return result


def _trace(
    workspace,
    project,
    dut,
    checked,
    node,
    scope,
    clock,
    output,
    witness,
    cycle,
    handshake,
    pins,
    edge_signatures,
    *,
    survey=None,
    allow_static=False,
):
    """Use the same decoder and cycle origin as WaveInfo. Require complete digital I/O directions."""
    try:
        relative = _selected_waveform(workspace, project, dut, checked, WaveArgs(test_case_name=node))
    except ValueError as exc:
        run = checked["record"]["run"]
        raise ValueError(
            f"No unique recording in {run}. Rerun that selection with waveforms=true. "
            f"After replacing a full run, repeat the exact targeted run and WaveInfo. Check node {node}"
        ) from exc
    root = local_path(workspace, project)
    path, revision = waveform_revision(root, checked["record"], relative)
    traces, inputs, outputs = {}, set(), set()
    with open_capture(
        path, catalog=False, need_ranges=False, relevant=lambda _: True, revision=revision
    ) as capture:
        first, last, signals, load = capture
        for signal in signals:
            owner, _, name = signal.name.rpartition(".")
            if owner != scope:
                if signal.name.startswith(scope + "."):
                    member = signal.name[len(scope) + 1 :]
                    if member in pins or member == witness:
                        if member in traces:
                            raise ValueError("Ambiguous additional signal")
                        traces[member] = Trace(signal, load(signal.handle, first, last + 1))
                continue
            direction = getattr(signal.handle, "direction", None)
            if direction in (None, "Unknown", "InOut", "Inout"):
                raise ValueError(
                    "This evidence requires a recording with explicit input and output directions"
                )
            if direction == "Input":
                inputs.add(name)
            elif direction == "Output":
                outputs.add(name)
            elif name != witness and name not in pins:
                continue
            if name in traces:
                raise ValueError(f"Ambiguous signal {name}")
            traces[name] = Trace(signal, load(signal.handle, first, last + 1))
        if (
            clock not in inputs
            or output not in outputs
            or witness not in traces
            or witness in inputs | outputs
            or any(traces[name].signal.width != 1 for name in (clock, output, witness))
        ):
            raise ValueError("Select the one-bit input clock, output and distinct internal signal")
        if set(pins) - traces.keys():
            raise ValueError("Missing selected signals in the recorded DUT scope")
        if any(traces[name].signal.width != 1 for name in pins):
            raise ValueError("Each selected pin must be a single bit")
        samples = {}
        for phase in ("pre_edge", "post_edge"):
            samples[phase] = list(CycleSampler(traces, clock, sample_phase=phase).samples())
    rows = samples["post_edge"]
    if (not rows and not allow_static) or (cycle is not None and not 0 <= cycle < len(rows)):
        raise ValueError("Missing selected rising edge")

    def signature(names):
        return _hash(
            {
                phase: [[r["time"], {k: r["values"][k] for k in names}] for r in data]
                for phase, data in samples.items()
            }
        )

    result = dict(
        edges=len(rows),
        inputs=signature(inputs),
        outputs=signature(outputs),
        other_outputs=signature(outputs - {output}),
        response="".join(r["values"][output] for r in rows),
        internal="".join(r["values"][witness] for r in rows),
    )
    if cycle is not None:
        row = rows[cycle]
        result.update(time=row["time"], sample={key: row["values"][key] for key in (output, witness)})
        if pins:
            result["pins"] = {
                pin: {phase: [r["values"][pin] for r in values] for phase, values in samples.items()}
                for pin in pins
            }
        if edge_signatures:
            for field, signals in (("edge_inputs", inputs), ("edge_other_outputs", outputs - {output})):
                result[field] = [
                    _hash(
                        [
                            r["time"],
                            {k: [samples["pre_edge"][i]["values"][k], r["values"][k]] for k in signals},
                        ]
                    )
                    for i, r in enumerate(rows)
                ]
        if handshake is not None:
            valid, ready = handshake
            if (
                valid not in inputs
                or ready not in outputs
                or valid == clock
                or ready == output
                or traces[valid].signal.width != 1
                or traces[ready].signal.width != 1
            ):
                raise ValueError("Handshake requires distinct one-bit valid input and ready output")
            result["handshake"] = {
                key: "".join(r["values"][pin] for r in samples["pre_edge"])
                for key, pin in (("valid", valid), ("ready", ready))
            }
    proof = dict(path=relative, sha256=digest(path))
    if survey is not None:
        proof["signature"] = _survey(samples, inputs, outputs, traces, survey, result)
    if file_revision(path) != revision:
        raise ValueError("Recording changed during verification")
    return result, proof


def _observations(workspace, project, dut, checked, node, time, signals):
    """Replay opt-in WaveInfo observations from immutable sidecars, including observations of passing cases."""
    folder = local_path(workspace, f"{project}/results/observations")
    found = []
    for path in sorted(folder.glob("obs-*.json")):
        if path.is_symlink() or path.resolve() != path:
            raise ValueError("Expected an original WaveInfo receipt")
        row = json.loads(path.read_bytes())
        if (
            not isinstance(row, dict)
            or type(row.get("at_time")) is not int
            or not isinstance(row.get("values"), dict)
            or type(row.get("begin_time")) is not int
            or type(row.get("end_time")) is not int
        ):
            raise ValueError("Malformed WaveInfo receipt")
        if row["run"] != checked["record"]["run"] or row["nodeid"] != node or row["at_time"] != time:
            continue
        if not signals <= row["values"].keys():
            continue
        args = WaveArgs(
            test_case_name=node,
            waveform=row["waveform"],
            signal_groups=row["signal_groups"],
            begin_time=row["begin_time"],
            end_time=row["end_time"],
        )
        if not args.begin_time <= time < args.end_time:
            raise ValueError("Observation cursor is outside the requested interval")
        actual = _inspect_checked(workspace, project, dut, checked, args)
        sample = next(r["values"] for r in reversed(actual["timeline"]) if r["time"] <= time)
        if sample != row["values"]:
            raise ValueError("Recorded WaveInfo observation differs from the original capture")
        found.append(dict(path=path.relative_to(workspace).as_posix(), sha256=digest(path)))
    if not found:
        raise ValueError(
            f"Use WaveInfo with at_time={time} on {node} in {checked['record']['run']} and include {sorted(signals)}"
        )
    return found


def has_native_run(workspace, dut, *, project="ut_project"):
    """Report whether this project has attempted a run. No completion or validity is inferred."""
    root = Path(workspace).resolve(strict=True)
    if not isinstance(project, str) or len(Path(project).parts) != 1 or project in (".", ".."):
        raise ValueError("Select one local project")
    return read_run_state(root, project, dut)["sequence"] > 0


def verify_native_regression(
    workspace,
    dut,
    *,
    recipe,
    seed,
    targets,
    scope,
    clock,
    output,
    witness,
    cycle,
    require_observation=True,
    handshake=None,
    pins=(),
    edge_signatures=False,
    diagnostic_nodes=(),
    survey=None,
    project="ut_project",
):
    """Verify a full run followed by an exact delta against the current build, runtime and recordings.

    The first target is the sampled node. The others are checked over their complete captures.
    Optional (valid, ready) names add their measured pre-edge values to the first target.
    A survey mapping requests signatures for every native case. Optional keys reset and
    qualifiers identify an active-high reset and payload-to-valid pin associations.
    No tool, simulator or agent is started. Only the current project location is accepted.
    """
    root = Path(workspace).resolve(strict=True)
    if (
        not isinstance(targets, list)
        or not targets
        or not all(isinstance(node, str) and node.strip() for node in targets)
        or not all(
            isinstance(name, str) and name.strip() for name in (dut, project, scope, clock, output, witness)
        )
        or len({clock, output, witness}) != 3
        or len(set(targets)) != len(targets)
        or not isinstance(pins, (tuple, list))
        or not all(isinstance(pin, str) and pin and all(pin.split(".")) for pin in pins)
        or len(set(pins)) != len(pins)
        or not isinstance(diagnostic_nodes, (list, tuple))
        or not all(isinstance(n, str) and n for n in diagnostic_nodes)
        or len(set(diagnostic_nodes)) != len(diagnostic_nodes)
        or set(diagnostic_nodes).intersection(targets)
        or (
            survey is not None
            and (
                not isinstance(survey, dict)
                or survey.keys() - {"reset", "qualifiers"}
                or not isinstance(survey.get("qualifiers", {}), dict)
                or not all(
                    isinstance(k, str) and k and isinstance(v, str) and v
                    for k, v in survey.get("qualifiers", {}).items()
                )
                or survey.get("reset") is not None
                and (not isinstance(survey["reset"], str) or not survey["reset"])
            )
        )
        or type(edge_signatures) is not bool
        or type(cycle) is not int
        or cycle < 0
        or type(seed) is not int
        or seed < 0
        or (
            handshake is not None
            and (
                not isinstance(handshake, (tuple, list))
                or len(handshake) != 2
                or not all(isinstance(pin, str) and pin for pin in handshake)
            )
        )
        or type(require_observation) is not bool
        or scope.split(".")[-1] != dut
        or len(Path(project).parts) != 1
    ):
        raise ValueError("Invalid native regression selection")
    try:
        layout = project_layout(root, dut, project)
        args = BuildArgs.model_validate(recipe, strict=True)
        if args.top != dut or not args.source_file or not args.simulator:
            raise ValueError("Use an explicit registered source, simulator and top")
        build = validate_package_receipts(root, layout, expected_options=registered_build_options(None, args))
        if not build["receipts"]:
            raise ValueError("A validated native build receipt is required")
        state = read_run_state(root, project, dut)
        full, delta = state["full"], state["latest"]
        if (
            not full
            or not delta
            or full["status"] != "complete"
            or delta["status"] != "complete"
            or delta["order"] <= full["order"]
            # Earlier deltas for other nodes remain diagnostic. Only the exact latest
            # selection can count, including after a corrected targeted retry.
            or any(state["delta"][f"{seed}:{n}"]["run"] != delta["run"] for n in targets)
        ):
            raise ValueError("Acquire a full RunToffee and then the exact requested targeted run")
        result = dict(build=build["receipts"], seed=seed, waves={})
        for key, entry, selected in (("full", full, None), ("targeted", delta, targets)):
            checked = archived_run(root, project, entry["run"])
            record = checked["record"]
            if record["order"] != entry["order"]:
                raise ValueError("Run order differs from the published index")
            cases = _cases(checked, layout, seed, selected, diagnostic_nodes)
            result[key] = dict(
                run=entry["run"],
                cases=cases,
                recordings={},
                receipt=digest(layout["root"] / entry["run"] / "receipt.json"),
            )
            runtime = _hash(record["runtime"])
            if result.setdefault("runtime", runtime) != runtime:
                raise ValueError("Full and targeted runtime identities differ")
            nodes = list(targets)
            if survey is not None and selected is None:
                nodes.extend(n for n, row in cases.items() if n not in targets and not row["selftest"])
            seen_recordings = set()
            for node in nodes:
                trace, proof = _trace(
                    root,
                    project,
                    dut,
                    checked,
                    node,
                    scope,
                    clock,
                    output,
                    witness,
                    cycle if node == targets[0] else None,
                    handshake,
                    pins if node == targets[0] else (),
                    edge_signatures,
                    survey=survey,
                    allow_static=node not in targets,
                )
                if proof["path"] in seen_recordings:
                    raise ValueError("Different cases must have different recordings")
                seen_recordings.add(proof["path"])
                if node in targets and (
                    cases[node] != result["full"]["cases"][node]
                    or result["waves"].setdefault(node, trace) != trace
                    or (
                        selected is not None
                        and survey is not None
                        and result["full"]["recordings"][node]["signature"] != proof["signature"]
                    )
                ):
                    raise ValueError(f"Full and targeted regression disagree on {node}")
                result[key]["recordings"][node] = proof
        if require_observation:
            result["observations"] = _observations(
                root,
                project,
                dut,
                checked,
                targets[0],
                result["waves"][targets[0]]["time"],
                {f"{scope}.{name}" for name in (clock, output, witness)},
            )
        if state != read_run_state(root, project, dut):
            raise ValueError("Run index changed during verification")
        return result
    except (KeyError, TypeError, AttributeError, IndexError, StopIteration) as exc:
        raise ValueError("Missing or malformed published native evidence") from exc
