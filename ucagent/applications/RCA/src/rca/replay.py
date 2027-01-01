"""Recheck public RCA artifacts without running agents, simulators or provider commands."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from .ledger import audit
from .analysis import assess_analysis
from .group import assess_group
from .extract import assess_extract
from .trial import assess_trial
from .proposal import assess_proposal
from .challenge import assess_challenge
from .inquiry import assess_inquiry
from .history import history
from .review import _unique, file, publish
from .series import replay_review


VERIFIERS = {
    "audit": audit,
    "analyze": assess_analysis,
    "investigate": assess_inquiry,
    "challenge": assess_challenge,
    "propose": assess_proposal,
    "trial": assess_trial,
    "extract": assess_extract,
    "group": assess_group,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--kind", choices=["review", "history", *VERIFIERS], default="review")
    parser.add_argument("--rounds", choices=[1, 3], type=int)
    parser.add_argument("--expect", help="Pin an independently retained summary SHA256")
    parser.add_argument("--output", type=Path, help="New receipt outside the reviewed workspace")
    args = parser.parse_args()
    root = args.workspace.resolve(strict=True)
    summary = root if args.kind == "history" else file(root, "rca_output/summary.json")
    version = sha256(summary.read_bytes()).hexdigest()
    if args.expect is not None and args.expect != version:
        parser.error("Summary digest differs from the external reference")
    if args.kind == "history":
        if not args.expect:
            parser.error(
                "Historical statistics require --expect with an independently retained export SHA256"
            )
        result = history(root, args.expect, args.rounds)
    elif args.kind in VERIFIERS:
        if args.rounds is not None and args.kind != "analyze":
            parser.error("Only review, analyze and history support --rounds")
        stored = json.loads(summary.read_bytes(), object_pairs_hook=_unique)
        if args.kind == "audit":
            if not args.expect:
                parser.error("Supply the independently retained --expect digest of the audit summary")
            result = audit(root, stored["dut"], expected=stored["manifest"])
        elif args.kind == "analyze":
            result = assess_analysis(root, stored["dut"], count=args.rounds)
        else:
            result = VERIFIERS[args.kind](root, stored["dut"])
        if json.dumps(result, sort_keys=True, allow_nan=False) != json.dumps(
            stored, sort_keys=True, allow_nan=False
        ):
            raise ValueError("Published result differs from the evidence")
    else:
        result = replay_review(root, expected_rounds=args.rounds)
    if sha256(summary.read_bytes()).hexdigest() != version:
        parser.error("Summary changed during replay")
    receipt = dict(artifact=version, result=result, externally_pinned=args.expect is not None)
    if args.output:
        dest = args.output.absolute()
        if dest.resolve().is_relative_to(root):
            parser.error("Use an independent output directory")
        publish(dest, receipt)
    print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
