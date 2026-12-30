"""Compute the incremental value of the RTL probe from verified, independent reports."""

from collections import Counter
from .archive import read, require, digest
from .contract import write
from ..validation import fingerprint


def existing_passes(r):
    """A gate that looked only at assertion outcomes and new failures."""
    return all(
        r["original_failure_removed"]
        and not r["stages"][stage]["new_failures"]
        and not r["stages"][stage]["control_regressions"]
        and not r["stages"][stage]["adjudication_required"]
        for stage in ("targeted", "full")
    )


def contributions(report):
    summary = report["summary"]
    require(
        report["probe_only"] is True and report["confirmation_eligible"] is False,
        "Only verified probes can enter this comparison",
    )
    ids = set()
    rows = []
    for row in report["results"]:
        full = row["stages"]["full"]
        require(
            row["id"] not in ids
            and not row["confirmation_eligible"]
            and row["challenge"]["patch_sha256"] == row["patch_sha256"],
            "Unbound result",
        )
        ids.add(row["id"])
        conventional = existing_passes(row)
        final = row["reviewed_outcome"]
        numeric = row["wave_comparison"]
        rows.append(
            dict(
                id=row["id"],
                claim=summary["target"],
                patch=row["patch_sha256"],
                target_recovered=row["original_failure_removed"],
                ordinary_gate=conventional,
                fixed=len(full["fixed_failures"]),
                regressions=len(full["new_failures"]),
                control_regressions=len(full["control_regressions"]),
                moved=sum(x["kind"].startswith("moved") for x in full["first_failure_changes"].values()),
                changed=sum(x["kind"] == "changed" for x in full["first_failure_changes"].values()),
                bad_inputs=len(row["input_changes"]),
                unexpected_output_nodes=len(row["unexplained_output_changes"]),
                other_predictions_match=row["other_predictions_match"],
                sample=row["sample"],
                protected_losses=numeric.get("protected_losses", []),
                mechanism=row["outcome"],
                challenge=row["challenge"]["verdict"],
                reviewed=final,
                mask_survived_gate=conventional and final == "symptom_masked",
                insufficient_survived_gate=conventional and final == "inconclusive",
                limited_support=final == "mechanism_supported",
                independent_acceptance=False,
            )
        )
    require(ids == {"A", "B"}, "Need both candidates")
    scores = [r["trial"]["full"]["cases"] for r in report["results"]]
    same = {k: (v["status"], v["detail"]) for k, v in scores[0].items()} == {
        k: (v["status"], v["detail"]) for k, v in scores[1].items()
    }
    return dict(
        dut=summary["dut"],
        target=summary["target"],
        baseline=summary["full"]["original"],
        members=report["matrix"][summary["target"]]["members"],
        physical_failures=len(report["matrix"]),
        groups=len(report["groups"]),
        indistinguishable_by_cases=same,
        distinct_witness=summary["contrasts"]["internal"],
        distinct_conclusions=len({r["reviewed"] for r in rows}) > 1,
        rows=rows,
        usage=report["cost"]["usage"],
        root_decision=summary["root_decision"],
        repair_status=summary["repair_status"],
    )


def summarize(items):
    require(len({x["dut"] for x in items}) == len(items) and items, "Duplicate or empty DUT list")
    cases = [c for d in items for c in d["rows"]]
    return dict(
        duts=len(items),
        targets=len(items),
        candidates=len(cases),
        recovered=sum(c["target_recovered"] for c in cases),
        ordinary_pass=sum(c["ordinary_gate"] for c in cases),
        masked_after_ordinary_pass=sum(c["mask_survived_gate"] for c in cases),
        inconclusive_after_ordinary_pass=sum(c["insufficient_survived_gate"] for c in cases),
        extra_discrimination=sum(
            d["indistinguishable_by_cases"] and d["distinct_conclusions"] for d in items
        ),
        outcomes=dict(Counter(c["reviewed"] for c in cases)),
        formal_acceptances=0,
    )


def qualify(root, report):
    """Keep case sharing distinct from a registered mechanism-to-group link."""
    scope_file = root / "mechanism-scope.json"
    info = read(scope_file) if scope_file.is_file() else None
    selected = set()
    if info:
        require(
            info["target"] == report["summary"]["target"]
            and info["signal"] == report["summary"]["signal"]
            and info["witness"] == report["summary"]["witness"]
            and info["archive"] == digest(root / "original/archive.json"),
            "Wrong group scope",
        )
        for x in info["groups"]:
            group = report["groups"][x["index"]]
            require(
                fingerprint(group["original"]) == x["original"]
                and x["basis"].strip()
                and x["index"] not in selected,
                "Stale or duplicate group selection",
            )
            require(any(info["target"] in p["nodes"] for p in group["claims"].values()), "No target link")
            selected.add(x["index"])
    scope = []
    for group in report["groups"]:
        linked = any(report["summary"]["target"] in x["nodes"] for x in group["claims"].values())
        level = (
            "not_targeted"
            if not linked
            else "registered_mechanism"
            if group["index"] in selected
            else "same_node_only"
        )
        scope.append(
            dict(
                index=group["index"],
                attribution=level,
                mechanism=group["mechanism_review"] if level == "registered_mechanism" else {},
                prior=group["root_status"],
                alignment=group["alignment"],
                eligible_for_confirmation=False,
            )
        )
    return dict(assignment=info, groups=scope)


def incremental_cost(root, report):
    """Count prior donor sessions once at source, even with a repeated candidate build."""
    ledger = report["cost"]["jobs"]
    attributable = []
    previous = []
    for job in ledger:
        inherited = job["role"] == "original" and (root / "inherit.json").is_file()
        if job["role"].startswith("build_only_"):
            label = job["role"][len("build_only_") :]
            trial = (
                read(root / "baseline.json")
                if label == "original"
                else next(x["trial"] for x in report["results"] if x["id"] == label)
            )
            from pathlib import Path

            source = Path(trial["build"]["upstream"]["job"])
            inherited = not source.resolve().is_relative_to(root.resolve())
        (previous if inherited else attributable).append(job)

    def charge(jobs):
        count = Counter()
        missing = []
        for j in jobs:
            for s in j["sessions"]:
                if s["tokens"]:
                    count.update(s["tokens"])
                else:
                    missing.append(s["id"])
        return dict(
            usage=dict(count),
            elapsed_seconds=sum(j["elapsed_seconds"] for j in jobs),
            jobs=[j["job"] for j in jobs],
            missing=missing,
        )

    return dict(increment=charge(attributable), carried=charge(previous))


def board(roots):
    data = []
    for root in roots:
        doc = read(root / "report.json")
        require(
            fingerprint(read(root / "contract.json")) == doc["contract"]
            and digest(root / "observations.json") == doc["observations_sha256"],
            "Report no longer bound",
        )
        data.append(
            dict(
                contributions(doc),
                report_sha256=digest(root / "report.json"),
                group_scope=qualify(root, doc),
                billing=incremental_cost(root, doc),
            )
        )
    return dict(probes=data, metrics=summarize(data), scope="descriptive_paired_comparison_only")


if __name__ == "__main__":
    from argparse import ArgumentParser
    from pathlib import Path

    p = ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("roots", nargs="+", type=Path)
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    doc = board(args.roots)
    if not args.verify:
        write(args.output, doc)
    require(read(args.output) == doc, "Value report drift")
    print(doc["metrics"])
