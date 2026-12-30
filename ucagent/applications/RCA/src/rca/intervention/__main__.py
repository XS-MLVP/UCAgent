"""Stage and verify separate native tasks. All destinations are create-only."""

import argparse
import shutil
from hashlib import sha256
from pathlib import Path

from .archive import digest, read, require
from .compare import adjudicate, failure_matrix, group_impact, observation
from .contract import freeze, inventory, patch, prediction, registered_assignment, write
from .inherited import checked_history, member_links, verify_history
from .native import artifact, trial
from .signals import registered_selection
from .survey import compare_waves, full_waves
from .reuse import build_environment
from .reporting import accounting, summary, markdown
from .parallel import reserve,audit_overlap
from ..validation import fingerprint


def prepare(job, inputs, claim, *, edit=False, reuse=None):
    dest = job / "prepared"
    shutil.copytree(inputs, dest)
    if edit:
        dut = claim["dut"]
        (dest / "candidate").mkdir()
        shutil.copyfile(dest / f"{dut}_RTL/{dut}.sv", dest / f"candidate/{dut}.sv")
    write(dest / "claim.json", claim)
    if reuse:
        from .reuse import adopt

        donor, recipe = reuse
        adopt(job, donor, inputs, recipe)
    write(job / "input.json", inventory(dest))


def prepare_trial(job, inputs, claim, donor=None, build_timeout=None):
    dut = claim["dut"]
    selection = registered_selection(claim)
    top = f"{dut}_RTL/{dut}.sv"
    files = sorted(
        k for k in inventory(inputs) if k.startswith(dut + "_RTL/") and k.endswith((".sv", ".v")) and k != top
    )
    recipe = dict(source_file=top, top=dut, filelist=files, simulator="verilator", jobs=1)
    if donor and build_timeout is None:
        build_timeout = read(donor / "options.json")["ut_native_build_recipe"].get("build_timeout")
    if build_timeout is not None:
        require(type(build_timeout) is int and 1 <= build_timeout <= 14400, "Invalid build budget")
        recipe["build_timeout"] = build_timeout
    prepare(job, inputs, selection, reuse=(donor, recipe) if donor else None)
    write(job / "options.json", dict(ut_run_seed=claim["seed"], ut_native_build_recipe=recipe))


def cross_round_match(first, current, old_signals, new_signals):
    """Distinct FST files may encode identical observations. Only the signed archive ID may differ."""
    from ..claim_review.wave_context import decode_wave_context
    from copy import deepcopy

    expected = deepcopy(first)
    require(expected["historical"].keys() == old_signals.keys() == new_signals.keys(), "Trigger drift")
    for node, old in old_signals.items():
        new = new_signals[node]
        require(
            expected["historical"][node]["historical"] == old["wave_sha256"]
            and all(old[k] == new[k] for k in ("scope", "clock", "times", "widths", "directions"))
            and decode_wave_context(old)["rows"] == decode_wave_context(new)["rows"],
            "Historical observations changed across rounds",
        )
        expected["historical"][node]["historical"] = new["wave_sha256"]
    require(expected == current, "Upstream baseline mismatch")


def inherit(root, donor, predict):
    """Register an in-place read of a compatible native baseline, never a model's decisions."""
    orig = root / "original"
    require(
        donor.is_absolute()
        and donor.resolve(strict=True) == donor
        and not donor.is_relative_to(root)
        and not root.is_relative_to(donor),
        "Select a separate absolute upstream job",
    )
    claim = read(root / predict / "prepared/claim.json")
    clean = trial(donor, orig, orig / "inputs", claim)
    frozen = read(donor.parent / "baseline.json")
    cross_round_match(
        frozen, clean, read(donor.parent / "original/signals.json"), read(orig / "signals.json")
    )
    write(
        root / "inherit.json",
        dict(
            job=str(donor),
            baseline=fingerprint(clean),
            donor_baseline=fingerprint(frozen),
            source=digest(orig / "source.json"),
            probe_only=True,
        ),
    )


