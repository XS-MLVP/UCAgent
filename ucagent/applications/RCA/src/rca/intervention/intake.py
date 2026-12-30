"""Bind a completed native review and its schema 3 DUT source to a new probe."""

import argparse
from pathlib import Path
import json
import shutil

from ..campaign import registered
from ..increments import export
from ..claim_review.wave_context import decode_wave_context
from ..review_audit import summarize
from ..validation import fingerprint
from .archive import read, digest, require, inventory
from .contract import write, prediction
from .native import capture


def replay_source(source, original, dut, replay=None):
    """Check the full unmodified run and any supplied targeted repetition before using a trace."""
    from toffee_ut.simulation.pytest_runner import archived_run
    from toffee_ut.simulation.build_receipts import identities_match_run, selected_wrapper
    from toffee_ut.workspace.layout import project_layout
    from rca.case_review import first_failure

    require(original and original.get("run"), "A native full run is required to start a DUT intervention")
    full = archived_run(source, "ut_project", original["run"])
    rec = full["record"]
    require(
        rec["schema_version"] == 3
        and rec["full_selection"]
        and rec["dut"] == dut
        and rec["seed"] == original["seed"]
        and digest(source / "ut_project" / rec["run"] / "receipt.json") == original["receipt"],
        "Original run, seed or DUT differs from the reviewed source",
    )
    suite = full["cases"]["cases"]
    wrapper = selected_wrapper(project_layout(source, dut))
    cases = {node: v["status"] for node, v in suite.items()}
    require(
        set(cases.values()) <= {"PASS", "FAIL"} and "FAIL" in cases.values(),
        "A native probe needs a completed baseline with at least one failure",
    )
    failures = {n for n, v in cases.items() if v == "FAIL"}
    runs = {"full": full}
    repeat_hash = None
    if replay is not None:
        result = archived_run(source, "ut_project", replay)
        other = result["record"]
        require(
            replay != rec["run"]
            and not other["full_selection"]
            and all(other[k] == rec[k] for k in ("dut", "seed", "runtime", "extra_inputs", "source_after"))
            and failures <= result["cases"]["cases"].keys() <= suite.keys()
            and not other["selection"]["keyword"]
            and not other["selection"]["markers"],
            "Repetition must cover every failed node on the same build",
        )
        runs["replay"] = result
        repeat_hash = digest(source / "ut_project" / replay / "receipt.json")
    rows, signals = {}, {}
    for n in sorted(failures):
        rows[n] = {}
        for phase, run in runs.items():
            row = run["cases"]["cases"][n]
            phases = row["phases"]
            require(
                row["status"] == "FAIL"
                and not row["selftest"]
                and phases["setup"]["outcome"] == phases["teardown"]["outcome"] == "passed"
                and phases["call"]["outcome"] == "failed"
                and row["declared_native_seed"] == rec["seed"]
                and len(row["native_duts"]) == 1
                and identities_match_run(row["native_duts"], run, wrapper),
                f"Native failure identity or fixtures changed: {n}",
            )
            first = first_failure(phases["call"]["failure"])
            require(first, "An assertion with a comparable first failure is required")
            _, ctx = capture(source, dut, run, n)
            rows[n][phase] = dict(
                first=json.loads(json.dumps(first)),
                status="FAIL",
                trace=fingerprint(decode_wave_context(ctx)["rows"]),
            )
            signals[n] = ctx
        if replay is not None:
            require(rows[n]["full"] == rows[n]["replay"], "First failure or settled trace changed")
            rows[n]["same"] = True
    return (
        dict(
            dut=dut,
            seed=rec["seed"],
            suite=cases,
            rows=rows,
            original=original["receipt"],
            replay=repeat_hash,
            runtime=rec["runtime"],
            kind="native_schema_3",
        ),
        signals,
    )


def project_review(review, task):
    """Keep section identity, every submitted vote, source reference and unresolved group."""
    parts = review["parts"]
    links, items, investigations = {}, [], {}
    catalog = []
    for k, v in sorted(parts.items()):
        record = dict(
            item=k, section=k, claim=v["claim"], nodes=v["nodes"], condition=v["condition"], refs=v["refs"]
        )
        catalog.append(record)
        links[k + "-1"] = dict(record, packet=fingerprint(record), index=0, signals=[])
        items.append(
            dict(item=k, parts=[dict(votes=review["votes"][k], valid=sum(review["votes"][k].values()))])
        )
    results = {name: read(task / f"rca_output/{name}.json") for name in ("investigate", "counter", "merge")}
    for k, v in results["investigate"]["parts"].items():
        investigations[k] = dict(parts=[v])
    roots, alignment = [], {}
    for i, g in enumerate(review["groups"]):
        group = dict(g, members=[k + "-1" for k in g["members"]])
        roots.append(group)
        perspectives = []
        for who in ("counter", "merge"):
            for candidate in results[who]["groups"]:
                if set(candidate["members"]) == set(g["members"]):
                    perspectives.append(dict(role=who, value=candidate))
        alignment[f"group_{i}"] = dict(status=g["status"], reviews=perspectives)
    return (
        catalog,
        links,
        dict(roots=roots, panel=dict(items=items), investigation=investigations, alignment=alignment),
    )


