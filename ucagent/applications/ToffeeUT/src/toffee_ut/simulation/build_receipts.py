"""Audit native receipts at their explicit output-bound or legacy input/recipe level."""

from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import re

from ucagent.core.workspace.preparation import PICKER_SIMULATORS

from ..workspace.launch_inputs import check_main_source
from ..workspace.paths import cached_digest, file_revision, local_path


def package_native_identities(identities, root, dut):
    """Keep identities whose recorded source resolves to an existing file in this DUT's package."""
    package = (root / 'dut' / dut).resolve()
    owned = []
    for identity in identities:
        raw = identity.get('source') if isinstance(identity, dict) else None
        if not isinstance(raw, str):
            continue
        try:
            source = (root / raw).resolve()
        except (OSError, RuntimeError):
            continue
        if source.is_file() and source.is_relative_to(package):
            owned.append(identity)
    return owned


def workspace_origin(workspace):
    """Bind a receipt to its build location without storing local absolute paths."""
    return sha256(os.fsencode(workspace)).hexdigest()


def package_files(workspace, package):
    """Fingerprint SDK native identity assets plus port metadata, without loading the DUT.

    Like Toffee's native build identity, exclude runtime waves/coverage and Python
    caches. The wrapper gate remains structural, not an ELF/ABI or hardware test.
    """
    workspace = Path(workspace).resolve()
    package = Path(package)
    files = {}
    for path in sorted(package.iterdir()):
        if path.name in {"__init__.py", "build-provenance.json"} or path.suffix in {".so", ".v", ".sv", ".xscfg"}:
            path = local_path(workspace, path.relative_to(workspace).as_posix())
            if not path.is_file():
                raise ValueError(
                    f"原生标识资产 {path} 不是普通文件（可能是目录或失效链接）。"
                    "无法对目录或链接内容计算稳定的包指纹。请恢复实际文件后重试。")
            files[path.name] = cached_digest(path)
    if "__init__.py" not in files:
        raise ValueError(
            f"原生 DUT 包 {package} 缺少 __init__.py，无法确认它是可导入的 Picker 包。"
            "没有该文件就不能把包资产绑定到本 DUT。请补上 __init__.py，或改用真正的 DUT 包。")
    return files


def native_build_records(manifest):
    """Merge the recorded build index and coverage artifacts without double counting."""
    if not isinstance(manifest, dict):
        raise ValueError('manifest must be an object containing native build records')
    index = manifest.get('native_builds', ())
    if not isinstance(index, (list, tuple)) or any(not isinstance(build, dict) for build in index):
        raise ValueError('manifest.native_builds must list native build records')
    artifacts = manifest.get('artifacts', ())
    if not isinstance(artifacts, (list, tuple)) or any(not isinstance(row, dict) for row in artifacts):
        raise ValueError('manifest.artifacts must be a list of artifact records')
    records = [row['build'] for row in artifacts if row.get('kind') == 'native' and isinstance(row.get('build'), dict)]
    unique = {}
    for build in [*records, *index]:
        key = build.get('build_id')
        if not isinstance(key, str) or not key:
            raise ValueError('Native build records require a nonempty build_id')
        if unique.setdefault(key, build) != build:
            raise ValueError(f'Conflicting native build records for {key}')
    return list(unique.values())


def selected_wrapper(layout):
    """Resolve the selected package link exactly as the native registration does."""
    return {'class': 'DUT' + layout['export_name'],
            'source': str((layout['root'] / 'dut' / layout['dut'] / '__init__.py').resolve())}


def matches_native_build(identity, build, class_name):
    """Match the registered class, source and backend, including a selected wrapper path when known."""
    if not isinstance(identity, dict) or not isinstance(build, dict):
        return False
    source = identity.get('source')
    if isinstance(class_name, dict):
        if source != class_name['source']:
            return False
        class_name = class_name['class']
    if identity.get('class') != class_name or build.get('name') != class_name:
        return False
    if not isinstance(source, str) or not source or source not in (build.get('files') or {}):
        return False
    # Toffee's Verilator manifest omits the backend. Vendor builds always name it.
    backend = build.get('simulator', 'verilator')
    return isinstance(backend, str) and backend in PICKER_SIMULATORS and identity.get('simulator', 'verilator') == backend


def identities_match_run(identities, checked, class_name):
    """Match any recorded DUT identity against the builds in this verified run."""
    builds = native_build_records(checked.get('manifest') or {})
    return any(matches_native_build(identity, build, class_name)
               for identity in identities or () for build in builds)