def base_job(root, base):
    link = root / "inherit.json"
    if not link.exists():
        return root / base
    ref = read(link)
    job = Path(ref["job"])
    require(
        base == "before"
        and not (root / base).exists()
        and job.is_absolute()
        and job.resolve(strict=True) == job
        and not job.is_relative_to(root)
        and ref["probe_only"] is True
        and digest(root / "original/source.json") == ref["source"]
        and fingerprint(read(job.parent / "baseline.json")) == ref.get("donor_baseline", ref["baseline"]),
        "Ambiguous or changed inherited baseline",
    )
    return job


def check_material(job, original, extra):
    inputs = read(job / "input.json")
    expected = read(original / "inputs.json")
    require(
        set(inputs) == set(expected) | set(extra)
        and all(inputs[name] == sha for name, sha in expected.items()),
        "Changed supporting material",
    )


def baseline(root, base, predict):
    orig = root / "original"
    claim = read(root / predict / "prepared/claim.json")
    require(
        claim
        == prediction(
            orig,
            claim["target"],
            claim["controls"],
            claim["cycle"],
            claim["signal"],
            claim["witness"],
            claim.get("protocol"),
        ),
        "Changed prediction scope",
    )
    plan, proof = artifact(root / predict, "predict", "evidence/plan.json")
    check_material(root / predict, orig, ["claim.json"])
    actual = trial(base_job(root, base), orig, orig / "inputs", claim)
    if (root / "inherit.json").exists():
        require(fingerprint(actual) == read(root / "inherit.json")["baseline"], "Reused trial drift")
        donor = base_job(root, base).parent
        cross_round_match(
            read(donor / "baseline.json"),
            actual,
            read(donor / "original/signals.json"),
            read(orig / "signals.json"),
        )
    overlap=audit_overlap(root,base,predict,actual["proof"],proof)
    contract = freeze(claim, read(plan), actual)
    dut = claim["dut"]
    rows = (orig / "inputs" / f"{dut}_RTL/{dut}.sv").read_bytes().decode().splitlines(True)
    for choice in contract["candidates"]:
        registered_assignment(rows, choice)
    return dict(contract, prediction=proof, source=digest(orig / "source.json"),**overlap), actual


def candidate(root, contract, choice, *, create):
    key = choice["id"]
    dut = contract["claim"]["dut"]
    origin = root / "original/inputs"
    folder = root / ("candidate" + key)
    edit = root / ("edit" + key)
    rtl, proof = artifact(edit, "edit", f"candidate/{dut}.sv")
    check_material(edit, root / "original", ["claim.json", f"candidate/{dut}.sv"])
    name = f"{dut}_RTL/{dut}.sv"
    require(
        read(edit / "prepared/claim.json") == edit_claim(contract, choice)
        and digest(edit / "prepared/candidate" / (dut + ".sv")) == digest(origin / name),
        "Edit was not based on frozen scope",
    )
    if create:
        shutil.copytree(origin, folder / "inputs")
        shutil.copyfile(rtl, folder / "inputs" / name)
    require(digest(folder / "inputs" / name) == digest(rtl), "Candidate no longer matches edit")
    change = patch(origin, folder / "inputs", choice, dut).encode()
    meta = dict(
        edit=proof,
        contract=fingerprint(contract),
        patch_sha256=sha256(change).hexdigest(),
        inputs=inventory(folder / "inputs"),
    )
    if create:
        with (folder / "patch.diff").open("xb") as stream:
            stream.write(change)
        write(folder / "manifest.json", meta)
    require(
        read(folder / "manifest.json") == meta and (folder / "patch.diff").read_bytes() == change,
        "Changed candidate receipt",
    )
    return meta


def edit_claim(contract, choice):
    return dict(
        contract["claim"],
        candidate=choice,
        frozen=fingerprint(contract),
        instruction="只修改 candidate 目录下同名顶层文件的登记行。禁止修改其他文件。",
    )


