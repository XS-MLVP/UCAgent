"""Build, publish and independently check evidence-bound document views."""

import argparse
import csv
import json
import re
import subprocess
from collections import defaultdict
from itertools import zip_longest
from pathlib import Path

from pydantic import ValidationError

from .checkers import TimedChecker
from .csr import inventory, seed_views, verify_inventory
from . import specifications
from .evidence import XIANGSHAN_SCHEMA_VERSION, digest, local_path, output_root, validate_evidence
from .generic_evidence import validate_generic_evidence
from ._standard import draft_model, dump_model, is_generated, load_catalog, model_files, parse_model, plan_audit, render_views
from .delivery import ModelViewError
from .knowledge_mapping import inspect_candidates
from .review import review_sources, write_record
from .sv_frontend import instance_outputs, port_shape, state_drive_lines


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


def output_families(ports, model=None):
    """Suggest repeated lanes from the capture, never infer behavior from a port name."""
    families = defaultdict(list)
    for port in ports:
        if port['direction'] not in ('output', 'inout'):
            continue
        pattern = re.sub(r'(?<=_)\d+(?=_|$)', '*', port['name'])
        if pattern != port['name']:
            families[pattern, port_shape(port)].append(port['name'])
    checked = {port for _, row in model.obligations()
               for port in model.effective_checked_ports(row)} if model is not None else set()
    excluded = {port for item in model.scope_exclusions for port in item.ports} if model is not None else set()
    repeated = []
    for (pattern, shape), names in families.items():
        active = [name for name in names if name not in excluded]
        if len(active) < 2:
            continue
        missing = [name for name in active if name not in checked]
        if missing:
            repeated.append(dict(pattern=pattern, shape=shape, total=len(active), unchecked=len(missing),
                                 examples=missing[:3]))
    repeated.sort(key=lambda item: (item['total'] == item['unchecked'], -item['total'], item['pattern']))
    return {"count": len(repeated), "examples": repeated[:8]}


def candidate_evidence(root, manifest, output_dir, ports):
    module = manifest['module']
    generic = 'source_baseline' in manifest
    view = f"{output_dir}/evidence/{module}.preprocessed.sv"
    text = local_path(root, view).read_text(encoding="utf-8")
    drives = sorted(state_drive_lines(text, module))
    candidates, extraction = inspect_candidates(text, module, ports)
    extraction["view"] = view
    children = {item['rtl_name']: item['ports_file'] for item in manifest.get('modules', [])}

    def child_view(name):
        if name in children:
            path = f'{output_dir}/evidence/{name}.preprocessed.sv'
            with local_path(root, f'{output_dir}/evidence/{children[name]}').open(encoding='utf-8') as stream:
                return path, local_path(root, path).read_text(encoding='utf-8'), list(csv.DictReader(stream))

    if extraction['status'] != 'failed':
        extraction['instance_outputs'] = instance_outputs(text, module, ports, view, child_view)
    locations = []
    if generic and (candidates or drives):
        path = local_path(root, f"{output_dir}/evidence/source_map.json")
        locations = json.loads(path.read_text(encoding="utf-8"))
    for candidate in candidates:
        candidate["path"] = view
        if locations:
            candidate["original"] = locations[candidate["line"] - 1]
    return candidates, extraction, view, drives, locations


def candidate_notice(extraction):
    return {
        "matched": "仅预览前十项顶层赋值候选；须另查接口族、并发、优先级和异常路径。",
        "no_match": "赋值分析成功，未匹配知识库模式；仍须逐项核查设计。",
        "partial": "部分输出无法分析；核查 first_skipped 及未匹配的逻辑。",
        "failed": "赋值提取失败，候选数量未知；查看 extraction.reason 并人工核查。",
    }[extraction["status"]]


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


def candidate_groups(candidates):
    """Keep both mux branches and all destination fields together for review."""
    groups = {}
    for item in candidates:
        if 'select' not in item:
            continue
        subject = item['subject']
        receiver = subject.partition('_bits_')[0] if '_bits_' in subject else subject.rpartition('_')[0] or subject
        key = receiver, item['select'], item['clock'], json.dumps(item['guards'], sort_keys=True)
        group = groups.setdefault(key, {'receiver': receiver, 'select': item['select'],
                                        'clock': item['clock'], 'guards': item['guards'], 'fields': []})
        group['fields'].append({field: item[field] for field in ('subject', 'line', 'branches')})
    return list(groups.values())


def coverage_candidates(preview, ports):
    """Group observed operands by clock, without guessing validity or bin boundaries."""
    shapes = {port["name"]: port_shape(port) for port in ports}
    points = {}
    for item in preview:
        clock = item["clock"]
        signals = list(item['signals'])
        if item.get('select') and item['select'] not in signals:
            signals.append(item['select'])
        for signal in signals:
            point = points.setdefault(
                (clock, signal),
                {
                    "sample": f"每个 {clock} 上升沿" if clock else "组合逻辑稳定后",
                    "expression": signal,
                    "shape": shapes.get(signal),
                    "questions": [],
                },
            )
            if signal == item.get('select'):
                point['confirm'] = '核实接收端有效条件、实际采样时刻和两支可达性；内部选择信号需核实位宽及可观测性。'
            point["questions"].append(
                {"subject": item["subject"], "pair": item["pair"]}
            )
    return list(points.values())


