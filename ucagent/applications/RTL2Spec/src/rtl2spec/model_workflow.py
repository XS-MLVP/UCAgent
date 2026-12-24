"""Build, publish and independently check evidence-bound document views."""

import argparse
import json
import re
import subprocess
from collections import defaultdict
from itertools import zip_longest
from pathlib import Path

from pydantic import ValidationError

from .checkers import TimedChecker
from .evidence import XIANGSHAN_SCHEMA_VERSION, local_path, output_root, validate_evidence
from .generic_evidence import validate_generic_evidence
from ._standard import draft_model, dump_model, load_catalog, model_files, parse_model
from .delivery import ModelViewError, render_delivery, stamped
from .knowledge_mapping import write_candidates
from .review import review_sources, write_record
from .sv_frontend import port_shape, state_drive_lines


def skeleton(manifest, ports, output_dir):
    """Supply only the facts captured by this run to the standard draft."""
    module = manifest["module"]
    return draft_model(
        module=module, config=manifest["config"],
        parameters=manifest.get("compilation", {}).get("parameters", {}),
        generation_status=manifest["generation_status"],
        baseline=manifest.get("source_baseline") or manifest["xiangshan_commit"],
        rtl_sha256=manifest["rtl_sha256"],
        rtl_path=manifest["rtl_source"] if "source_baseline" in manifest else f"{output_dir}/evidence/{module}.sv",
        port_shapes={port["name"]: port_shape(port) for port in ports},
    )


def candidate_evidence(root, manifest, output_dir, ports):
    module = manifest['module']
    generic = 'source_baseline' in manifest
    active_view = generic or manifest['schema_version'] == XIANGSHAN_SCHEMA_VERSION
    suffix = "preprocessed.sv" if active_view else "sv"
    view = f"{output_dir}/evidence/{module}.{suffix}"
    text = local_path(root, view).read_text(encoding="utf-8")
    drives = sorted(state_drive_lines(text, module))
    notice = "仅预览前十项顶层赋值候选及其覆盖线索。先核实复位、优先级、握手、计数和状态语义，无匹配不代表无风险。"
    try:
        candidates = write_candidates(text, module, ports)
    except ValueError:
        candidates = []
        notice = "当前源码上下文不支持自动提取知识库候选，需逐项人工核查。"
    locations = []
    if generic and (candidates or drives):
        path = local_path(root, f"{output_dir}/evidence/source_map.json")
        locations = json.loads(path.read_text(encoding="utf-8"))
    for candidate in candidates:
        candidate["path"] = view
        if locations:
            candidate["original"] = locations[candidate["line"] - 1]
    return candidates, notice, view, drives, locations


def candidate_preview(candidates):
    catalog = load_catalog()
    pairs = {
        f"{item['behavior']}.{item['scenario']}": item for item in catalog["bindings"]
    }
    preview = []
    for candidate in candidates[:10]:
        pair = pairs[candidate["pair"]]
        rule = catalog["behaviors"][pair["behavior"]]
        preview.append(
            {
                **candidate,
                "confirm": rule["confirm"] + pair.get("requires", ""),
                "fault": pair["fault"],
                "sample": pair["sample"],
                "coverage": pair["coverage"],
            }
        )
    return preview


def coverage_candidates(preview, ports):
    """Group observed operands by clock, without guessing validity or bin boundaries."""
    shapes = {port["name"]: port_shape(port) for port in ports}
    points = {}
    for item in preview:
        clock = item["clock"]
        for signal in item["signals"]:
            point = points.setdefault(
                (clock, signal),
                {
                    "sample": f"每个 {clock} 上升沿",
                    "expression": signal,
                    "shape": shapes[signal],
                    "questions": [],
                },
            )
            point["questions"].append(
                {"subject": item["subject"], "pair": item["pair"]}
            )
    return list(points.values())


def source_aliases(manifest, output_dir):
    """Only collapse known byte-identical capture copies, not unrelated files."""
    if manifest.get("schema_version") == XIANGSHAN_SCHEMA_VERSION:
        return {f"{output_dir}/evidence/{item['rtl_name']}.preprocessed.sv": f"{output_dir}/evidence/{item['rtl_source']}"
                for item in manifest["modules"] if item["rtl_sha256"] == item["preprocessed_sha256"]}
    if "source_baseline" not in manifest:
        return {}
    prefix = f"{output_dir}/evidence/{manifest['module']}"
    aliases = {f"{prefix}.sv": manifest["rtl_source"]}
    if manifest["preprocessed_sha256"] == manifest["rtl_sha256"]:
        aliases[f"{prefix}.preprocessed.sv"] = manifest["rtl_source"]
    return aliases