def source_inputs(prepared, dut):
    """Exclude review outputs, credentials and compiled DUTs. Every candidate starts from identical sources."""
    return {
        name: sha
        for name, sha in inventory(prepared).items()
        if name.startswith(dut + "_RTL/")
        or name == "specification.md"
        or name.startswith("ut_project/")
        and not name.startswith(("ut_project/dut/", "ut_project/results/"))
        or name == "ut_project/results/input_inventory.json"
    }


def material(request):
    campaign, source = Path(request["campaign"]), Path(request["source"])
    require(
        campaign.resolve(strict=True) == campaign and source.resolve(strict=True) == source,
        "Use the registered source and campaign paths",
    )
    plan = registered(campaign)
    report = summarize(campaign, plan)
    report["increments"] = {k: export(campaign / k, verify=True) for k in plan.keys}
    require(report == read(campaign / "review.json"), "Cannot advance an unverified review")
    key = request["key"]
    require(key in plan.keys, "Unknown round or DUT")
    job = campaign / key
    (task,) = (job / "work").glob("task-*@*")
    item = report["runs"][key]
    dut = key.split("/")[-1]
    runs, signals = replay_source(source, item["baseline"], dut, request["replay"])
    catalog, claims, archive = project_review(item, task)
    original = job / "prepared"
    files = source_inputs(original, dut)
    require(
        all(digest(source / k) == v for k, v in files.items()),
        "Reviewed project and original run inputs differ",
    )
    archive.update(inputs=files, runs=runs, sessions=1 + len(item["stages"]))
    origin = dict(
        kind="native_review",
        inputs=files,
        split=item["stages"]["split"]["sha256"],
        plan=plan.digest,
        report=digest(campaign / "review.json"),
        intake=fingerprint(request),
    )
    return (
        original,
        dict(archive=archive, signals=signals, source=origin, catalog=catalog, inputs=files),
        claims,
    )


def metadata(root, data, claims):
    orig = root / "original"
    history = dict(
        schema=1,
        kind="native_review",
        probes={},
        review=data["source"]["report"],
        groups=len(data["archive"]["roots"]),
        sessions=data["archive"]["sessions"],
        artifacts={n + ".json": digest(orig / (n + ".json")) for n in data},
    )
    links = dict(
        members=claims,
        split=data["source"]["split"],
        catalog=digest(orig / "catalog.json"),
        sessions=history["sessions"],
    )
    return history, links


def verify_intake(root):
    request = read(root / "intake.json")
    _, data, claims = material(request)
    orig = root / "original"
    require(
        inventory(orig / "inputs") == data["inputs"]
        and all(read(orig / (k + ".json")) == v for k, v in data.items()),
        "Native archive projection changed",
    )
    history, links = metadata(root, data, claims)
    require(
        history == read(root / "history.json")
        and links == read(root / "links.json")
        and read(root / "scope.json") == request["scope"],
        "Changed review selection or node mapping",
    )
    return history


def prepare(campaign, source, root, scope, *, round_number=1, replay=None):
    plan = registered(campaign)
    require(
        type(round_number) is int and str(round_number) in plan.labels and len(plan.units) == 1,
        "Select one registered round",
    )
    require(
        not root.exists()
        and root.resolve() == root
        and not root.is_relative_to(campaign)
        and not root.is_relative_to(source),
        "Use a new independent intervention directory",
    )
    request = dict(
        campaign=str(campaign),
        source=str(source),
        scope=scope,
        replay=replay,
        key=f"{round_number}/{plan.units[0]}",
    )
    prepared, data, claims = material(request)
    require(
        scope["target"] in data["archive"]["runs"]["rows"]
        and any(scope["target"] in v["nodes"] for v in claims.values()),
        "Target must be a reviewed physical failure",
    )
    orig = root / "original"
    for name in data["inputs"]:
        dst = orig / "inputs" / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(prepared / name, dst)
    for folder in ("env", "dut"):
        (orig / "inputs/ut_project" / folder).mkdir(parents=True, exist_ok=True)
    for key, value in data.items():
        write(orig / (key + ".json"), value)
    prediction(orig, **scope)
    history, links = metadata(root, data, claims)
    for name, entry in (("history", history), ("links", links), ("scope", scope), ("intake", request)):
        write(root / (name + ".json"), entry)
    verify_intake(root)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("campaign", "source", "root", "scope"):
        p.add_argument(name, type=Path)
    p.add_argument("--round", type=int, default=1)
    p.add_argument("--replay")
    a = p.parse_args()
    prepare(
        a.campaign.absolute(),
        a.source.absolute(),
        a.root.absolute(),
        read(a.scope),
        round_number=a.round,
        replay=a.replay,
    )
