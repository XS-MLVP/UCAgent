"""Read-only pre-registration for two isolated lanes, independent of UCAgent scheduling."""

from .archive import digest, read, require
from .contract import inventory, write
from .termination import accepted


def overlap_registration(root, base, predict, started):
    require(base != predict and type(started) is int, "Overlapping jobs or missing timestamp")
    for name in (base, predict):
        folder = root / name
        require(folder.resolve() == folder and not folder.is_symlink(), "Job alias")
        files = inventory(folder / "prepared")
        require(
            files == read(folder / "input.json")
            and {k: v for k, v in files.items() if k != "claim.json"} == read(root / "original/inputs.json"),
            "Only a frozen original may be used for parallel prediction",
        )
    return dict(
        base=base,
        prediction=predict,
        registered=started,
        limit=2,
        scope=digest(root / "scope.json"),
        original=digest(root / "original/source.json"),
        before_inputs=digest(root / base / "input.json"),
        prediction_inputs=digest(root / predict / "input.json"),
        before_options=digest(root / base / "options.json"),
        policy="immutable_sources_only_wait_for_both_before_edits",
    )


def reserve(root, base, predict):
    from time import time

    require(
        not (root / predict / "start").exists()
        and not (root / "contract.json").exists()
        and not (root / "inherit.json").exists(),
        "Register before the prediction starts",
    )
    write(root / "parallel.json", overlap_registration(root, base, predict, int(time())))


def audit_overlap(root, base, predict, before, plan):
    marker = root / "parallel.json"
    if not marker.exists():
        require(before["end"] <= plan["start"], "Prediction predates the reproduced baseline")
        return {}
    info = read(marker)
    require(
        info == overlap_registration(root, base, predict, info["registered"])
        and info["registered"] <= plan["start"]
        and before["session"] != plan["session"]
        and accepted(root / base, before)
        and accepted(root / predict, plan),
        "Missing, late or mismatched parallel registration",
    )
    return {"parallel": info}