def observations(root, base, predict, trials,*,phases=False):
    contract, before = baseline(root, base, predict)
    require(
        read(root / "contract.json") == contract and read(root / "baseline.json") == before,
        "Changed pre-registration or baseline",
    )
    results, participants = [], [contract["prediction"], before["proof"]]
    baseline_job = base_job(root, base)
    original_waves = full_waves(baseline_job, before, contract["claim"])
    environment = build_environment(baseline_job, before)
    for choice in contract["candidates"]:
        key = choice["id"]
        meta = candidate(root, contract, choice, create=False)
        after = trial(
            root / trials[key], root / "original", root / ("candidate" + key) / "inputs", contract["claim"]
        )
        require(
            meta["edit"]["start"] >= max(p["end"] for p in participants[:2])
            and after["proof"]["start"] >= meta["edit"]["end"],
            "Invalid experiment order",
        )
        require(build_environment(root / trials[key], after) == environment, "Native toolchain drift")
        participants.extend([meta["edit"], after["proof"]])
        wave_data = full_waves(root / trials[key], after, contract["claim"])
        survey = compare_waves(contract["claim"], original_waves, wave_data)
        row = observation(contract["claim"], choice, before, after, survey=survey)
        if contract["claim"].get("protocol"):
            from .survey import collateral_evidence

            row["posthoc_output_details"] = collateral_evidence(
                contract["claim"],
                baseline_job,
                root / trials[key],
                before,
                after,
                row["unexplained_output_changes"],phases=phases,
            )
            if phases:
                from .survey import phase_summary
                row["extra_output_summary"]=phase_summary(row["posthoc_output_details"])

        results.append(
            dict(
                row,
                patch_sha256=meta["patch_sha256"],
                trial=after,
                toolchain_sha256=fingerprint(environment),
                wave_digests={
                    k: fingerprint(v)
                    for k, v in [("original", original_waves[0]), ("candidate", wave_data[0])]
                },
            )
        )
    require(
        len(set(p["session"] for p in participants)) == len(participants),
        "Native session reused across roles",
    )
    return contract, results, participants