def _hash_map(value, label):
    """Reject malformed or empty identities rather than accepting vacuous freshness."""
    if not isinstance(value, dict) or not value:
        raise ValueError(
            f"构建回执的 {label} 必须是非空对象（文件路径 → 64 位小写 SHA-256），"
            f"实际为 {type(value).__name__}。"
            "空或格式错误的指纹会被误当作新鲜证据，无法证明构建读取了当前输入。"
            "请保留原回执，修复指出的输入或重新构建。")
    bad = next(((name, identity) for name, identity in value.items()
                if not isinstance(name, str) or not name or not isinstance(identity, str)
                or re.fullmatch(r"[0-9a-f]{64}", identity) is None), None)
    if bad is not None:
        name, identity = bad
        raise ValueError(
            f"构建回执的 {label} 条目 {name!r} 不是有效的“文件路径 → 64 位小写 SHA-256”，"
            f"实际为 {identity!r}。无效指纹会被误当作新鲜证据。"
            "请保留原回执，核对输入后重新构建。")


def _current_contract(workspace, layout, receipt, record, recorded_at):
    """Recompute the producer's input closure and canonical argv for a matching output."""
    # Import lazily: build_dut uses package_files when emitting its receipt.
    from .dut_build import _filelist_text, _input_snapshot, _picker_command, _validate_rtl_defines

    root = layout["root"]
    options = record.get("options")
    keys = {"source_file", "filelist", "include_dirs", "timing", "rtl_defines", "top", "export_name", "jobs"}
    if not isinstance(options, dict):
        raise ValueError(
            f"匹配的构建回执的 options 必须是对象，实际为 {type(options).__name__}。"
            "没有结构化选项就无法复算构建命令和输入闭包。请重新生成回执，或修正登记。")
    if set(options) - {"simulator"} != keys:
        raise ValueError(
            "匹配的构建回执的 options 字段不完整或含多余键："
            f"实际 {sorted(options)}，期望 {sorted(keys)}，另可含 simulator。"
            "缺少这些字段就无法复算构建命令与输入闭包。请按生成端格式重建回执。")
    simulator = options.get("simulator", "verilator")
    if not isinstance(simulator, str) or simulator not in PICKER_SIMULATORS:
        raise ValueError(
            f"匹配的构建回执声明的 simulator 为 {simulator!r}，"
            f"不在受支持列表 {sorted(PICKER_SIMULATORS)} 中。"
            "未知后端无法核对源码类型、命令和波形后缀。请改用受支持的仿真器重新构建。")
    for name in ("filelist", "include_dirs", "rtl_defines"):
        if not isinstance(options[name], list) or any(not isinstance(value, str) for value in options[name]):
            raise ValueError(
                f"匹配的构建回执字段 {name} 必须是字符串列表，"
                f"实际为 {type(options[name]).__name__}（{options[name]!r}）。"
                "构建输入闭包依赖该字段，类型错误会让配方无法复算。"
                "请修正回执，或按登记配方重建。")
    if (type(options["timing"]) is not bool or simulator != "verilator" and options["timing"]
            or type(options["jobs"]) is not int or not 1 <= options["jobs"] <= 32
            or not isinstance(options["top"], str) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", options["top"]) is None
            or options["export_name"] != layout["export_name"] or record.get("top") != options["top"]):
        raise ValueError(
            "匹配的构建回执的 top/export/options 与原生契约不符："
            f"top={options.get('top')!r}、export_name={options.get('export_name')!r}、"
            f"record.top={record.get('top')!r}、timing={options.get('timing')!r}、jobs={options.get('jobs')!r}；"
            f"期望 top 为合法标识符、export_name={layout['export_name']!r}、record.top 与 options.top 一致，"
            "timing 为布尔且仅在 verilator 下可为 true，jobs 为 1..32 的整数。"
            "不一致会改变构建语义。请保留原回执，按登记配方重建。")
    if (record.get("ok") is not True or type(record.get("returncode")) is not int or record["returncode"] != 0
            or record.get("source_changed") is not False or record.get("interrupted") != ""
            or record.get("execution_error") != "" or record.get("input_error") != "" or record.get("changed_inputs") != []):
        raise ValueError(
            "匹配的构建回执不是一次成功的构建："
            f"ok={record.get('ok')!r}、returncode={record.get('returncode')!r}、"
            f"interrupted={record.get('interrupted')!r}、source_changed={record.get('source_changed')!r}、"
            f"execution_error={record.get('execution_error')!r}、input_error={record.get('input_error')!r}、"
            f"changed_inputs={record.get('changed_inputs')!r}；"
            "期望 ok=true、returncode=0，且中断、错误和变更输入字段均为空。"
            "失败的构建不能证明当前包。请保留原始回执与日志，修正后重新构建。")
    sources = [local_path(workspace, name) for name in [options["source_file"], *options["filelist"]]]
    includes = [local_path(workspace, name) for name in options["include_dirs"]]
    suffixes = {".fir"} if simulator == "gsim" else {".v", ".sv"}
    if (any(not path.is_file() or path.suffix not in suffixes for path in sources)
            or simulator == "gsim" and (len(sources) != 1 or includes or options["rtl_defines"])):
        raise ValueError(
            f"构建回执的 {simulator} 源输入不合法：source_file={options.get('source_file')!r}、"
            f"filelist={options.get('filelist')!r}、include_dirs={options.get('include_dirs')!r}、"
            f"rtl_defines={options.get('rtl_defines')!r}。"
            "期望 verilator 使用 .v/.sv 源文件，gsim 只使用一个 .fir 且不带 include 或宏。"
            "无法确认编译器实际读取了哪些源码。请核对输入，或按正确配方重建。")
    if any(not path.is_dir() or any(path.resolve().is_relative_to(output.resolve())
            or output.resolve().is_relative_to(path.resolve()) for output in (root / "dut", root / "results"))
            for path in includes):
        raise ValueError(
            "构建回执的 include_dirs 必须是输入目录，不能是构建输出目录（dut/ 或 results/ 及其父/子目录），"
            f"实际为 {options.get('include_dirs')!r}。"
            "否则编译器会把生成物再当输入，输入闭包会循环。请把 include 目录移到输入区。")
    try:
        _validate_rtl_defines(options["rtl_defines"])
    except ValueError as error:
        raise ValueError(f"构建回执中的 rtl_defines 不符合生成端约定：{error}。请使用受支持的宏形式重建。") from error
    snapshot = _input_snapshot(Path(workspace).resolve(), sources, includes, root)
    for kind, value in snapshot.items():
        if record.get(kind) != value:
            recorded = record.get(kind)
            if not isinstance(recorded, dict):
                difference = f"实际为 {type(recorded).__name__}"
            else:
                missing = sorted(set(value) - set(recorded))[:5]
                extra = sorted(set(recorded) - set(value))[:5]
                changed = sorted(name for name in set(recorded) & set(value) if recorded[name] != value[name])[:5]
                parts = []
                if missing:
                    parts.append("缺少 " + ", ".join(missing))
                if extra:
                    parts.append("多出 " + ", ".join(extra))
                if changed:
                    parts.append("值不同 " + ", ".join(changed))
                difference = "；".join(parts) or "内容相同"
            raise ValueError(
                f"匹配的构建回执的 {kind} 与当前输入/目录不一致（{difference}）。"
                "输入已变更或记录不完整，继续会把旧构建计为当前证据。"
                "请保留原回执，修正输入，或按现行配方重建。")
    if record.get("logs") != receipt.parent.relative_to(root).as_posix():
        raise ValueError(
            f"匹配的构建回执的 logs 为 {record.get('logs')!r}，"
            f"但回执位于 {receipt.parent.relative_to(root).as_posix()!r}；两者必须一致。"
            "否则无法把日志与这次构建对应起来。请保留原日志，并按实际目录重建回执。")

    def original_path(path):
        """Expand the historical location as text, not a filesystem target."""
        return str(recorded_at / path.relative_to(workspace))

    path_format = record.get("path_format", "legacy")
    if path_format not in {"legacy", "workspace-relative"}:
        raise ValueError(
            f"构建回执的 path_format 为 {path_format!r}，只支持 legacy 或 workspace-relative。"
            "无法解释回执中命令与路径的相对基准，构建证据不可核对。"
            "请保留原回执，并按支持格式重建。")
    relative = path_format == "workspace-relative"
    if relative:
        if record.get("cwd") != root.relative_to(workspace).as_posix():
            raise ValueError(
                f"匹配的构建回执的 cwd 为 {record.get('cwd')!r}，"
                f"应为 {root.relative_to(workspace).as_posix()!r}。"
                "工作目录不同会使相对输入的解析基准不同。请按工程目录重新构建。")
        origin = workspace_origin(recorded_at)
        if record.get("workspace_origin") != origin:
            raise ValueError(
                f"匹配的构建回执的 workspace_origin 为 {record.get('workspace_origin')!r}，"
                f"与本工作区计算出的 {origin!r} 不同。"
                "这说明回执来自另一个工作区，不能作为本工程当前构建的证明。"
                "请保留原回执，在目标工作区重新构建。")

    recipe = None
    generated = {}
    if sources[1:] or includes:
        recipe = receipt.parent / "inputs.f"
        local_path(workspace, recipe.relative_to(workspace).as_posix())
        filelist_path = (lambda path: os.path.relpath(path, receipt.parent)) if relative else original_path
        content = _filelist_text(includes, sources[1:], filelist_path)
        revision = file_revision(recipe)
        raw = recipe.read_bytes()
        if file_revision(recipe) != revision:
            raise ValueError(f"构建回执的 {recipe} 在读取期间发生变化；请停止修改并重新核对构建配方。")
        actual_digest = sha256(raw).hexdigest()
        # Compare filelist text with universal newlines, but bind the receipt to the raw bytes.
        if StringIO(raw.decode("utf-8"), newline=None).read() != content:
            raise ValueError(
                f"匹配的构建回执的 generated_inputs.f 内容与由其 include_dirs/filelist 复算出的内容不同："
                f"期望内容 SHA-256 为 {sha256(content.encode()).hexdigest()}，"
                f"实际文件 {recipe} 的 SHA-256 为 {actual_digest}。"
                "输入配方被改动，构建不可复现。请保留原回执，核对 inputs.f，或按登记输入重建。")
        generated = {"inputs.f": actual_digest}
    if record.get("generated_inputs") != generated:
        raise ValueError(
            f"匹配的构建回执的 generated_inputs 为 {record.get('generated_inputs')!r}，期望 {generated!r}。"
            "生成配方缺失或被改动会让输入闭包与回执不一致。请按登记输入重建，并保留原回执。")
    command = record.get("command")
    if not isinstance(command, list) or not command or not isinstance(command[0], str) or not command[0]:
        raise ValueError(
            f"匹配的构建回执缺少实际构建命令：command 必须是非空列表且首项为工具路径，"
            f"实际为 {command!r}。"
            "没有命令就无法证明调用了哪个编译器、读取了哪些参数。"
            "请保留原回执，并按实际命令重建。")
    command_path = (lambda path: path.relative_to(workspace).as_posix()) if relative else original_path
    suffix = PICKER_SIMULATORS[simulator]["waveform_suffix"]
    wave = receipt.parent / f"layout.{suffix}" if suffix else None
    expected = _picker_command("picker" if relative else command[0], sources[0], recipe,
                                root / record["package"], wave, options, command_path)
    if command != expected:
        raise ValueError(
            "匹配的构建回执的命令与由其 options/路径复算出的命令不同："
            f"回执为 {command!r}，期望为 {expected!r}。"
            "说明回执声明的配方与实际执行不一致，构建无法复核。"
            "请保留原回执，核对 options/路径，或按登记配方重建。")
    # jobs and timeout are resource budgets, not native semantics. All other
    # options (including top override, macros and their order) remain distinct.
    return json.dumps({"options": {**{key: value for key, value in options.items() if key != "jobs"},
                                   "simulator": simulator},
                       **snapshot}, sort_keys=True)


