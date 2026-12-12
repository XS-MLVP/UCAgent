"""Render FM-Agent handoff artifacts from hierarchy metadata and parsed ports."""

import json
from collections import Counter

from .sv_frontend import module_declarations, slang_source_line, syntax_tree

HANDOFF_SCHEMA_VERSION = 1
HANDOFF_FILENAME = "fmagent_handoff.json"
PORTS_SUMMARY_FILENAME = "fmagent_ports_summary.md"
PORTS_SUMMARY_VERSION = 1


def build_handoff(manifest: dict) -> dict:
    """Project verified evidence metadata onto the FM-Agent schema in capture order."""
    modules = []
    for record in manifest["modules"]:
        module = {key: record[key] for key in ("rtl_name", "depth", "rtl_source", "ports_file", "port_count")}
        mapping = record["scala"]
        scala = {key: mapping[key] for key in ("status", "class", "path", "line", "sha256")}
        if scala["status"] == "unresolved" and "candidates" in mapping:
            scala["candidates"] = list(mapping["candidates"])
        modules.append({**module, "scala": scala})
    return {
        "schema_version": HANDOFF_SCHEMA_VERSION,
        "root_module": manifest["module"],
        "config": manifest["config"],
        "max_depth": manifest["max_depth"],
        "max_modules": manifest["max_modules"],
        "depth_truncated_modules": list(manifest["depth_truncated_modules"]),
        "modules": modules,
        "edges": [
            {
                "parent_rtl": item["parent"],
                "child_rtl": item["rtl_name"],
                "instance_name": item["name"],
                "instance_path": item["path"],
                "depth": item["depth"],
                "start_line": item["start_line"],
                "end_line": item["end_line"],
            }
            for item in manifest["instances"]
        ],
    }


def render_handoff_json(manifest: dict) -> bytes:
    """Serialize the handoff as deterministic UTF-8 JSON with a final newline."""
    return (json.dumps(build_handoff(manifest), ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def fold_ports(ports: list[dict]) -> list[dict]:
    """Fold numeric name segments by direction and width, retaining actual counts."""
    groups = {}
    for port in ports:
        parts = port["name"].split("_")
        skeleton = tuple(None if part.isascii() and part.isdecimal() else part for part in parts)
        key = port["direction"], int(port["width"]), skeleton
        groups.setdefault(key, []).append(parts)

    folded = []
    for (direction, width, skeleton), names in groups.items():
        pattern = list(skeleton)
        combinations = 1
        for index, part in enumerate(skeleton):
            if part is not None:
                continue
            values = sorted({name[index] for name in names}, key=lambda value: (int(value), value))
            combinations *= len(values)
            if len(values) == 1:
                pattern[index] = values[0]
                continue
            start, stop = int(values[0]), int(values[-1])
            # Ranges preserve canonical numbers or the family's common zero padding.
            padding = len(values[0]) if values[0].startswith("0") else 0
            if stop - start + 1 == len(values) and all(
                value == str(number).zfill(padding) for number, value in enumerate(values, start)
            ):
                pattern[index] = f"<{values[0]}..{values[-1]}>"
            else:
                pattern[index] = f"<{','.join(values)}>"
        folded.append({"pattern": "_".join(pattern), "direction": direction, "width": width,
                       "count": len(names), "sparse": combinations != len(names)})
    return folded


def render_ports_summary(manifest: dict, tables: dict[str, list[dict]]) -> bytes:
    """Render the captured topology, Scala resolution and folded ports."""

    modules = {record["rtl_name"]: record for record in manifest["modules"]}
    instances = manifest["instances"]
    truncated = ", ".join(f"`{name}`" for name in manifest["depth_truncated_modules"]) or "无"
    unresolved = ", ".join(f"`{name}`" for name, record in modules.items()
                           if record["scala"]["status"] == "unresolved") or "无"
    lines = [
        "", "# FM-Agent 实例树与端口摘要", "",
        f"- 根模块 `{manifest['module']}`，配置 `{manifest['config']}`",
        f"- 捕获上限 `max_depth={manifest['max_depth']}`，`max_modules={manifest['max_modules']}`",
        f"- 已捕获 {len(modules)} 个模块，{len(instances)} 条实例边",
        f"- 深度截断模块 {truncated}",
        f"- Scala 未解析模块（`unresolved`）{unresolved}",
        "", "## 实例树拓扑", "",
    ]
    if instances:
        lines.extend([
            "| 实例路径 | 父 RTL 模块 | 子 RTL 模块 | 深度 | Scala 类 |",
            "| --- | --- | --- | ---: | --- |",
        ])
        for item in instances:
            child = item["rtl_name"]
            scala = modules[child]["scala"]["class"] or "unresolved"
            lines.append(f"| `{item['path']}` | `{item['parent']}` | `{child}` | {item['depth']} | `{scala}` |")
    else:
        lines.append("无子模块实例。")

    lines.extend(["", "## 模块端口摘要"])
    for name, record in modules.items():
        ports = tables[name]
        counts = Counter(port["direction"] for port in ports)
        directions = "，".join(f"{direction} {counts[direction]}" for direction in ("input", "output", "inout"))
        mapping = record["scala"]
        scala = f"`{mapping['status']}`"
        if mapping["class"] is not None:
            scala += f"（`{mapping['class']}`）"
        lines.extend([
            "", f"### `{name}`", "",
            f"深度 {record['depth']}，Scala 映射 {scala}，端口总数 {len(ports)}（{directions}）。",
        ])
        lines.extend([
            "",
            "| 端口模式 | 方向 | 位宽 | 数量 |",
            "| --- | --- | ---: | ---: |",
        ])
        for group in fold_ports(ports):
            note = "（稀疏组合）" if group["sparse"] else ""
            lines.append(f"| `{group['pattern']}`{note} | {group['direction']} | {group['width']} | {group['count']} |")
    return ("\n".join(lines) + "\n").encode("utf-8")


def direct_instances(active_view: str, module: str) -> list[dict]:
    """Extract direct instances from the synthesis view with physical line numbers."""
    try:
        slang, tree = syntax_tree(active_view)
    except ValueError as exc:
        raise ValueError(f"{module}: unsupported instance source (check the reported line): {exc}") from exc
    declarations = module_declarations(slang, tree, module)
    if len(declarations) != 1:
        line = slang_source_line(tree, declarations[-1].sourceRange.start) if declarations else 1
        raise ValueError(f"{module} at line {line}: expected exactly one definition, found {len(declarations)}")
    declaration = declarations[0]

    instances = []
    names = set()
    for member in declaration.members:
        line = slang_source_line(tree, member.sourceRange.start)
        if "Generate" in str(member.kind):
            raise ValueError(f"{module} at line {line}: unsupported generate block")
        if member.kind != slang.SyntaxKind.HierarchyInstantiation:
            continue
        for instance in member.instances:
            if not isinstance(instance, slang.SyntaxNode):
                continue
            start = slang_source_line(tree, instance.sourceRange.start)
            name = instance.decl.name.valueText
            if len(instance.decl.dimensions):
                raise ValueError(f"{module} at line {start}: unsupported instance array")
            if name in names:
                raise ValueError(f"{module} at line {start}: duplicate instance name {name}")
            names.add(name)
            instances.append({
                "name": name, "rtl_name": member.type.valueText, "start_line": start,
                "end_line": slang_source_line(tree, instance.sourceRange.end),
            })
    return instances