def verify_candidates(model, candidates, aliases):
    reviews = {(item.subject, item.pair): item for item in model.reviews}
    for candidate in candidates:
        subject, pair = candidate["subject"], candidate["pair"]
        review = reviews.get((subject, pair))
        owner = f"{subject} / {pair}"
        location = f"{candidate['path']}:{candidate['line']}"
        if not review:
            raise ValueError(
                f"reviews 缺少 {owner}，核实 {location}，不确定时用 unknown 关联 OPEN"
            )
        sources = [model.sources[key] for key in review.sources]
        if not any(
            source.kind == "implementation"
            and aliases.get(source.path, source.path)
            == aliases.get(origin["path"], origin["path"])
            and source.covers(origin["line"])
            for source in sources
            for origin in (candidate, candidate.get("original"))
            if origin
        ):
            raise ValueError(f"{owner}: sources 需覆盖 {location} 或其原始源码位置")
        if (
            review.plan
            and subject not in model.behaviors[review.plan.behavior_id].ports
        ):
            raise ValueError(f"{owner}: 所关联行为的 ports 必须包含 {subject}")


def verify_scope(root, model, aliases, view, drives, locations, documents):
    covered = defaultdict(set)
    for key in model.accounted_sources():
        source = model.sources[key]
        lines = covered[aliases.get(source.path, source.path)]
        for start, end in source.ranges:
            lines.update(range(start, end + 1))
    actual = covered[aliases.get(view, view)]
    for number in drives:
        if number in actual:
            continue
        origin = locations[number - 1] if locations else None
        location = f"{view}:{number}"
        if origin:
            path = aliases.get(origin["path"], origin["path"])
            if origin["line"] in covered[path]:
                continue
            location += f"（原始位置 {path}:{origin['line']}）"
        raise ValueError(
            f"顶层赋值或连接未盘点：{location}，用 SRC 关联行为、OPEN 或 scope_exclusions"
        )
    for path in documents:
        with local_path(root, path).open(encoding="utf-8") as stream:
            for number, line in enumerate(stream, 1):
                if line.strip() and number not in covered[path]:
                    raise ValueError(
                        f"登记资料未盘点：{path}:{number}，用 SRC 关联行为、OPEN 或 scope_exclusions"
                    )


def verify_sources(root, model, expected, sources):
    for field in (
        "module",
        "config",
        "parameters",
        "generation_status",
        "baseline",
        "rtl_sha256",
    ):
        if getattr(model, field) != expected[field]:
            raise ValueError(f"{field} 不符合本次采证，要求 {expected[field]}")
    if model.ports.keys() != expected["ports"].keys():
        raise ValueError(
            f"ports 与采证不一致：{sorted(model.ports.keys() ^ expected['ports'].keys())[:10]}"
        )
    for name, port in model.ports.items():
        shape = expected["ports"][name]["shape"]
        if port.shape != shape:
            raise ValueError(f"ports.{name}.shape 需要 {shape}")
    counts = {}
    documents = {}
    for name, record in model.sources.items():
        if sources.get(record.path) != record.sha256:
            raise ValueError(f"{name}: {record.path} 不在本次证据内或摘要不符")
        document = Path(record.path).suffix.lower() in {".md", ".txt", ".rst"}
        if record.kind != "implementation" and not document:
            raise ValueError(
                f"{name}: {record.kind} 只能引用已登记的文字资料（md、txt、rst），不能用 RTL 代替"
            )
        if record.kind == "implementation" and document:
            raise ValueError(
                f"{name}: implementation 必须引用实现源码，不能用文字资料代替"
            )
        if record.path not in counts:
            with local_path(root, record.path).open(encoding="utf-8") as stream:
                if document:
                    documents[record.path] = stream.readlines()
                    counts[record.path] = len(documents[record.path])
                else:
                    counts[record.path] = sum(1 for line in stream)
        last = record.ranges[-1][1]
        if last > counts[record.path]:
            raise ValueError(
                f"{name}: 引用了第 {last} 行，{record.path} 只有 {counts[record.path]} 行"
            )
        if record.locator and not any(
            record.locator in documents[record.path][number - 1]
            for start, end in record.ranges
            for number in range(start, end + 1)
        ):
            raise ValueError(
                f"{name}: 在 {record.path} 的 ranges 中找不到 locator，请引用含该标题或条款号的原文行"
            )