def latest_build_failure(workspace, layout, expected_options):
    """Explain a missing package only from the most recent attempt with the same actual inputs."""
    from .dut_build import _input_snapshot, build_diagnostic, build_paths

    workspace = Path(workspace).resolve()
    root, dut = layout["root"], layout["dut"]
    results = local_path(workspace, (root / "results").relative_to(workspace).as_posix())
    receipts = sorted(results.glob("build-*/build.json"), key=lambda path: path.lstat().st_mtime_ns, reverse=True)
    for receipt in receipts:
        if not receipt.is_file() or receipt.resolve() != receipt:
            raise ValueError(f"构建回执路径异常，请核对 {receipt}。")
        record = json.loads(receipt.read_bytes())
        if not isinstance(record, dict):
            raise ValueError(f"构建回执格式异常，请核对 {receipt}。")
        if record.get("package") != f"dut/{dut}":
            continue
        options = record.get("options")
        if (record.get("ok") is not False or record.get("workspace_origin") != workspace_origin(workspace)
                or record.get("logs") != receipt.parent.relative_to(root).as_posix()
                or record.get("cwd") != root.relative_to(workspace).as_posix()
                or not isinstance(options, dict) or options.get("export_name") != layout["export_name"]
                or record.get("top") != options.get("top") or record.get("source_changed") is not False):
            return None
        if expected_options is not None:
            expected = {**expected_options, "top": expected_options.get("top") or layout["top"]}
            if any(options.get(key) != value for key, value in expected.items()):
                return None
        if not all(isinstance(options.get(key), list) for key in ("filelist", "include_dirs")):
            raise ValueError(f"构建回执的输入列表无效，请核对 {receipt}。")
        sources, includes = build_paths(workspace, root, options["source_file"], options["filelist"],
                                        options["include_dirs"], options["simulator"])
        current = _input_snapshot(workspace, sources, includes, root)
        if any(record.get(key) != value for key, value in current.items()):
            return None
        return {**build_diagnostic(workspace, receipt.parent, record),
                "receipt": receipt.relative_to(root).as_posix()}
    return None


