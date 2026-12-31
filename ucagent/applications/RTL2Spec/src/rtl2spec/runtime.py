"""Execute packaged RTL evidence and document validation programs."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import stat
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from .evidence import (
    collect_related_sources,
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_MODULES,
    PORT_FIELDS,
    XIANGSHAN_SCHEMA_VERSION,
    analysis_ports,
    capture_modules,
    digest,
    local_path,
    output_root,
    ports_file,
    read_scala_sources,
    RELATED_SOURCES_KEY,
    SYNTHESIS_DEFINES,
    read_json,
    receipt,
    scala_source,
    synthesis_view,
    validate_evidence,
    source_state,
)
from .generic_evidence import (
    generic_input_preflight,
    generate_generic,
    record_generic_related_sources,
)
from .documents import require_clean_output
from .csr import capture_csr, csr_bank
from .interface_definitions import load_definition
from . import specifications
from .handoff import HANDOFF_FILENAME, PORTS_SUMMARY_FILENAME, PORTS_SUMMARY_VERSION, render_handoff_json, render_ports_summary

SCRIPTS = Path(__file__).resolve().parent / "scripts"
COMPILATION_RECEIPT_VERSION = 2
COMPILATION_FIELDS = ("generation_status", "command", "generator_flags", "tool_versions")


def split_files(root: Path, rtl: Path, module: str) -> dict[str, str]:
    """Hash every ordinary file in the split tree without following links."""
    rtl = root / rtl
    if (rtl.name != f"{module}.sv" or rtl.parent.name != "split"
            or rtl != local_path(root, rtl) or not rtl.is_file()):
        raise ValueError(f"{rtl}: expected an ordinary module in the split directory")
    files = {}

    def fail(error):
        """Reject an unreadable part of the compilation tree."""
        raise error

    for directory, dirs, names in os.walk(rtl.parent, onerror=fail):
        for name in dirs + names:
            path = Path(directory) / name
            mode = path.lstat().st_mode
            if stat.S_ISREG(mode):
                files[path.relative_to(rtl.parent).as_posix()] = digest(path)
            elif not stat.S_ISDIR(mode):
                raise ValueError(f"{path}: split artifacts must be ordinary files and directories")
    return files


def write_atomically(path: Path, data: bytes) -> None:
    """Publish a complete artifact via an atomic rename within its directory."""
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def check_cache(root: Path, rtl: Path, module: str, config: str) -> dict:
    """Permit reuse only of cache bytes attested by a previous successful tool execution."""
    rtl = root / rtl
    path = rtl.parent.parent / f"{module}.receipt.json"
    manifest = read_json(local_path(root, path))
    receipt(root, manifest)
    if manifest.get("compilation_receipt_version") != COMPILATION_RECEIPT_VERSION:
        raise ValueError(f"{path}: unsupported compilation receipt version; rebuild the RTL cache")
    if manifest.get("cache_dir") != path.parent.relative_to(root).as_posix():
        raise ValueError(f"{rtl}: cached RTL receipt belongs to a different build directory")
    if (
        manifest.get("module"),
        manifest.get("config"),
        manifest.get("source_state"),
    ) != (module, config, source_state(root)) or manifest.get("split_files") != split_files(root, rtl, module):
        raise ValueError(
            f"{rtl}: cached RTL receipt does not match the source/configuration/content"
        )
    return manifest


def preflight_environment(root: Path, module: str, analysis: dict | None = None) -> dict[str, str]:
    """Discard inherited overrides and pass only a verified Scala mapping."""
    env = os.environ.copy()
    env.pop("RTL2SPEC_PREFLIGHT_SCALA_CLASS", None)
    mapping = analysis.get("scala_map", {}) if analysis is not None else {}
    if module in mapping:
        env["RTL2SPEC_PREFLIGHT_SCALA_CLASS"] = scala_source(root, module, mapping[module])["class"]
    return env


def generate(
    root: Path, module: str, config: str, output_dir: str = "outputs", *,
    analysis: dict | None = None,
) -> None:
    """Generate fresh evidence, retaining the actual RTL independently of caches."""
    require_clean_output(root, output_dir)
    definition, binding = load_definition(root, module)
    binding.update(specifications.binding(root))
    folder = local_path(root, output_root(root, output_dir) / "evidence")
    before = source_state(root)
    result_path = local_path(root, f".cache/generation-{module}.json")
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.unlink(missing_ok=True)
    subprocess.run(
        [
            "bash",
            str(SCRIPTS / "generate_rtl.sh"),
            "--module",
            module,
            "--config",
            config,
            "--result",
            str(result_path),
        ],
        check=True,
        env=preflight_environment(root, module, analysis),
    )
    result = read_json(result_path)
    if source_state(root) != before:
        raise ValueError(
            "third_party/XiangShan: source changed during generation; retry with stable source"
        )
    rtl = root / result["rtl"]
    if result.get("cache_reused"):
        verified = check_cache(root, rtl, module, config)
        # Neither the cached record nor an edited exit log can upgrade a partial build.
        if verified['generation_status'] != 'success' or result['generation_status'] != 'success':
            result['generation_status'] = 'partial'
        for key in ("command", "generator_flags", "tool_versions"):
            result[key] = verified[key]
        files = verified["split_files"]
    else:
        files = split_files(root, rtl, module)
    root_text = rtl.read_bytes().decode("utf-8")
    root_view = synthesis_view(root_text)
    ports = analysis_ports(root_view, module, rtl)
    if not ports:
        raise ValueError(f"{rtl}: generation produced no ports")
    if definition:
        definition.check_ports(ports)
    if not result.get("cache_reused"):
        require_clean_output(root, output_dir)
        cache_dir = rtl.parent.parent
        compilation = receipt(root, {
            "compilation_receipt_version": COMPILATION_RECEIPT_VERSION,
            "cache_dir": cache_dir.relative_to(root).as_posix(),
            "module": module, "config": config, "source_state": before, "split_files": files,
            **{key: result[key] for key in COMPILATION_FIELDS},
        }, sign=True)
        # The script may have rebuilt after a bad receipt. Replace the receipt entry itself.
        write_atomically(cache_dir / f"{module}.receipt.json",
                         (json.dumps(compilation, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    manifest = {
        "schema_version": 2,
        **binding,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "module": module,
        "config": config,
        "source_state": before,
        "xiangshan_commit": before["commit"],
        **{key: result[key] for key in COMPILATION_FIELDS},
        RELATED_SOURCES_KEY: [],
        "rtl_source": f"{module}.sv",
        "rtl_sha256": files[rtl.name],
        "port_count": len(ports),
        "port_counts": {
            direction: sum(p["direction"] == direction for p in ports)
            for direction in ("input", "output", "inout")
        },
        "ports_file": "ports.csv",
    }
    tables = {module: ports}
    texts, views = {module: root_text}, {module: root_view}
    records = []
    exports = {}
    if csr_bank(module):
        csr = capture_csr(rtl.parent, module, root_view, files)
        manifest['csr_sha256'] = hashlib.sha256(csr).hexdigest()
        exports[f'{module}.csr.sv'] = csr
    if analysis is None:
        manifest.update(defines=SYNTHESIS_DEFINES, preprocessed_sha256=hashlib.sha256(root_view).hexdigest())
    else:
        max_depth = analysis.get("max_depth", DEFAULT_MAX_DEPTH)
        max_modules = analysis.get("max_modules", DEFAULT_MAX_MODULES)
        texts, instances, depths, truncated, views = capture_modules(
            rtl.parent, module, root_text, root_view, max_depth=max_depth, max_modules=max_modules,
        )
        scala_map = analysis.get("scala_map", {})
        scala_texts = read_scala_sources(local_path(root, "third_party/XiangShan/src/main/scala"))
        for name in texts:
            if name != module:
                tables[name] = analysis_ports(views[name], name, rtl.parent / f"{name}.sv")
            records.append({
                "rtl_name": name, "depth": depths[name], "rtl_source": f"{name}.sv",
                "rtl_sha256": files[f"{name}.sv"],
                "preprocessed_sha256": hashlib.sha256(views[name]).hexdigest(),
                "ports_file": ports_file(name, module), "port_count": len(tables[name]),
                "scala": scala_source(root, name, scala_map.get(name), texts=scala_texts),
            })
        manifest.update(schema_version=XIANGSHAN_SCHEMA_VERSION, modules=records, instances=instances,
                        max_depth=max_depth, max_modules=max_modules, scala_map=scala_map,
                        depth_truncated_modules=truncated, fmagent_ports_summary_version=PORTS_SUMMARY_VERSION)
        for key, filename, content in (
            ("fmagent_handoff", HANDOFF_FILENAME, render_handoff_json(manifest)),
            ("fmagent_ports_summary", PORTS_SUMMARY_FILENAME, render_ports_summary(manifest, tables)),
        ):
            manifest[key] = filename
            manifest[f"{key}_sha256"] = hashlib.sha256(content).hexdigest()
            exports[filename] = content
    # Recheck after capture so newly arrived output is preserved.
    require_clean_output(root, output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in texts.items():
        local_path(root, folder / f"{name}.sv").write_bytes(text.encode("utf-8"))
        if name in views:
            local_path(root, folder / f"{name}.preprocessed.sv").write_bytes(views[name])
        with local_path(root, folder / ports_file(name, module)).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=PORT_FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(tables[name])
    for filename, content in exports.items():
        write_atomically(folder / filename, content)
    for record in records:
        record["ports_sha256"] = digest(folder / record["ports_file"])
    # Publish the receipt last: interrupted writes cannot look like completed evidence.
    if analysis is not None or 'csr_sha256' in manifest:
        manifest = receipt(root, manifest, sign=True)
    payload = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    write_atomically(local_path(root, folder / "manifest.json"), payload.encode("utf-8"))
    # The signed RTL digests bind the published capture to the split compilation.

    validate_evidence(root, module, config, output_dir)
    print(f"Generated {folder.relative_to(root)}: {len(ports)} ports")


def record_related_sources(
    root: Path, module: str, config: str, related_modules: list[str],
    output_dir: str = "outputs",
) -> None:
    """Record related module locations and file hashes in the current manifest."""
    manifest, _ = validate_evidence(root, module, config, output_dir)
    additions = collect_related_sources(root, module, related_modules)
    manifest[RELATED_SOURCES_KEY] = additions
    if 'signature' in manifest:
        manifest = receipt(root, manifest, sign=True)
    folder = local_path(root, output_root(root, output_dir) / "evidence")
    write_atomically(local_path(root, folder / "manifest.json"),
                     (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    validate_evidence(root, module, config, output_dir)
    print(
        f"Recorded {len(additions)} related module source(s) in "
        f"{folder.relative_to(root)}/manifest.json"
    )


def main() -> int:
    """Run one action from the installed plugin, never from workspace scripts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "preflight",
            "evidence",
            "related_sources",
            "metadata",
            "validate",
            "lint",
            "ports",
            "scaffold",
            "review",
            "finalize",
            "fill_ports",
            "cache-check",
            "generic_preflight",
            "generic_evidence",
            "generic_related_sources",
            "generic_metadata",
            "generic_validate",
            "generic_lint",
            "generic_ports",
            "generic_scaffold",
            "generic_review",
            "generic_finalize",
        ),
    )
    parser.add_argument("--module", required=True)
    parser.add_argument("--config", default="DefaultConfig")
    parser.add_argument("--output", default="outputs", help="Workspace-relative run output directory")
    parser.add_argument('--export-figures', action='store_true', help='Include the offline figure atlas at finalization')
    parser.add_argument("--rtl", type=Path)
    parser.add_argument("--related-module", action="append", default=[])
    parser.add_argument("--related-file", action="append", default=[])
    parser.add_argument("--analysis", type=json.loads, help=argparse.SUPPRESS)
    parser.add_argument("--port-rules-file")
    args = parser.parse_args()
    generic = args.action.startswith("generic_")
    related_action = "generic_related_sources" if generic else "related_sources"
    if args.action != related_action and (args.related_module or args.related_file):
        parser.error("related source arguments are only valid with the matching related_sources action")
    if generic and args.related_module:
        parser.error("--related-module is only valid with XiangShan related_sources")
    if not generic and args.related_file:
        parser.error("--related-file is only valid with generic_related_sources")
    if args.action == "related_sources" and not args.related_module:
        parser.error("related_sources requires at least one --related-module")
    if args.action == "generic_related_sources" and not args.related_file:
        parser.error("generic_related_sources requires at least one --related-file")
    root = Path.cwd().resolve()
    os.environ.update(
        RTL2SPEC_WORKSPACE=str(root),
        XIANGSHAN_ROOT=str(root / "third_party/XiangShan"),
        RTL2SPEC_CACHE=str(root / ".cache"),
    )
    try:
        if args.action == "cache-check":
            check_cache(root, args.rtl, args.module, args.config)
        elif args.action.removeprefix("generic_") in {"ports", "scaffold", "review", "finalize", "fill_ports"}:
            from .documents import fill_port_table, generate_port_scaffold, scaffold_documents
            from .review import prepare_review, finalize

            action = args.action.removeprefix("generic_")
            if action == "ports":
                path = generate_port_scaffold(root, args.module, args.config, generic=generic, output_dir=args.output)
                result = {"ok": True, "artifact": str(path.relative_to(root))}
            elif action == 'fill_ports':
                result = fill_port_table(root, args.module, args.config, output_dir=args.output, port_rules_file=args.port_rules_file)
            else:
                options = {}
                if not generic and args.analysis is not None:
                    if action == 'review':
                        from .fmagent_workflow import FMAgentAnalysisSettings

                        options['analysis'] = FMAgentAnalysisSettings.model_validate(args.analysis)
                    elif action == 'finalize':
                        options['analysis'] = True
                operation = {"scaffold": scaffold_documents, "review": prepare_review, "finalize": finalize}[action]
                if action == 'finalize':
                    options['export_figures'] = args.export_figures
                result = operation(root, args.module, args.config, generic=generic, output_dir=args.output, **options)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["ok"] else 1
        elif args.action == "generic_preflight":
            require_clean_output(root, args.output)
            definition, _ = load_definition(root, args.module)
            facts = generic_input_preflight(root, args.module)
            if definition:
                definition.check_ports(facts['ports'])
            print(f"Generic RTL input is ready for {args.module}")
        elif args.action == "generic_evidence":
            require_clean_output(root, args.output)
            generate_generic(root, args.module, args.config, args.output)
        elif args.action == "generic_related_sources":
            record_generic_related_sources(
                root, args.module, args.config, args.related_file, args.output
            )
        elif args.action == "generic_metadata":
            from .documents import update_metadata

            update_metadata(root, args.module, args.config, generic=True, output_dir=args.output)
        elif args.action in {"generic_validate", "generic_lint"}:
            from .validation import validate

            result = validate(
                root,
                args.module,
                args.config,
                "review" if args.action == "generic_lint" else "draft",
                generic=True,
                output_dir=args.output,
            )
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["ok"] else 1
        elif args.action == "preflight":
            require_clean_output(root, args.output)
            load_definition(root, args.module)
            source_state(root)
            subprocess.run(
                [
                    "bash",
                    str(SCRIPTS / "preflight.sh"),
                    "--module",
                    args.module,
                    "--config",
                    args.config,
                ],
                check=True,
                env=preflight_environment(root, args.module, args.analysis),
            )
        elif args.action == "evidence":
            generate(root, args.module, args.config, args.output, analysis=args.analysis)
        elif args.action == "related_sources":
            record_related_sources(
                root, args.module, args.config, args.related_module, args.output
            )
        elif args.action == "metadata":
            from .documents import update_metadata

            update_metadata(root, args.module, args.config, output_dir=args.output)
        else:
            from .validation import validate

            result = validate(
                root,
                args.module,
                args.config,
                "review" if args.action == "lint" else "draft",
                output_dir=args.output,
                analysis=args.analysis is not None,
            )
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["ok"] else 1
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