def source_aliases(manifest, output_dir):
    """Only collapse known byte-identical capture copies, not unrelated files."""
    if manifest.get("schema_version") == XIANGSHAN_SCHEMA_VERSION:
        return {f"{output_dir}/evidence/{item['rtl_name']}.preprocessed.sv": f"{output_dir}/evidence/{item['rtl_source']}"
                for item in manifest["modules"] if item["rtl_sha256"] == item["preprocessed_sha256"]}
    prefix = f"{output_dir}/evidence/{manifest['module']}"
    original = manifest["rtl_source"] if "source_baseline" in manifest else f"{prefix}.sv"
    aliases = {f"{prefix}.sv": original} if "source_baseline" in manifest else {}
    if manifest["preprocessed_sha256"] == manifest["rtl_sha256"]:
        aliases[f"{prefix}.preprocessed.sv"] = original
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
        if subject not in model.ports:
            raise ValueError(f"{owner}: 在本次采证的顶层端口表中找不到候选对象，核对 {location}")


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
            if not is_generated(previous):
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
    csr = verify_inventory(model, *inventory(root, manifest, output_dir))
    if 'initial_specifications' in manifest:
        initial = specifications.intent_sources(root)
        actual = {name: item for name, item in model.sources.items() if item.path.startswith('initial-spec/')}
        if initial != actual:
            raise ValueError('初始规格 SRC 与 spec-review/intent.yaml 不一致，恢复原记录；差异用 OPEN 表达')
        missing = initial.keys() - model.accounted_sources()
        if missing:
            raise ValueError(f'初始规格未关联行为、OPEN 或 scope_exclusions：{sorted(missing)[:5]}')
    candidates, extraction, view, drives, locations = candidate_evidence(
        root, manifest, output_dir, ports
    )
    documents = [name for name in sources if Path(name).suffix.lower() in {".md", ".txt", ".rst"}]
    verify_candidates(model, candidates, aliases)
    if csr['candidates']:
        extraction['csr'] = csr
    verify_scope(root, model, aliases, view, drives, locations, documents)
    views = {}
    if action in {"render", "check"}:
        views = render_views(model, raw, preview=preview)
        publish(folder, path, original, views, check=action == "check")
    return model, list(views), extraction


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
            candidates, extraction, view, drives, locations = candidate_evidence(
                root, manifest, output_dir, ports
            )
            documents = [name for name in sources if Path(name).suffix.lower() in {".md", ".txt", ".rst"}]
            csr_path, decodes = inventory(root, manifest, output_dir)
            if decodes:
                extraction['csr'] = {'path': csr_path, 'candidates': len(decodes),
                                     'field_hints': sum(len(item.fields) for item in decodes.values()),
                                     'selectors': sorted({key[0] for key in decodes})[:10]}
            if not path.exists():
                if decodes:
                    seed_views(expected, csr_path, decodes, sources[csr_path])
                if 'initial_specifications' in manifest:
                    for name, source in specifications.intent_sources(root).items():
                        expected['sources'][name] = source.model_dump(exclude_none=True)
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
                    "sha256": sources[view],
                    "output_families": output_families(ports),
                    "drive_line_count": len(drives),
                    "first_drive_lines": drives[:10],
                    "document_count": len(documents),
                    "first_documents": documents[:10],
                },
                "candidate_count": extraction["candidate_count"],
                "extraction": extraction,
                "candidates": hints,
                "candidate_groups": candidate_groups(candidates),
                "coverage_candidates": coverage_candidates(candidates, ports),
                "notice": candidate_notice(extraction),
                "next_action": next_action,
            }
        if action in {"render", "check"}:
            next_action = f"核对 {artifact} 和 guide_doc/verification_model.md，修正后调用 {prefix}model_render。"
        model, views, extraction = verified_model(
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
            "planning": plan_audit(model),
            "unchecked_families": output_families(ports, model),
            "reviews": len(model.reviews),
            "candidate_count": extraction["candidate_count"],
            "extraction": extraction,
            "views": views,
            "notice": candidate_notice(extraction) + "仅核对记录、引用和采证，不代表语义已签核或芯片已验证。",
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
    """Check the graph and projections, optionally seeding a revision at stage entry."""

    def __init__(self, module, config, output_dir, kind, analysis=False, cfg=None, revision_sha256=None):
        super().__init__()
        if kind not in {"generic", "xiangshan"} or type(analysis) is not bool:
            raise ValueError("Expected generic/xiangshan kind and boolean analysis")
        model_files(module)
        self.module, self.config, self.output_dir = module, config, output_dir
        self.phase = "model"
        self.generic, self.analysis = kind == "generic", analysis
        self.cfg = cfg
        self.revision_sha256 = revision_sha256

    def on_init(self):
        """Seed a requested correction only after the normal capture stage has completed."""
        if self.revision_sha256 is not None:
            from .revision_task import seed_revision

            seed_revision(self)
        return super().on_init()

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
        if result["ok"] and self.revision_sha256 is not None:
            artifact = f"{self.output_dir}/{model_files(self.module)[0]}"
            try:
                actual = digest(Path(self.workspace) / artifact)
            except OSError:
                actual = None
            if actual != self.revision_sha256:
                return False, {"error_code": "RTL2SPEC_REVISION_MISMATCH", "artifact": artifact,
                               "error": "模型与本次修订请求不一致。",
                               "next_action": "恢复 revision-input/ 下同名模型并重新生成计划和索引；若请求有误，请提交新请求。"}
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
