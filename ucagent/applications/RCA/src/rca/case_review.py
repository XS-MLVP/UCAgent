"""Apply the RCA pre-edit scope to the current native ToffeeUT CASE APIs."""

import json
from pathlib import Path
import re

from toffee_ut.failure_review import project_followup, publication_records, review_workspace
from toffee_ut.failure_review import replay_and_rebuild as native
from toffee_ut.simulation.build_receipts import identities_match_run, selected_wrapper
from toffee_ut.simulation.pytest_runner import default_targets, runtime_info
from toffee_ut.workspace.layout import project_layout
from toffee_ut.workspace.paths import cached_digest, direct_path, local_path

from .run_records import archived_run, content_id, reference, validation_identity

select_history = publication_records.select_history
_review_root = project_followup._review_root
_control = native._control
_candidate = native._candidate
_files = native._files
_inputs = native._inputs


class UnfinishedExecution(ValueError):
    """No receipt has been committed for the latest authorized attempt."""


def _direct(root, name):
    return direct_path(local_path(root, name))


def _execution(record):
    # The published CASE intentionally omits temporary paths and local logs.
    fields = ("statuses", "failures", "phases", "native_bound", "native_seeds", "seed")
    scope = {k: record[k] for k in fields}
    scope.update(
        run="results/" + Path(record["run"]).name,
        secondary_failures=record.get("secondary_failures", {}),
        lemma_comparisons=record.get("lemma_comparisons", {}),
    )
    if "patch_sha256" in record:
        build = record.get("build_receipt") or record["build"]
        scope.update(
            patch_sha256=record["patch_sha256"],
            build_sha256=build["sha256"],
            baseline_run=record["baseline_run"],
        )
    return dict(record, run_signature=content_id(scope))


def verified_publications(workspace, project, original, row, node):
    """Validate the official replay chain before providing RCA's stable references."""
    pair = publication_records.verified_publications(workspace, project, original, row, node)
    return tuple(
        dict(entry, execution=_execution(entry["execution"]), publication_id=content_id(entry))
        if entry
        else None
        for entry in pair
    )


def publication_id(entry):
    return entry["publication_id"] if "publication_id" in entry else entry["signature"]


def _contract(root):
    return direct_path(Path(root) / ".ucagent/rca-selection.json")


def require_selection(contract, plan, run):
    """Check the allowed trigger/control sets and RTL scope at the pre-edit boundary."""
    cases = run["cases"]["cases"]
    keys = {"triggers", "controls", "root_id", "allowed_rtl", "probe_only"}
    if set(contract) not in (keys, keys | {"replay_binding"}) or type(contract["probe_only"]) is not bool:
        raise ValueError("Malformed RCA pre-edit selection")
    if not contract["root_id"] or not run["record"]["full_selection"]:
        raise ValueError("Use a full baseline and a named root")
    if "replay_binding" in contract and not re.fullmatch("[0-9a-f]{64}", contract["replay_binding"]):
        raise ValueError("Invalid evidence binding")
    for group, allowed in (("controls", cases), ("triggers", cases), ("allowed_rtl", plan["rtl_inputs"])):
        names = contract[group]
        if (
            not isinstance(names, list)
            or not names
            or len(set(names)) != len(names)
            or not set(names) <= set(allowed)
        ):
            raise ValueError(f"Invalid {group} in the pre-edit scope")
    if (
        not set(plan["nodes"]) <= set(contract["triggers"])
        or any(cases[n]["status"] != "PASS" for n in contract["controls"])
        or any(cases[n]["status"] != "FAIL" for n in contract["triggers"])
    ):
        raise ValueError("Mismatched baseline trigger or control")


def prepare_review(
    workspace,
    project,
    dut,
    reports,
    output,
    mode,
    *,
    managed,
    require_build,
    expected,
    preflight,
    validation_contract,
):
    """Freeze the operator selection separately, without writing to the ToffeeUT plan."""
    selectors = {p.parent.name for p in reports}
    if len(selectors) != 1:
        raise ValueError("Select exactly one current CASE")
    selection = select_history(workspace, project, dut, list(selectors))
    ((node, (original, row)),) = selection.items()
    if expected != (reference(original), node, row["report_sha256"]):
        raise ValueError("CASE source changed before preparation")
    result = review_workspace.prepare_review(
        workspace,
        project,
        dut,
        reports,
        output,
        mode,
        managed=managed,
        require_build=require_build,
        expected=(original["run"], node, row["report_sha256"]),
        preflight=preflight,
    )
    if not preflight:
        run = archived_run(workspace, project, original["run"])
        if reference(run["record"]) != expected[0] or original["runtime"] != runtime_info():
            raise ValueError("Inputs changed during preparation")
        plan = project_followup._bound_plan(output, original, row, node, mode)
        require_selection(validation_contract, plan, run)
        record = dict(
            original=expected[0],
            original_junit=run["rca_junit_sha256"],
            plan=content_id(plan),
            contract=dict(validation_contract, suite=run["cases"]["collection"], runtime=original["runtime"]),
        )
        from .review_reporting import seal

        _contract(output).parent.mkdir(exist_ok=True)
        seal(workspace, _contract(output), record)
    return result


