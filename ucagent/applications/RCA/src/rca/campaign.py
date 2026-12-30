"""Prepare and verify one native RCA review, or three independent stability samples."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil

from .delta import digest, inventory
from .intervention.contract import write
from .intervention.group_index import generic_inputs
from .review import anchors
from .rounds import RoundPlan
from .increments import sources as snapshot_sources, recheck_sources, export

GUIDE = """# 只读取证

claim.json 列出本轮全部固定原文段落。map.tsv 列出每份文件的标签、相对路径和最大行号。
D 是待审指控，S 是规格材料，R 是实现，T 是测试，U 是消费方。用标签加实际文件行号，例如 R1L32。
evidence/nodes.json 以完整 pytest nodeid 为键。每人只写自己的 rca_output/<阶段>.json。
仅在调查阶段按需使用官方补证工具。没有在册 CASE 时跳过 ReviewUTCase，禁止创建或发布 CASE。
没有独立规格时可查 ReadDVSpec、RTL2SpecCommand 或源码。Generic 读取 inputs/<DUT>/rtl2spec.json，先 generic_preflight，再按需 generic_evidence。实现派生的文档不能证明设计义务。
只有已登记的 DUT 包才能定向复跑。UTProject 限 action=runs。RunToffee 仅传一个已登记的完整节点，
使用登记种子，waveforms=true、refresh=false，不全量。记录实际 run 和状态。
WaveInfo 先查目录，再单独用 run、test_case_name、signal_groups、begin_time、end_time 读左闭右开数值窗。
signal_groups 内 clocks、inputs、outputs、internal 用完整层级。目录查询和截断文本不能代替 timeline。
仅在当前工作区有适用的全量覆盖率数据时调用 CoverageInfo，先选 metric=line、view=groups、limit=10，
再按返回的精确 build、source、line 查 points。无有效全量依据时记录缺口，不为取得覆盖率而刷新。
工具失败后记录原因并切换已有来源，不重复相同的失败请求。没有真实的回执不得声称已经复现。
"""


def _file(path):
    if not path.is_file() or path.is_symlink() or path.resolve(strict=True) != path:
        raise ValueError(f"Expected a regular input file: {path}")
    return path


def _copy(path, destination):
    if destination.exists():
        raise ValueError(f"Duplicate staged path: {destination.name}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    before = digest(path)
    shutil.copyfile(path, destination)
    if digest(destination) != before or digest(path) != before:
        raise ValueError("Source changed while copying")
    return before


def _snapshot(source, dut, prepared, *, compiled):
    """Never import old execution state into the writable results area."""
    project = source / "ut_project"
    selected = [
        source / f"{dut}_RTL",
        source / "specification.md",
        *(
            project / name
            for name in (
                "tests",
                "env",
                "docs",
                "pytest.ini",
                "conftest.py",
                "toffee.toml",
                "workspace.json",
                "results/input_inventory.json",
            )
        ),
    ]
    package = project / "dut" / dut
    if compiled:
        selected.append(package)
    if not (source / f"{dut}_RTL").is_dir():
        raise ValueError("Expected an RTL source directory named after the DUT")
    for parent in selected:
        if parent.is_symlink():
            raise ValueError("Linked input root")
        if not parent.exists():
            continue
        paths = sorted(parent.rglob("*")) if parent.is_dir() else [parent]
        for path in paths:
            if {"__pycache__", ".pytest_cache", ".ucagent", ".git"}.intersection(
                path.relative_to(source).parts
            ):
                continue
            if path.is_symlink():
                if not (
                    compiled
                    and path.is_relative_to(package)
                    and path.resolve(strict=True).is_relative_to(package)
                    and path.resolve().is_file()
                ):
                    raise ValueError("Unexpected input symlink")
            elif path.is_dir():
                (prepared / path.relative_to(source)).mkdir(parents=True, exist_ok=True)
                continue
            elif not path.is_file():
                raise ValueError("Unsupported input type")
            _copy(path.resolve(strict=True), prepared / path.relative_to(source))
    for d in ("ut_project/dut", "ut_project/results", "ut_project/env", "rca_output"):
        (prepared / d).mkdir(parents=True, exist_ok=True)


def _baseline(source, dut, run):
    if run is None:
        return None, {}
    from toffee_ut.simulation.pytest_runner import archived_run
    from toffee_ut.simulation.build_receipts import selected_wrapper, identities_match_run
    from toffee_ut.workspace.layout import project_layout

    checked = archived_run(source, "ut_project", run)
    record = checked["record"]
    if record["dut"] != dut or record["schema_version"] != 3 or not record["full_selection"]:
        raise ValueError("Select a complete native run for this DUT")
    wrapper = selected_wrapper(project_layout(source, dut))
    nodes = {}
    for node, row in checked["cases"]["cases"].items():
        native = not row["selftest"] and identities_match_run(row["native_duts"], checked, wrapper)
        nodes[node] = dict(status=row["status"], native=native, seed=row.get("declared_native_seed"))
    return dict(
        run=run, seed=record["seed"], receipt=digest(source / "ut_project" / run / "receipt.json")
    ), nodes


def stage(
    source, root, dut, reports, *, rounds=1, section=None, run=None, spec=None, consumer=None, seed=None
):
    source, root = Path(source).absolute(), Path(root).absolute()
    if (
        not dut.isidentifier()
        or source.resolve(strict=True) != source
        or root.resolve() != root
        or root.is_relative_to(source)
        or source.is_relative_to(root)
        or not reports
    ):
        raise ValueError("Use distinct source and output roots, a DUT and at least one report")
    external = [_file(Path(p).absolute()) for p in reports]
    if len({x.name for x in external}) != len(external):
        raise ValueError("Duplicate report name")
    plan = RoundPlan((dut,), rounds)
    baseline, nodes = _baseline(source, dut, run)
    actual_seed = baseline["seed"] if baseline else seed
    if (
        type(actual_seed) is not int
        or not 1 <= actual_seed < 2**31
        or seed is not None
        and actual_seed != seed
    ):
        raise ValueError("Use the run seed or supply --seed for a static review")
    root.mkdir(parents=True, exist_ok=False)
    plan.register(root)
    before = snapshot_sources(source, dut, [*external, *(p for p in (spec, consumer) if p is not None)])
    write(root / "sources.json", before)
    lock = digest(root / "sources.json")
    first = None
    for key in plan.keys:
        job = root / key
        prepared = job / "prepared"
        prepared.mkdir(parents=True)
        _snapshot(source, dut, prepared, compiled=baseline is not None)
        generic_inputs(prepared, dut)
        sources = {}
        members = {}

        def index(path, kind, prefix):
            label = prefix + str(1 + sum(k.startswith(prefix) for k in sources))
            body = path.read_bytes()
            text = body.decode()
            sources[label] = dict(
                file=path.relative_to(prepared).as_posix(),
                sha256=sha256(body).hexdigest(),
                lines=len(text.splitlines()),
                kind=kind,
            )
            return label, text

        for report in sorted(external, key=lambda x: x.name):
            path = prepared / "evidence/reports" / report.name
            _copy(report, path)
            label, text = index(path, "report", "D")
            for member, anchor in anchors(report.name, text):
                if member in members:
                    raise ValueError("Ambiguous source identity")
                members[member] = dict(source=label, **anchor)
        if section is not None:
            if type(section) is not int or not 1 <= section <= len(members):
                raise ValueError("No such one-based section")
            item = list(members)[section - 1]
            members = {item: members[item]}
        if not members:
            raise ValueError("No report sections")
        for path in sorted((prepared / f"{dut}_RTL").rglob("*")):
            if path.is_file() and path.suffix in (".sv", ".svh", ".v", ".vh"):
                index(path, "rtl", "R")
        if not any(v["kind"] == "rtl" for v in sources.values()):
            raise ValueError("No RTL inputs")
        for path in sorted((prepared / "ut_project/tests").rglob("*.py")):
            index(path, "test", "T")
        if (prepared / "specification.md").is_file():
            index(prepared / "specification.md", "unqualified_spec", "S")
        for filename, kind, prefix in ((spec, "independent_spec", "S"), (consumer, "consumer", "U")):
            if filename is not None:
                original = _file(Path(filename).absolute())
                if any(
                    v["sha256"] == digest(original) and v["kind"] != "unqualified_spec"
                    for v in sources.values()
                ):
                    raise ValueError(
                        "A report, test, or implementation cannot serve as an independent source"
                    )
                if kind == "independent_spec" and original.suffix.lower() not in {
                    ".md",
                    ".adoc",
                    ".txt",
                    ".rst",
                }:
                    raise ValueError("Select a separately supplied design requirement document")
                target = prepared / "evidence" / kind / original.name
                _copy(original, target)
                index(target, kind, prefix)
        case_files = list((prepared / "ut_project/docs/bugs").glob("*/BUG-*-CASE-*/report.md"))
        capabilities = dict(
            registered_case_files=len(case_files),
            current_full_coverage=False,
            compiled_package=bool(baseline and (prepared / "ut_project/dut" / dut).is_dir()),
            spec_supplied=bool(spec),
            consumer_supplied=bool(consumer),
        )
        write(prepared / "evidence/index.json", sources)
        write(prepared / "evidence/nodes.json", nodes)
        (prepared / "evidence/map.tsv").write_text(
            "id\tkind\tpath\tlast_line\n"
            + "".join(f"{k}\t{v['kind']}\t{v['file']}\t{v['lines']}\n" for k, v in sources.items())
        )
        (prepared / "evidence/TOOLS.md").write_text(GUIDE)
        write(
            prepared / "claim.json",
            dict(
                dut=dut,
                seed=actual_seed,
                members=members,
                baseline=baseline,
                capabilities=capabilities,
                index="evidence/index.json",
                source_manifest=lock,
                scope="review",
                confirmation_eligible=False,
            ),
        )
        material = inventory(prepared)
        if first is None:
            first = material
        if first != material:
            raise ValueError("Cross-round input drift")
        write(job / "input.json", material)
        write(
            job / "origin.json",
            dict(
                kind="review",
                round_plan=plan.digest,
                key=key,
                inputs=digest(job / "input.json"),
                baseline=baseline,
            ),
        )
    recheck_sources(root, lock)
    write(
        root / "prepared.json",
        dict(plan=plan.digest, inputs=digest(root / plan.keys[0] / "input.json"), sources=lock),
    )
    return plan


def registered(root):
    plan = RoundPlan.read(root)
    manifest = json.loads((root / "prepared.json").read_bytes())
    if manifest["plan"] != plan.digest:
        raise ValueError("Different review plan")
    if "sources" in manifest or (root / "sources.json").exists():
        if not manifest.get("sources"):
            raise ValueError("Missing source inventory binding")
        recheck_sources(root, manifest["sources"])
    for key in plan.keys:
        job = root / key
        entry = json.loads(_file(job / "prepared/claim.json").read_bytes())
        if entry.get("source_manifest") != manifest.get("sources"):
            raise ValueError("Missing or mismatched source receipt")
        origin = json.loads(_file(job / "origin.json").read_bytes())
        if (
            origin["round_plan"] != plan.digest
            or origin["key"] != key
            or origin["inputs"] != manifest["inputs"]
            or digest(_file(job / "input.json")) != manifest["inputs"]
            or inventory(job / "prepared") != json.loads((job / "input.json").read_bytes())
        ):
            raise ValueError("Different review input or round identity")
    return plan


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    p = commands.add_parser("prepare")
    p.add_argument("source", type=Path)
    p.add_argument("root", type=Path)
    p.add_argument("--dut", required=True)
    p.add_argument("--report", action="append", type=Path, required=True)
    p.add_argument("--spec", type=Path, help="Operator-supplied independent design requirements")
    p.add_argument("--consumer", type=Path)
    p.add_argument("--section", type=int)
    p.add_argument("--run")
    p.add_argument("--seed", type=int)
    p.add_argument("--rounds", type=int, choices=(1, 3), default=1)
    for name in ("jobs", "report", "verify"):
        commands.add_parser(name).add_argument("root", type=Path)
    run = commands.add_parser("run", help="Use one isolated native UCAgent workspace per registered round")
    run.add_argument("root", type=Path)
    run.add_argument("--max-parallel", type=int)
    run.add_argument("--config", type=Path)
    run.add_argument("--mib-per-job", type=int)
    run.add_argument("--profile", choices=("auto", "laptop", "server"), default="auto")
    args = vars(parser.parse_args(argv))
    action = args.pop("action")
    if action == "prepare":
        args["reports"] = args.pop("report")
        plan = stage(**args)
    else:
        root = args["root"].resolve(strict=True)
        plan = registered(root)
        if action == "run":
            from .intervention.schedule import main as schedule

            options = ["run", "--workspace", str(root), "--mode", "review", "--record", "review"]
            for flag in ("max_parallel", "config", "mib_per_job", "profile"):
                if args[flag] is not None:
                    options.extend(["--" + flag.replace("_", "-"), str(args[flag])])
            schedule([*options, *plan.keys])
        if action in ("report", "verify"):
            from .review_audit import summarize

            report = summarize(root, plan)
            report["increments"] = {key: export(root / key, verify=action == "verify") for key in plan.keys}
            registered(root)
            if action == "report":
                write(root / "review.json", report)
            if json.loads((root / "review.json").read_bytes()) != report:
                raise ValueError("Changed review report")
    print("\n".join(plan.keys))


if __name__ == "__main__":
    main()