def challenge_claim(contract, results, history, links):
    rows = []
    for r in results:
        facts = {k: v for k, v in r.items() if k not in ("trial", "outcome", "stages", "validation")}
        facts["runs"] = {}
        for key in ("full", "targeted"):
            stage = r["trial"][key]
            facts["runs"][key] = dict(
                run=stage["run"],
                cases=len(stage["cases"]),
                failures=[n for n, v in stage["cases"].items() if v["status"] == "failure"],
                control_regressions=r["stages"][key]["control_regressions"],
            )
        facts["new_failures"] = r["stages"]["full"]["new_failures"]
        facts["first_failure_changes"] = r["stages"]["full"]["first_failure_changes"]
        rows.append(facts)
    probes = {
        k: dict(action=v["action"], changes=v["changes"], signature=v["result"]["signature"])
        for k, v in history["probes"].items()
    }
    return dict(
        contract["claim"],
        candidates=contract["candidates"],
        observations=rows,
        historical_input_experiments=probes,
        history_sha256=fingerprint(history),
        claims={
            m: v["claim"] for m, v in links["members"].items() if contract["claim"]["target"] in v["nodes"]
        },
        schema=dict(
            reviews=[
                dict(
                    id="A",
                    patch_sha256="抄录对应完整摘要",
                    verdict="consistent 或 masking 或 alternative 或 unknown",
                    evidence="引用该补丁实际改动和观测值",
                    counterexample="具体反例或竞争机制",
                    limitations="规格和可达性缺口",
                )
            ]
        ),
        instructions="按 A、B 顺序各给一条。consistent 仅表示实验支持该局部机制。"
        "分别检查登记采样和相邻周期、内部状态、成功握手与未握手、其他失败和对照。"
        "反驳时区分真实波形和未运行的潜在反例。不得以通过替代独立设计依据。"
        "输出只含 schema 给出的字段，每条 evidence 必须引用修改行、具体实测周期与信号值。",
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "action",
        choices=[
            "history",
            "links",
            "predict",
            "inherit",
            "reserve",
            "before",
            "freeze",
            "A",
            "B",
            "challenge",
            "report",
            "verify",
        ],
    )
    parser.add_argument(
        "--source", type=Path, help="Read-only completed DUT from the selected run for history or re-audit"
    )
    parser.add_argument("--from-job", type=Path, help="Upstream native trial path for inherit")
    parser.add_argument(
        "--build-timeout", type=int, help="Picker budget in seconds, independent of RunToffee"
    )
    parser.add_argument("--from-build", type=Path, help="Adopt the verified build of this finished trial job")
    parser.add_argument("--base", default="before")
    parser.add_argument("--predict", default="predict")
    parser.add_argument("--after-a", default="afterA")
    parser.add_argument("--after-b", default="afterB")
    parser.add_argument("--challenge-job", default="challenge")
    parser.add_argument(
        "--indexed-review", action="store_true", help="Use a compact file-backed review handoff"
    )
    parser.add_argument(
        "--prior-job", action="append", default=[], help="Include unsuccessful job in cost only"
    )
    args = parser.parse_args(argv)
    root, action = args.root.resolve(), args.action
    if (args.from_build or args.build_timeout is not None) and action not in ("before", "A", "B"):
        parser.error("--from-build applies only to before, A or B")
    predict = args.predict
    trials = {"A": args.after_a, "B": args.after_b}
    names = (
        args.base,
        predict,
        *trials.values(),
        args.challenge_job,
        "original",
        "editA",
        "editB",
        "candidateA",
        "candidateB",
        *args.prior_job,
    )
    require(len(names) == len(set(names)), "Each role needs its own job")
    for name in names:
        require(name.isidentifier() and not (root / name).is_symlink(), "Invalid job name")
    orig = root / "original"
    if action in ("history", "links"):
        if not args.source:
            parser.error(f"{action} requires --source")
        require(
            not root.is_relative_to(args.source.resolve()), "Keep increments outside the original workspace"
        )
        if action == "history":
            write(root / "history.json", verify_history(args.source, orig))
        else:
            checked_history(root)
            write(root / "links.json", member_links(args.source, orig))
    elif action == "predict":
        scope = read(root / "scope.json")
        prepare(root / predict, orig / "inputs", prediction(orig, **scope))
    elif action == "reserve":
        reserve(root,args.base,predict)
    elif action == "inherit":
        if not args.from_job or args.base != "before" or (root / "before").exists():
            parser.error("inherit needs --from-job and an unused baseline slot")
        inherit(root, args.from_job, predict)
    elif action == "before":
        require(
            not (root / "inherit.json").exists() and not (root / "baseline.json").exists(),
            "A baseline is already registered",
        )
        prepare_trial(
            root / args.base,
            orig / "inputs",
            read(root / predict / "prepared/claim.json"),
            args.from_build,
            args.build_timeout,
        )
    elif action == "freeze":
        contract, clean = baseline(root, args.base, predict)
        write(root / "baseline.json", clean)
        write(root / "contract.json", contract)
        for choice in contract["candidates"]:
            prepare(root / ("edit" + choice["id"]), orig / "inputs", edit_claim(contract, choice), edit=True)
    elif action in ("A", "B"):
        contract = read(root / "contract.json")
        require(contract["baseline"] == fingerprint(read(root / "baseline.json")), "Baseline drift")
        (choice,) = [v for v in contract["candidates"] if v["id"] == action]
        folder = root / ("candidate" + action)
        candidate(root, contract, choice, create=not folder.exists())
        prepare_trial(
            root / trials[action], folder / "inputs", contract["claim"], args.from_build, args.build_timeout
        )
    else:
        indexed=args.indexed_review or (root/args.challenge_job/"prepared/review_inputs/nodes.json").is_file()
        contract, results, participants = observations(root, args.base, predict, trials,phases=indexed)
        history = checked_history(root)
        if contract["claim"].get("protocol", {}).get("extra_witness") and args.source:
            from .signals import evidence

            require(
                evidence(args.source, orig, contract["claim"]) == read(root / "witness.json"),
                "Witness binding drift",
            )
        native_review = history.get("kind") == "native_review"
        if native_review:
            require(not args.source or str(args.source.resolve()) == read(root/"intake.json")["source"],
                    "Different native intake source")
        if args.source and not native_review:
            require(history == verify_history(args.source, orig), "History does not match upstream")
        links = read(root / "links.json")
        require(
            links["catalog"] == digest(orig / "catalog.json")
            and links["split"] == read(orig / "source.json")["split" if native_review else "split.lock"],
            "Member provenance drift",
        )
        if args.source and not native_review:
            require(member_links(args.source, orig) == links, "Changed member references")
        claim = challenge_claim(contract, results, history, links)
        job = root / args.challenge_job
        extra_files = {}
        transfer = {}
        if indexed:
            from .review_index import pack_review, size

            original_size = size(claim)
            claim, extra_files = pack_review(claim)
            transfer["review_index"] = dict(
                original_bytes=original_size,
                entry_bytes=size(claim),
                files=len(extra_files),
                contents=fingerprint(extra_files),
            )
        if action == "challenge":
            if not (root / "observations.json").exists():
                write(root / "observations.json", results)
            require(read(root / "observations.json") == results, "Observation drift on review retry")
            dest = job / "prepared"
            shutil.copytree(orig / "inputs", dest)
            for row in results:
                key = row["id"]
                shutil.copyfile(root / ("candidate" + key) / "patch.diff", dest / (key + ".patch.diff"))
            write(dest / "claim.json", claim)
            for name, data in extra_files.items():
                write(dest / name, data)
            write(job / "input.json", inventory(dest))
            return
        require(
            read(root / "observations.json") == results and read(job / "prepared/claim.json") == claim,
            "Changed observations",
        )
        for row in results:
            require(
                digest(job / "prepared" / (row["id"] + ".patch.diff")) == row["patch_sha256"],
                "Review patch mismatch",
            )
        review, proof = artifact(job, "challenge", "evidence/review.json")
        check_material(job, orig, ["claim.json", "A.patch.diff", "B.patch.diff", *extra_files])
        require(
            all(read(job / "prepared" / name) == data for name, data in extra_files.items()),
            "Changed indexed evidence",
        )
        require(proof["start"] >= max(x["end"] for x in participants), "Premature challenge")
        rows = adjudicate(results, read(review), [x["session"] for x in participants], proof["session"])
        archive = read(orig / "archive.json")
        clean = read(root / "baseline.json")
        completed = dict(
            original=base_job(root, args.base),
            prediction=root / predict,
            editA=root / "editA",
            editB=root / "editB",
            challenge=job,
        )
        for label, result in [("original", clean), *((r["id"], r["trial"]) for r in results)]:
            if label != "original":
                completed["trial" + label] = root / trials[label]
            if "upstream" in result["build"]:
                completed["build_only_" + label] = Path(result["build"]["upstream"]["job"])
        cost = accounting({**completed, **{"prior_" + name: root / name for name in args.prior_job}})
        report = dict(
            **transfer,
            schema=1,
            contract=fingerprint(contract),
            sessions=participants + [proof],
            results=rows,
            history=history,
            predictions=contract["candidates"],
            summary=summary(contract, clean, rows),
            cost=cost,
            observations_sha256=digest(root / "observations.json"),
            matrix=failure_matrix(archive, links, rows),
            links=fingerprint(links),
            groups=group_impact(archive, links, rows, target=contract["claim"]["target"], history=history),
            jobs=dict(
                base=str(base_job(root, args.base)),
                predict=predict,
                trials=trials,
                challenge=args.challenge_job,
            ),
            probe_only=True,
            confirmation_eligible=False,
        )
        rendered = markdown(report)
        page = root / "report.md"
        if action == "report":
            require(not page.exists(), "Existing report")
            write(root / "report.json", report)
            with page.open("x", encoding="utf-8") as stream:
                stream.write(rendered)
            page.chmod(0o444)
        require(
            report == read(root / "report.json")
            and not page.is_symlink()
            and page.read_text(encoding="utf-8") == rendered,
            "Report mismatch",
        )


if __name__ == "__main__":
    main()