def publish(folder, path, original, views, *, check):
    """Preflight all projections before replacing any, guarding concurrent edits."""

    def unchanged():
        if path.read_bytes() != original:
            raise ValueError(f"{path.name} 在生成期间发生修改，请重试")

    updates = []
    for name, content in views.items():
        output = folder / name
        prior = output.read_bytes() if output.exists() else None
        if prior == content.encode():
            continue
        if prior is not None:
            previous = prior.decode()
            body, sep, _ = previous.rpartition("\n<!-- rtl2spec-view:")
            if not sep or stamped(body) != previous:
                diff = next(
                    number
                    for number, pair in enumerate(
                        zip_longest(previous.split("\n"), content.split("\n")), 1
                    )
                    if pair[0] != pair[1]
                )
                raise ModelViewError(
                    name, f":{diff} 与生成内容不一致，拒绝覆盖。请经双向索引将修改移到 {path.name}，另存并移走手改文件后重绘"
                )
        if check:
            raise ModelViewError(name, f" 缺失或已过期，请根据 {path.name} 重新生成")
        updates.append((output, content, prior))
    unchanged()
    for output, content, prior in updates:
        write_record(output, content, expected_bytes=prior, before_publish=unchanged)


def verified_model(root, output_dir, manifest, ports, *, action="check", preview=False):
    """Read a model only against an already revalidated capture, never a cached verdict."""
    module = manifest["module"]
    folder = output_root(root, output_dir)
    names = model_files(module)
    for name in names:
        candidate = folder / name
        if candidate.is_symlink() or (candidate.exists() and not candidate.is_file()):
            raise ValueError(f"{name} 必须为普通文件，不能使用符号链接")
    path = folder / names[0]
    generic = "source_baseline" in manifest
    if not path.exists():
        prefix = "generic_" if generic else ""
        raise ValueError(f"缺少 {path.name}，先调用 {prefix}model_init 并补齐记录")
    original = path.read_bytes()
    raw = original.decode()
    aliases = source_aliases(manifest, output_dir)
    model = parse_model(raw, source_aliases=aliases)
    sources = review_sources(root, manifest, output_dir)
    verify_sources(root, model, skeleton(manifest, ports, output_dir), sources)
    candidates, notice, view, drives, locations = candidate_evidence(
        root, manifest, output_dir, ports
    )
    documents = [name for name in sources if Path(name).suffix.lower() in {".md", ".txt", ".rst"}]
    verify_candidates(model, candidates, aliases)
    verify_scope(root, model, aliases, view, drives, locations, documents)
    views = {}
    if action in {"render", "check"}:
        views = render_delivery(model, raw, preview=preview)
        publish(folder, path, original, views, check=action == "check")
    return model, list(views), len(candidates), notice