def _bound_plan(root, original, row, node, mode):
    plan = project_followup._bound_plan(root, original, row, node, mode)
    if _contract(root).is_file():
        from .review_reporting import read

        workspace = next(p.parent for p in root.parents if p.name == ".ucagent")
        sealed = read(workspace, _contract(root))
        current = archived_run(workspace, plan["project"], plan["original_run"])
        if current.get("rca_junit_sha256") != sealed["original_junit"]:
            raise ValueError("Original JUnit changed after the pre-edit selection")
        if sealed["original"] != reference(original) or sealed["plan"] != content_id(plan):
            raise ValueError("RCA selection differs from the prepared CASE")
        return dict(plan, validation_contract=sealed["contract"])
    return plan


def _baseline(baseline):
    """ToffeeUT reopens the original publication. A model result cannot authorize a fix."""
    if baseline is None:
        # The official verifier will require a fresh reproduction in this private workspace.
        return None
    if not isinstance(baseline, tuple) or len(baseline) != 3:
        raise ValueError("Select a native CASE publication, not a supplied execution summary")
    return baseline


def verify_execution(workspace, action, *, baseline=None):
    starts = sorted(_control(workspace, action).glob("*.json"))
    if starts:
        marker = json.loads(direct_path(starts[-1]).read_bytes())
        name = marker.get("attempt", "")
        if (
            re.fullmatch(re.escape(action) + r"-[a-f0-9]{32}", name)
            and not _direct(workspace, f".ucagent/review-executions/{name}.json").exists()
        ):
            raise UnfinishedExecution("Unfinished native review attempt")
    result = native.verify_execution(workspace, action, baseline=_baseline(baseline))
    return _execution({k: v for k, v in result.items() if k != "ok"})


def execute_review(workspace, action, *, timeout, baseline):
    if baseline is None and action == "fix":
        if not any(_control(workspace, "reproduce").glob("*.json")):
            native.execute_review(workspace, "reproduce", timeout=timeout)
        native.verify_execution(workspace, "reproduce")
    native.execute_review(workspace, action, timeout=timeout, baseline=_baseline(baseline))
    return verify_execution(workspace, action, baseline=baseline)


def _run(work, plan, attempt, expected, timeout, cancelled, progress, *, full=False):
    """Empty target selection requests the official unfiltered full suite."""
    nodes = (
        {}
        if full
        else {k: dict(row, native_bound=bool(row["native_duts"])) for k, row in plan["nodes"].items()}
    )
    return native._run(work, dict(plan, nodes=nodes), attempt, expected, timeout, cancelled, progress)


def _companion_registration(row, identity, bound, project_root, sources):
    """Describe the extra registration, without granting it native DUT credit."""
    entries = row["native_duts"]
    if not bound or len(entries) != 2 or entries.count(identity) != 1:
        raise ValueError("Require one bound native wrapper and at most one helper")
    extra = next(item for item in entries if item != identity)
    return _helper_registration(extra, project_root, sources)


def _helper_registration(extra, project_root, sources):
    """Check a Python fixture's identity against the exact registered source snapshot."""
    if (
        not isinstance(extra, dict)
        or extra.keys() != {"class", "source"}
        or not isinstance(extra["source"], str)
        or not isinstance(extra["class"], str)
    ):
        raise ValueError("Invalid companion DUT registration")
    relative = Path(extra["source"]).relative_to(project_root).as_posix()
    source = _direct(project_root, relative)
    if (
        str(source) != extra["source"]
        or source.suffix != ".py"
        or not source.is_file()
        or cached_digest(source) != sources.get(relative)
    ):
        raise ValueError("Companion source differs from the signed Python input")
    return {"class": extra["class"], "source": relative, "sha256": sources[relative]}