def validate_package_receipts(workspace, layout, *, recorded_at=None, expected_options=None):
    """Return explicit credit and checkable receipt references without upgrading legacy trust.

    Any same-package package_files field selects the strong mode, even on a failed
    attempt. Legacy-only success retains the original wrapper input/recipe level;
    it cannot rule out a same-class, same-input partial replacement. Neither mode
    sorts attempts by time, changes historical files, or proves hardware behavior.
    A former workspace path is diagnostic only and cannot earn current credit.
    """
    workspace = Path(workspace).resolve()
    recorded_at = workspace if recorded_at is None else Path(recorded_at)
    if not recorded_at.is_absolute() or '..' in recorded_at.parts:
        raise ValueError(
            f"recorded_at 必须是绝对路径且不含 '..'，实际为 {recorded_at}。"
            "无法确定回执属于哪个工作区，历史信任无从判断。"
            "请传入该回执原工作区的绝对路径。")
    root, dut = layout["root"], layout["dut"]
    package = root / "dut" / dut
    records = []
    for receipt in sorted((root / "results").glob("build-*/build.json")):
        local_path(workspace, receipt.relative_to(workspace).as_posix())
        try:
            record = json.loads(receipt.read_text())
        except (ValueError, OSError) as error:
            raise ValueError(
                f"无法读取构建回执 {receipt}：{error}。"
                "该文件可能损坏、被截断或不是 UTF-8 文本，历史构建因此无法核对。"
                "请保留原文件并修复可读性，不要删除或改名；如无法恢复，请报告取证冲突。") from error
        if not isinstance(record, dict):
            raise ValueError(
                f"构建回执 {receipt} 的顶层不是对象，实际为 {type(record).__name__}，"
                "无法读取其中的 package/inputs/options。"
                "请保留原回执并修复为完整对象。")
        if record.get("package") != f"dut/{dut}":
            command = record.get("command")
            targets = {str(package), package.relative_to(workspace).as_posix()}
            if isinstance(command, list) and any(value == "--tdir" and isinstance(command[index + 1], str)
                    and command[index + 1] in targets
                    for index, value in enumerate(command[:-1])):
                raise ValueError(
                    f"构建回执 {receipt} 的 package 为 {record.get('package')!r}，"
                    f"但命令中的 --tdir 指向本 DUT 的包 {package}；两者冲突会把其他 DUT 的构建误算到本设计。"
                    "请保留原回执，核对并修正登记。")
            continue
        try:
            _hash_map(record.get("inputs"), "inputs")
            for name in record["inputs"]:
                local_path(workspace, name)
            if type(record.get("ok")) is not bool:
                raise ValueError(
                    f"构建回执的 ok 必须是布尔值，实际为 {type(record.get('ok')).__name__}"
                    f"（{record.get('ok')!r}）。非布尔值无法判定构建成败。"
                    "请保留原回执，并按实际结果重写。")
            if "package_files" in record:
                _hash_map(record["package_files"], "package_files")
                if "__init__.py" not in record["package_files"] or any(Path(name).name != name for name in record["package_files"]):
                    raise ValueError(
                        "构建回执的 package_files 必须是以文件名（不含目录）为键的包资产映射，且包含 __init__.py，"
                        f"实际键为 {sorted(record['package_files'])}。"
                        "缺项或带目录会让包指纹与当前 dut 包不一致。请按实际包重建回执。")
        except ValueError as error:
            raise ValueError(f"原生构建回执 {receipt} 格式有误：{error}。"
                             "无法据此核对构建，继续会把损坏证据当成通过。"
                             "请保留原文件并修复指出的字段，不要删改。") from error
        records.append((receipt, record))
    if not records:
        if expected_options is not None:
            raise ValueError(
                f"已登记构建配方，但 {root / 'results'} 下没有匹配本 DUT 的构建回执。"
                "没有回执就无法证明当前包是按登记配方构建的。"
                "请按登记配方构建以生成回执，保留原有回执，不要用占位或改名放行。")
        return {"credit": "receipt-free-adoption", "package": f"dut/{dut}", "receipts": [],
                "limitations": ["仅核对原生类/路径结构；没有工具构建回执、构建时输出 SHA 或硬件证明。"]}
    output_bound = any("package_files" in record for _, record in records)
    if expected_options is not None and not output_bound:
        raise ValueError(
            "已登记构建配方，但现有回执只有 legacy 输入/配方级别，缺少 package_files（原生包文件哈希）。"
            "这种回执无法排除“同类同输入但包被部分替换”的情况。"
            "请按登记配方重新构建以生成带包指纹的回执，并保留原回执。")
    credit = "package-files" if output_bound else "legacy-input-recipe"
    current = package_files(workspace, package) if output_bound else None
    contracts, errors, accepted = set(), [], []
    for receipt, record in records:
        if not record["ok"] or output_bound and record.get("package_files") != current:
            continue
        try:
            contract = _current_contract(workspace, layout, receipt, record, recorded_at)
            check_main_source(workspace, dut, record["options"]["source_file"])
            if expected_options is not None:
                if record.get("path_format") != "workspace-relative":
                    raise ValueError(
                        f"已登记构建配方，但回执的 path_format 为 {record.get('path_format')!r}，"
                        "不是 workspace-relative。legacy 路径无法绑定到当前工作区，不能作为当前配方证据。"
                        "请按登记配方重建为 workspace-relative 回执。")
                if any(record["options"].get(key, "verilator" if key == "simulator" else None)
                       != (layout["top"] if key == "top" and value is None else value)
                       for key, value in expected_options.items()):
                    actual = {key: record["options"].get(key, "verilator" if key == "simulator" else None)
                              for key in expected_options}
                    expected = {key: (layout["top"] if key == "top" and value is None else value)
                                for key, value in expected_options.items()}
                    raise ValueError(
                        "构建回执的 options 与登记构建配方不一致："
                        f"回执 {actual!r}，期望 {expected!r}。"
                        "不一致的命令会改变仿真语义，不能算作登记配方的构建。"
                        "请按登记配方重建，或由操作者确认后更新登记。")
            contracts.add(contract)
            accepted.append({"path": receipt.relative_to(root).as_posix(), "sha256": cached_digest(receipt)})
        except (ValueError, KeyError, TypeError, OSError) as error:
            errors.append(f"{receipt}: {error}")
    if not contracts:
        detail = " ".join(errors) or ("没有符合条件的成功回执：" +
                                      ", ".join(str(path) for path, _ in records) + "。")
        boundary = " 已存在新格式回执：不会回退到 legacy 输入/配方凭据。" if output_bound else ""
        raise ValueError(
            f"未找到可用于当前验收的原生构建证据（No current native build evidence，"
            f"dut/{dut}，凭据级别 {credit}）：{detail}{boundary}"
            "请保留全部 results/build-*/ 历史回执，按指出的输入或配方修复后重新构建。")
    if len(contracts) != 1:
        raise ValueError(
            f"同一 DUT 存在多个互相冲突的当前原生构建契约（dut/{dut}，凭据级别 {credit}）："
            + "、".join(row["path"] for row in accepted)
            + "。它们对应不同的 top/宏/输入/选项配方；目录名或时间都不能决定哪一份代表当前设计。"
            "请保留全部回执，核对并只保留一份与登记配方一致的构建；不要通过删除回执来消除冲突。")
    limitations = (["仅核对静态原生标识资产和当前输入/配方；不是 ABI 或硬件证明。"]
                   if output_bound else ["没有构建时输出 SHA；沿用原 wrapper 的类/路径与输入/配方级别。",
                   "同类的后续部分替换包在 legacy 级别下无法区分；不是硬件证明。"])
    return {"credit": credit if recorded_at == workspace else 'historical-' + credit, "package": f"dut/{dut}",
            "receipts": accepted, "limitations": limitations}