def run_model(root, module, config, output_dir, *, generic, action, analysis=False, preview=False):
    """Revalidate live inputs even when rechecking previously rendered files."""
    prefix = "generic_" if generic else ""
    artifact = output_dir
    next_action = "请使用工作区内的独立输出目录和普通文件，检查模块名与配置后重试。"
    try:
        names = model_files(module)
        folder = output_root(root, output_dir)
        path = folder / names[0]
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", config):
            raise ValueError("需要配置标识符")
        if action not in {"init", "validate", "render", "check"}:
            raise ValueError("需要 init、validate、render 或 check")
        for name in names:
            candidate = folder / name
            if candidate.is_symlink() or (
                candidate.exists() and not candidate.is_file()
            ):
                artifact = f"{output_dir}/{name}"
                raise ValueError(f"{name} 必须为普通文件，不能使用符号链接")
        artifact = f"{output_dir}/evidence/manifest.json"
        next_action = f"核对当前源码与 {artifact}，输入已变化时另选空输出目录重新调用 {prefix}evidence。"
        if generic:
            manifest, ports = validate_generic_evidence(
                root, module, config, output_dir
            )
        else:
            manifest, ports = validate_evidence(
                root, module, config, output_dir, expected_schema=XIANGSHAN_SCHEMA_VERSION if analysis else 2
            )
        artifact = f"{output_dir}/{path.name}"
        next_action = (
            f"对照 guide_doc/verification_model.md 补齐 {artifact}，然后 Check。"
        )
        if action == "init":
            sources = review_sources(root, manifest, output_dir)
            expected = skeleton(manifest, ports, output_dir)
            candidates, notice, view, drives, locations = candidate_evidence(
                root, manifest, output_dir, ports
            )
            documents = [name for name in sources if Path(name).suffix.lower() in {".md", ".txt", ".rst"}]
            if not path.exists():
                expected["reviews"] = [
                    {
                        "subject": item["subject"],
                        "pair": item["pair"],
                        "sources": [],
                        "basis": "",
                        "decision": "unknown",
                    }
                    for item in candidates
                ]
                write_record(path, dump_model(expected), expected_bytes=None)
            hints = candidate_preview(candidates)
            return {
                "ok": True,
                "model": str(path.relative_to(root)),
                "scope": {
                    "rtl": view,
                    "drive_line_count": len(drives),
                    "first_drive_lines": drives[:10],
                    "document_count": len(documents),
                    "first_documents": documents[:10],
                },
                "candidate_count": len(candidates),
                "candidates": hints,
                "coverage_candidates": coverage_candidates(hints, ports),
                "notice": notice,
                "next_action": next_action,
            }
        if action in {"render", "check"}:
            next_action = f"核对 {artifact} 和 guide_doc/verification_model.md，修正后调用 {prefix}model_render。"
        model, views, candidate_count, notice = verified_model(
            root, output_dir, manifest, ports, action=action, preview=preview
        )
        return {
            "ok": True,
            "action": action,
            "model": names[0],
            "features": len(model.features),
            "scenario_reviews": len(model.scenario_reviews),
            "behaviors": len(model.behaviors),
            "testpoints": len(model.testpoints),
            "issues": len(model.issues),
            "reviews": len(model.reviews),
            "candidate_count": candidate_count,
            "views": views,
            "notice": notice + "仅核对记录、引用和采证，不代表语义已签核或芯片已验证。",
        }
    except ValidationError as exc:
        first = exc.errors(include_input=False, include_url=False)[0]
        field = ".".join(map(str, first["loc"])) or artifact
        error = f"{field}: {first['msg']}"
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        if isinstance(exc, ModelViewError):
            artifact = f'{output_dir}/{exc.filename}'
        error = str(exc)
    return {
        "ok": False,
        "error_code": "RTL2SPEC_MODEL_INVALID",
        "error": error[:500],
        "artifact": artifact,
        "next_action": next_action,
    }


class RTL2SpecModelChecker(TimedChecker):
    """Check the graph or both projections plus their navigation without writing files."""

    def __init__(self, module, config, output_dir, kind, analysis=False, cfg=None):
        super().__init__()
        if kind not in {"generic", "xiangshan"} or type(analysis) is not bool:
            raise ValueError("Expected generic/xiangshan kind and boolean analysis")
        model_files(module)
        self.module, self.config, self.output_dir = module, config, output_dir
        self.phase = "model"
        self.generic, self.analysis = kind == "generic", analysis
        self.cfg = cfg

    def do_check(self, is_complete: bool = False, **kwargs):
        """核验采证、模型引用、验证计划和双向索引；设计正文在下一阶段撰写。"""
        result = run_model(
            Path(self.workspace).resolve(),
            self.module,
            self.config,
            self.output_dir,
            generic=self.generic,
            action="check",
            analysis=self.analysis,
            preview=False,
        )
        return result["ok"], result


def main():
    """Maintain an existing capture without starting an agent."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "validate", "render", "check"))
    parser.add_argument("workspace", type=Path)
    parser.add_argument("kind", choices=("generic", "xiangshan"))
    parser.add_argument("module")
    parser.add_argument("config")
    parser.add_argument("--output", default="outputs")
    parser.add_argument("--preview", action="store_true", help="Include a model-only design preview in an isolated workspace")
    parser.add_argument("--analysis", action="store_true", help="Use the XiangShan FM analysis capture")
    args = parser.parse_args()
    try:
        result = run_model(
            args.workspace.resolve(),
            args.module,
            args.config,
            args.output,
            generic=args.kind == "generic",
            action=args.action,
            preview=args.preview,
            analysis=args.analysis,
        )
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