def _inspect(root, work, plan, run, *, full=False, include_roles=False):
    """Revalidate collection, caller identity, registered helpers, fixture phases and JUnit."""
    project = plan["project"]
    checked = archived_run(work, project, run)
    record, cases = checked["record"], checked["cases"]
    layout = project_layout(work, plan["dut"], project)
    targets = default_targets(work / project, layout) if full else list(plan["nodes"])
    if (
        record["schema_version"] != 3
        or record["dut"] != plan["dut"]
        or record["runtime"] != runtime_info()
        or record["selection"] != {"targets": targets, "keyword": "", "markers": ""}
        or record["full_selection"] is not full
        or record["extra_inputs"] != plan["extra_inputs"]
        or record["line_coverage_required"] != plan["line_coverage_required"]
        or record.get("lemma_cards", {}) != plan.get("lemma_cards", {})
        or record["seed"] != plan["seed"]
        or cases["requested_seed"] != record["seed"]
        or cases["rootdir"] != str(work / project)
        or cases["deselected"]
        or cases["cases"].keys() != plan["nodes"].keys()
    ):
        raise ValueError("Run, native role, seed, inputs or suite differ from the frozen plan")
    junit_digest = checked.get("rca_junit_sha256")
    if not junit_digest:
        raise ValueError("Missing native JUnit attachment")
    statuses, failures, phases, bound, seeds, helpers, selftests = {}, {}, {}, {}, {}, {}, {}
    for node, row in cases["cases"].items():
        if row["selftest"] is not plan["nodes"][node]["selftest"]:
            raise ValueError(f"Changed role for {node}")
        statuses[node] = row["status"]
        phases[node] = {p: v["outcome"] for p, v in row["phases"].items()}
        failures[node] = next(
            (
                row["phases"][p]["failure"]
                for p in ("setup", "call", "teardown")
                if row["phases"].get(p, {}).get("outcome") == "failed"
            ),
            "",
        )
        seeds[node] = row.get("declared_native_seed")
        devices = row["native_duts"]
        others = [v for v in devices if v.get("class") == "MockDUT"]
        actual = [v for v in devices if v not in others]
        real = bool(actual and identities_match_run(actual, checked, selected_wrapper(layout)))
        bound[node] = real and not others
        if others:
            if not (full or include_roles) or len(others) != 1 or (row["selftest"] and actual):
                raise ValueError(f"Unexpected helper for {node}")
            if row["selftest"]:
                selftests[node] = _helper_registration(others[0], layout["root"], record["source_after"])
            else:
                helpers[node] = _companion_registration(
                    row, actual[0] if len(actual) == 1 else None, real, layout["root"], record["source_after"]
                )
        if actual and not real:
            raise ValueError(f"Unregistered DUT for {node}")
    if all(v in {"PASS", "FAIL"} for v in statuses.values()) and record["returncode"] != int(
        "FAIL" in statuses.values()
    ):
        raise ValueError("Unexpected native return code")
    return dict(
        run=(work / project / run).relative_to(root).as_posix(),
        statuses=statuses,
        failures=failures,
        phases=phases,
        native_bound=bound,
        native_seeds=seeds,
        native_helpers=helpers,
        selftest_helpers=selftests,
        seed=record["seed"],
        run_signature=validation_identity(checked),
        junit_sha256=junit_digest,
    ), record["source_after"]


def first_failure(text):
    """Identify pytest's first exception block without absolute traceback paths."""
    extracted = re.search(r"(?m)^E[ \t]+\S[^\n]*(?:\nE[ \t]+[^\n]*)*", text)
    lines = (
        [line[1:].strip() for line in extracted[0].splitlines()] if extracted else text.strip().splitlines()
    )
    # Python object identities vary per process. Keep actual DUT hex values and signal addresses.
    lines = [re.sub(r"(\bat )0x[0-9a-fA-F]+>", r"\1<address>>", line) for line in lines]
    if not lines or lines == ["AssertionError"]:
        return ()
    position = re.search(r"(?m)^([^\n]+\.py):(\d+): [A-Za-z_][\w.]*[ \t]*$", text)
    location = position[1].strip() if position else ""
    if Path(location).is_absolute() and "/tests/" in location:
        location = "tests/" + location.rsplit("/tests/", 1)[1]
    context = re.findall(
        r"(?i)\b(cycle|stimulus|phase|seed|vector|sample|expected|observed|actual)\s*[:=]\s*([^\s,;]+)", text
    )
    return (tuple(lines), (location, position[2]) if position else None, tuple(context))
