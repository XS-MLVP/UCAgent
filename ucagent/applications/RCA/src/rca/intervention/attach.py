"""Attach a reverified experiment to a compatible review without rewriting either."""

import argparse
from pathlib import Path

from .archive import digest, read, require
from .compare import failure_matrix, group_impact
from .contract import prediction, write
from .intake import verify_intake
from ..validation import fingerprint


def same_experiment(inputs, original, runs, before, selection, candidate):
    """Only the two kinds of upstream receipt identifiers may differ."""
    require(inputs == original, "RTL, test, specification or build input drift")
    require(
        runs["original"] == before["full"]["receipt"]
        and runs["replay"]
        and runs["replay"] == before["targeted"]["receipt"],
        "Both native full and targeted baseline receipts must be identical",
    )

    def facts(claim):
        return {k: v for k, v in claim.items() if k not in ("inputs", "original", "replay")}

    require(
        facts(selection) == facts(candidate), "Different target, trigger, witness, controls or first error"
    )


def link(review, experiment, source):
    from .__main__ import main as verify_trial

    data = read(experiment / "report.json")
    jobs = data["jobs"]
    args = [
        str(experiment),
        "verify",
        "--source",
        str(source),
        "--base",
        "before" if (experiment / "inherit.json").exists() else Path(jobs["base"]).name,
        "--predict",
        jobs["predict"],
        "--after-a",
        jobs["trials"]["A"],
        "--after-b",
        jobs["trials"]["B"],
        "--challenge-job",
        jobs["challenge"],
    ]
    if "review_index" in data:
        args.append("--indexed-review")
    for row in data["cost"]["jobs"]:
        if row["role"].startswith("prior_"):
            args.extend(["--prior-job", row["job"]])
    verify_trial(args)
    require(
        data == read(experiment / "report.json") and data["probe_only"] and not data["confirmation_eligible"],
        "Only a verified, non-promoting probe may be linked",
    )
    history = verify_intake(review)
    original = review / "original"
    selection = prediction(original, **read(review / "scope.json"))
    contract = read(experiment / "contract.json")
    before = read(experiment / "baseline.json")
    archive = read(original / "archive.json")
    links = read(review / "links.json")
    same_experiment(
        read(original / "inputs.json"),
        read(experiment / "original/inputs.json"),
        archive["runs"],
        before,
        selection,
        contract["claim"],
    )
    rows = data["results"]
    require(all(not r["confirmation_eligible"] for r in rows), "Cannot promote a linked candidate")
    return dict(
        schema=1,
        scope="retrospective_evidence",
        review=history["review"],
        probe=digest(experiment / "report.json"),
        trial_contract=fingerprint(contract),
        selection=fingerprint(selection),
        summary=data["summary"],
        matrix=failure_matrix(archive, links, rows),
        groups=group_impact(archive, links, rows, target=selection["target"], history=history),
        original_decisions_unchanged=True,
        confirmation_eligible=False,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("review", "experiment", "source", "receipt"):
        p.add_argument(key, type=Path)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    views = [q.resolve(strict=True) for q in (a.review, a.experiment, a.source)]
    target = a.receipt.absolute()
    require(
        target.resolve() == target and not any(target.is_relative_to(q) for q in views),
        "Write the association in a new location outside all original workspaces",
    )
    receipt = link(*views)
    if not a.verify:
        write(target, receipt)
    require(receipt == read(target), "Changed association receipt")


if __name__ == "__main__":
    main()
