"""Own Markdown parsing, the template structure, document paths, and factual metadata."""

from __future__ import annotations

import json
import re
from copy import copy
from datetime import date
from pathlib import Path

from markdown_it import MarkdownIt
from markdown_it.token import Token
from markdown_it.rules_block.table import escapedSplit

from ._standard import DESIGN_TEMPLATE, design_scaffold, group_anchor, marker, model_files, parse_model
from .evidence import XIANGSHAN_SCHEMA_VERSION, local_path, output_root, validate_evidence
from .generic_evidence import validate_generic_evidence
from .sv_frontend import port_shape
from .interface_definitions import contract_cells, markdown_cell, verified_definition

PACKAGE = Path(__file__).resolve().parent
GUIDES = PACKAGE / "guide_doc"
TEMPLATE = DESIGN_TEMPLATE
QUALITY_TEMPLATE = PACKAGE / "templates/document_quality_review.md"
ARTIFACT_TEXT = json.loads((PACKAGE / "assets/artifact_templates.json").read_text(encoding="utf-8"))
FIELDS = ARTIFACT_TEXT["metadata_fields"]
MARKDOWN = MarkdownIt("commonmark").enable("table")
METADATA_RE = re.compile(r"<!-- rtl2spec: (.*?) -->", re.S)
ID_RE = re.compile(r'(?<![\w-])(?:BEH|E|OPEN|STATE)-[A-Z0-9]+(?:-[A-Z0-9]+)*(?![\w-])')
RELATED_SOURCES_START = "<!-- rtl2spec-related-sources:start -->"
RELATED_SOURCES_END = "<!-- rtl2spec-related-sources:end -->"
DIAGRAM_DETAILS = '<details><summary>查看图源</summary>'
DIAGRAM_IMAGE = re.compile(r'!\[[^\[\]\n]+\]\((diagrams/(?:sketch-)?[0-9]{2}\.svg)\)')


def markdown_rows(text: str) -> list[dict]:
    """Read real table cells with line numbers, excluding quoted and fenced examples."""
    rows = []
    row = None
    table = False
    header = False
    lines = text.splitlines()
    for token in markdown_tokens(text):
        if token.type == "table_open":
            table = token.level == 0
        elif token.type == "table_close":
            table = False
        elif token.type == "thead_open":
            header = True
        elif token.type == "thead_close":
            header = False
        elif table and token.type == "tr_open":
            raw = lines[token.map[0]].strip()
            raw_cells = escapedSplit(raw)
            if raw.startswith("|"):
                raw_cells.pop(0)
            if raw.endswith("|") and not raw.endswith("\\|"):
                raw_cells.pop()
            row = {"line": token.map[0], "cells": [], "header": header, "raw_count": len(raw_cells)}
        elif table and token.type == "inline" and row is not None:
            row["cells"].append(token.content)
        elif table and token.type == "tr_close" and row is not None:
            rows.append(row)
            row = None
    return rows


def signal_port_rows(text: str) -> list[dict]:
    """Return 端口明细 interface rows with their exact original cell contents."""
    sections = document_sections(text)
    section = next((s for s in sections if s["title"] == ARTIFACT_TEXT["contract"]["sections"]["ports"]), None)
    if section is None:
        return []
    end = next((s["line"] for s in sections if s["line"] > section["line"] and s["level"] <= section['level']), len(text.splitlines()) + 1)
    rows = []
    port_table = False
    for row in markdown_rows(text):
        if section['line'] <= row['line'] < end - 1:
            if row['header']:
                port_table = row['cells'] == ARTIFACT_TEXT['port_header']
            elif port_table:
                rows.append(row)
    return rows


def markdown_tokens(text: str) -> list[Token]:
    """Parse actual Markdown blocks and reject unterminated fences."""
    tokens = MARKDOWN.parse(text)
    lines = text.splitlines()
    for token in tokens:
        if token.type != "fence":
            continue
        start, end = token.map
        closing = (
            r"(?:[ \t]*>[ \t]*)*[ \t]*"
            + re.escape(token.markup[0])
            + "{"
            + str(len(token.markup))
            + r",}[ \t]*"
        )
        if end - start < 2 or not re.fullmatch(closing, lines[end - 1]):
            raise ValueError(
                f"unclosed Markdown fence at line {start + 1}; close the block before Check"
            )
    return tokens


def diagram_tokens(tokens: list[Token]) -> list[Token]:
    """Treat a generated image and its folded source as one fence with the original line span."""
    result = []
    for token in tokens:
        if (token.type == 'html_block' and token.content.strip() == '</details>' and len(result) >= 5
                and result[-1].type == 'fence'
                and result[-1].info.strip() in {'mermaid', 'wavedrom', 'rtl-events', 'rtl-sketch', 'xiangshan-arch'}
                and result[-2].type == 'html_block' and result[-2].content.strip() == DIAGRAM_DETAILS
                and result[-3].type == 'paragraph_close' and result[-4].type == 'inline'
                and result[-5].type == 'paragraph_open' and not result[-5].level):
            image = result[-4]
            match = DIAGRAM_IMAGE.fullmatch(image.content)
            if match and len(image.children) == 1 and image.children[0].type == 'image':
                fence = copy(result[-1])
                fence.meta = {'source_span': fence.map, 'image': match[1]}
                fence.map = [image.map[0], token.map[1]]
                result[-5:] = [fence]
                continue
        result.append(token)
    return result


def diagram_paths(design: Path) -> list[Path]:
    """Select only the local SVGs linked to genuine diagram fences, never arbitrary Markdown paths."""
    text = design.read_text(encoding='utf-8')
    if 'diagrams/' not in text:
        return []
    paths = [design.parent / token.meta['image'] for token in diagram_tokens(markdown_tokens(text))
             if token.type == 'fence' and 'image' in token.meta]
    for path in paths:
        if path.parent.is_symlink() or path.is_symlink():
            raise ValueError(f'{path}: replace the symlink with a local diagram and rerun metadata')
    return paths


def prose_text(text: str) -> str:
    """Exclude comments and code blocks from prose-level reference checks."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    lines = text.splitlines()
    for token in markdown_tokens(text):
        if token.type in {"fence", "code_block"}:
            start, end = token.map
            lines[start:end] = [""] * (end - start)
    return "\n".join(lines)


def document_sections(text: str, *, template: bool = False) -> list[dict]:
    """Read top-level headings and each section's own tables, ignoring examples in code."""
    tokens = markdown_tokens(text)
    sections = []
    repeated = None
    optional = False
    for index, token in enumerate(tokens):
        if template and token.type == "html_block":
            marker = re.fullmatch(
                r"<!-- STRUCTURE: repeat min=([01]) -->\s*", token.content
            )
            if marker:
                repeated = int(marker.group(1))
            if token.content.strip() == '<!-- STRUCTURE: optional -->':
                optional = True
        if token.type == "heading_open" and token.level == 0:
            title = "".join(
                child.content
                for child in tokens[index + 1].children
                if child.type in {"text", "code_inline"}
            )
            intrinsic_repeat = title.startswith("BEH-[NAME]")
            sections.append(
                dict(
                    level=int(token.tag[1:]),
                    title=title,
                    line=token.map[0] + 1,
                    tables=0,
                    repeat=intrinsic_repeat or repeated is not None,
                    minimum=0 if optional else 1 if repeated is None else repeated,
                )
            )
            repeated = None
            optional = False
        elif token.type == "table_open" and token.level == 0:
            if not sections:
                sections.append(
                    dict(
                        level=0,
                        title="",
                        line=token.map[0] + 1,
                        tables=0,
                        repeat=False,
                        minimum=1,
                    )
                )
            sections[-1]["tables"] += 1
    return sections


def function_components(sections: list[dict]) -> list[list[dict]]:
    """Group each functional component with its own subsections and flows."""
    components = []
    in_functions = False
    for section in sections:
        if section['level'] == 1:
            in_functions = section['title'] == '功能说明'
        elif in_functions and section['level'] == 2:
            components.append([section])
        elif in_functions and components:
            components[-1].append(section)
    return components


def design_outline(sections: list[dict], expected: list[dict], errors: list[dict]) -> tuple[list[dict], list[dict]]:
    """Expand the template's complete component block once per named component."""
    reserved = {item['title'] for item in expected} | set(ARTIFACT_TEXT['contract']['sections'].values())
    components = function_components(sections)
    names = set()
    for component in components:
        heading = component[0]
        name = heading['title'].strip()
        if not name or name in names or name in reserved or name.startswith('BEH-'):
            errors.append(dict(error='功能说明中用唯一的二级组件名称，不用行为编号或保留标题。',
                               line=heading['line'], expected='## 组件名称', observed=name))
        names.add(name)
    blocks = function_components(expected)
    if len(blocks) != 1:
        raise ValueError('设计文档模板的“功能说明”须包含一个可重复的组件区块。')
    block = blocks[0]
    start = expected.index(block[0])
    expected = expected[:start] + block * max(1, len(components)) + expected[start + len(block):]
    chapter = ''
    outline = []
    for section in sections:
        title, level = section['title'], section['level']
        if level == 1:
            chapter = title
        custom = title.strip() and title not in reserved and not title.startswith('BEH-')
        if custom and level == 2 and chapter in {'概览', '软件配置', 'Corner Case', '性能指标要求'}:
            if chapter != '概览' or any(item['title'] == '术语与缩写' for item in outline):
                continue
        outline.append(section)
    return outline, expected


def validate_structure(text: str, module: str) -> list[dict]:
    """Match required headings/order and minimum table counts to the template."""
    expected = document_sections(TEMPLATE.read_text(encoding="utf-8"), template=True)
    observed = document_sections(text)
    errors = []
    observed, expected = design_outline(observed, expected, errors)
    title = f'**{module} 设计文档**'
    if not text.lstrip().startswith(title):
        errors.append(dict(error='Use the module title above the first chapter', expected=title, line=1))
    position = 0
    for section in expected:
        # Only bracketed template values vary; fixed titles and levels remain exact.
        title = section["title"].replace("[DUT]", module)
        parts = re.split(r"\[[^\]]+\]", title)
        pattern = r"[^\[\]\n]+".join(re.escape(part) for part in parts)
        count = 0
        while position < len(observed):
            current = observed[position]
            if current["level"] != section["level"] or not re.fullmatch(
                pattern, current["title"]
            ):
                break
            if current["tables"] < section["tables"]:
                errors.append(
                    dict(
                        error="table count is below the template minimum in this section",
                        line=current["line"],
                        section=current["title"],
                        expected_minimum=section["tables"],
                        observed=current["tables"],
                    )
                )
            position += 1
            count += 1
            if not section["repeat"]:
                break
        if count < section["minimum"]:
            current = observed[position] if position < len(observed) else None
            errors.append(
                dict(
                    error="heading missing, renamed, at the wrong level, or out of order",
                    expected={"level": section["level"], "title": title},
                    observed={key: current[key] for key in ("level", "title", "line")}
                    if current
                    else "end of document",
                )
            )
            break
    else:
        if position < len(observed):
            errors.append(
                dict(
                    error="extra heading outside a template repeat block",
                    observed=observed[position],
                )
            )
    for error in errors:
        error["next_action"] = (
            "Follow guide_doc/design_document_guide.md: restore the indicated title, heading order and required tables. Omit inapplicable optional chapters."
        )
    return errors


def template_version() -> str:
    """Read the authored design structure version independently of the JSON schema."""
    matches = re.findall(r"^> 模板结构版本：(v\d+\.\d+\.\d+)$", TEMPLATE.read_text(encoding="utf-8"), re.M)
    if len(matches) != 1:
        raise ValueError(f"{TEMPLATE.name}: expected one template structure version; reinstall the plugin")
    return matches[0]


def artifact_paths(
    root: Path, module: str, output_dir: str = "outputs"
) -> tuple[Path, Path, Path]:
    """Return the design, verification plan and quality report in reading order."""
    from .evidence import local_path, output_root

    folder = output_root(root, output_dir)
    _, design, plan, _ = model_files(module)
    return tuple(local_path(root, folder / name) for name in (design, plan, f"{module}_{QUALITY_TEMPLATE.name}"))


def scaffold_documents(root: Path, module: str, config: str, *, generic: bool = False,
                       output_dir: str = "outputs") -> dict:
    """Create missing authoring files only after validating this run's signed evidence."""
    validator = validate_generic_evidence if generic else validate_evidence
    validator(root, module, config, output_dir)
    folder = output_root(root, output_dir)
    if root.resolve() / output_dir != folder:
        raise ValueError(f"Use the original output directory, not a symbolic link: {output_dir}")
    template_version()
    _, design, _, _ = model_files(module)
    pending = {
        folder / design: design_scaffold(module, config),
        folder / f"{module}_{QUALITY_TEMPLATE.name}": (
            QUALITY_TEMPLATE.read_text(encoding="utf-8").replace('[DUT]', module).replace('[config]', config)
        ),
    }
    for path in pending:
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"Expected a regular document, not a link or directory: {path.name}")
    created, preserved = [], []
    for path, text in pending.items():
        name = str(path.relative_to(root))
        try:
            with path.open('x', encoding='utf-8') as handle:
                handle.write(text)
        except FileExistsError:
            if path.is_symlink() or not path.is_file():
                raise
            preserved.append(name)
        else:
            created.append(name)
    return {"ok": True, "created": created, "preserved": preserved}


def require_clean_output(root: Path, output_dir: str = "outputs") -> None:
    """Refuse a new run when its selected output directory contains any prior data."""
    from .evidence import output_root

    root = root.resolve()
    path = output_root(root, output_dir)
    # Do not read or follow old children while checking for an occupied run directory.
    occupied = next(path.iterdir(), None) is not None if path.is_dir() else (
        path.exists() or (root / output_dir).is_symlink()
    )
    if occupied:
        raise FileExistsError(
            "RTL2Spec generation stopped: existing output in "
            + output_dir
            + ". Ask the user to package/archive the previous documents, quality report "
            "and evidence, then clear this output directory or select a new --output and restart. "
            "Do not delete, overwrite or archive the files automatically."
        )


def port_row(port: dict, location: tuple[str, int], group: str, description: str, clock: str) -> str:
    """Render the same exact interface facts for both port drafting actions."""
    direction, width = port_shape(port).split('/', 1)
    path, line = location
    cells = (port['name'], group, description, f'{path}:{line}', direction, width, clock)
    return '| ' + ' | '.join(map(markdown_cell, cells)) + ' |'


def generate_port_scaffold(root: Path, module: str, config: str, *, generic: bool = False,
                           output_dir: str = "outputs") -> Path:
    """Generate a 端口明细 drafting aid from verified ports, leaving only prose to fill."""
    validator = validate_generic_evidence if generic else validate_evidence
    manifest, ports = validator(root, module, config, output_dir)
    definition = verified_definition(root, module, manifest) if 'interface_definition' in manifest else None
    signals = {signal.name: (interface.name, signal.role, signal.attributes.get('synchronous_to', interface.clock)) for interface in definition.interfaces
               for signal in interface.ports} if definition else {}
    locations = port_locations(root, module, ports, generic=generic, output_dir=output_dir)
    lines = ["", "# " + ARTIFACT_TEXT["ports_title"], ""]
    if definition:
        purposes = [interface for interface in definition.interfaces if interface.purpose is not None]
        if purposes:
            lines.extend([ARTIFACT_TEXT['purpose_instruction'], '', '| 逻辑接口 | 接口用途 |', '| --- | --- |'])
            for interface in purposes:
                lines.append(f'| {markdown_cell(interface.name)} | {markdown_cell(interface.purpose)} |')
            lines.append('')
        by_name = {port['name']: port for port in ports}
        ports = [by_name[name] for name in signals] + [port for port in ports if port['name'] not in signals]
    lines.extend([ARTIFACT_TEXT["ports_instruction"], "", "| " + " | ".join(ARTIFACT_TEXT["port_header"]) + " |",
                  "| " + " | ".join(["---"] * len(ARTIFACT_TEXT['port_header'])) + " |"])
    for port in ports:
        fields = signals.get(port['name'], ('TODO', 'TODO', 'TODO'))
        lines.append(port_row(port, locations[port['name']][0], *fields))
    if definition:
        header = ARTIFACT_TEXT['interface_contract_header']
        lines.extend(['', '| ' + ' | '.join(header) + ' |', '| ' + ' | '.join(['---'] * len(header)) + ' |'])
        for interface in definition.interfaces:
            for rule in interface.rules:
                cells = [markdown_cell(value) for value in contract_cells(interface, rule)]
                lines.append('| ' + ' | '.join([*cells, 'TODO']) + ' |')
        attributes = list(definition.signal_attributes())
        if attributes:
            header = ARTIFACT_TEXT['signal_attribute_header']
            lines.extend(['', '| ' + ' | '.join(header) + ' |', '| ' + ' | '.join(['---'] * len(header)) + ' |'])
            for attribute in attributes:
                cells = [markdown_cell(value) for value in (*attribute, '用户定义')]
                lines.append('| ' + ' | '.join([*cells, 'TODO']) + ' |')
    folder = local_path(root, output_root(root, output_dir) / "evidence")
    target = local_path(root, folder / "ports.md")
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def validate_port_mapping(value: object, location: str, *, rule: bool) -> None:
    """Check the fields of an ordered rule or exact-port override."""
    required = {'logical_interface', 'description', 'clock_domain'} | ({'match'} if rule else set())
    if not isinstance(value, dict) or value.keys() != required:
        raise ValueError(f'{location}: expected {sorted(required)}')
    for key, cell in value.items():
        if not isinstance(cell, str) or not cell.strip() or cell.splitlines() != [cell]:
            raise ValueError(f'{location}.{key}: expected a nonempty single-line string')
        if key != 'match' and ('`' in cell or '\\' in cell):
            raise ValueError(f'{location}.{key}: use plain text without backticks or backslashes')


def fill_port_table(root: Path, module: str, config: str, *, output_dir: str = 'outputs',
                    port_rules_file: str | None = None) -> dict:
    """Atomically replace the canonical signal port table from verified evidence."""
    from .contracts import SECTIONS, contract_rows
    from .expert_review import workspace_file
    from .interface_definitions import unique_object
    from .review import write_record

    root = root.resolve()
    manifest, ports = validate_evidence(root, module, config, output_dir, expected_schema=XIANGSHAN_SCHEMA_VERSION)
    definition = verified_definition(root, module, manifest)
    declared = {signal.name: (interface.name, signal.role, signal.attributes.get('synchronous_to', interface.clock))
                for interface in definition.interfaces for signal in interface.ports} if definition else {}
    user_interfaces = {interface.name for interface in definition.interfaces} if definition else set()
    rules_name = port_rules_file if port_rules_file is not None else f'{output_dir}/port_mapping.json'
    relative = Path(rules_name)
    if not relative.parts or relative.is_absolute() or '..' in relative.parts or '\\' in rules_name:
        raise ValueError(f'port_rules_file must be a workspace-relative POSIX path: {rules_name!r}')
    rules_path = local_path(root, rules_name)
    if port_rules_file is None and not rules_path.exists() and len(declared) == len(ports):
        data = {'rules': []}
    else:
        try:
            data = json.loads(rules_path.read_bytes(), object_pairs_hook=unique_object)
        except (OSError, ValueError) as exc:
            raise ValueError(f'{rules_name}: {exc}') from exc
    if (not isinstance(data, dict) or data.keys() - {'rules', 'overrides'}
            or not isinstance(data.get('rules'), list) or not isinstance(data.get('overrides', {}), dict)):
        raise ValueError(f'{rules_name}: expected a rules list and an optional overrides object')
    overrides = data.get('overrides', {})
    by_name = {port['name']: port for port in sorted(ports, key=lambda port: port['index'])}
    for name, override in overrides.items():
        if name not in by_name:
            raise ValueError(f'{rules_name}: unknown override port {name}')
        validate_port_mapping(override, f'{rules_name}:overrides[{name!r}]', rule=False)
    compiled = []
    for index, rule in enumerate(data['rules']):
        location = f'{rules_name}:rules[{index}]'
        validate_port_mapping(rule, location, rule=True)
        try:
            compiled.append((re.compile(rule['match']), rule))
        except re.error as exc:
            raise ValueError(f'{location}.match: invalid regex: {exc}') from exc

    target = workspace_file(root, f'{output_dir}/{module}_{TEMPLATE.name}')
    artifact = target.relative_to(root).as_posix()
    original = target.read_bytes()
    text = original.decode('utf-8')
    sections = document_sections(text)
    title = SECTIONS['ports']
    section = next((item for item in sections if item['title'] == title), None)
    if section is None:
        raise ValueError(f'{artifact}: missing {title} heading; run scaffold or restore the heading')
    heading_lines = [str(item['line']) for item in sections
                     if item['title'] == title and item['level'] == section['level']]
    if len(heading_lines) > 1:
        locations = ', '.join(heading_lines)
        raise ValueError(f'{artifact}:{locations}: ambiguous {title} headings; keep one canonical heading')
    lines = re.findall(r'[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+$', text)
    tokens = markdown_tokens(text)
    heading = next(token for token in tokens if token.type == 'heading_open' and token.map[0] == section['line'] - 1)
    start = heading.map[1]
    end = next((item['line'] - 1 for item in sections
                if item['line'] > section['line'] and item['level'] <= section['level']), len(lines))
    header = ARTIFACT_TEXT['port_header']
    header_lines = {row['line'] for row in markdown_rows(text) if row['header'] and row['cells'] == header}
    tables = [token for token in tokens if token.type == 'table_open' and token.level == 0
              and start <= token.map[0] < end and token.map[0] in header_lines]
    owner = next((item for item in reversed(sections) if item['line'] <= tables[0].map[0]), None) if tables else None
    if len(tables) > 1 or tables and owner is not section:
        locations = ', '.join(str(table.map[0] + 1) for table in tables)
        raise ValueError(f'{artifact}:{locations}: ambiguous signal port table; keep one canonical table directly under {title}')

    interfaces = {row['cells'][0] for row in contract_rows(text)['interfaces']}
    fields = ('logical_interface', 'description', 'clock_domain')
    groups = {}
    for name in (*declared, *(name for name in by_name if name not in declared)):
        override = overrides.get(name)
        if name in declared:
            cells = declared[name]
            if override:
                for key, expected in zip(fields, cells):
                    if key in override and override[key] != expected:
                        raise ValueError(f'{rules_name}: {name}/{cells[0]}.{key} conflicts with interfaces.json')
        else:
            mapping = override or next((rule for pattern, rule in compiled if pattern.search(name)), None)
            if mapping is None:
                raise ValueError(f'{rules_name}: unmatched port {name}')
            interface = mapping['logical_interface']
            if interface in user_interfaces:
                raise ValueError(f'{rules_name}: {name}.logical_interface cannot extend declared interface {interface!r}')
            cells = tuple(mapping[field] for field in fields)
        if cells[0] not in interfaces:
            raise ValueError(f'{artifact}: {name}.logical_interface {cells[0]!r} is absent from {SECTIONS["interfaces"]}')
        groups.setdefault(cells[0], []).append((name, cells))

    locations = port_locations(root, module, ports, output_dir=output_dir)
    rendered = ['| ' + ' | '.join(header) + ' |', '| ' + ' | '.join(['---'] * len(header)) + ' |']
    for group in groups.values():
        for name, mapping in group:
            rendered.append(port_row(by_name[name], locations[name][0], *mapping))
    eol_match = re.search(r'\r\n|\n|\r', lines[tables[0].map[0] if tables else start - 1])
    eol = eol_match.group() if eol_match else '\n'
    table_text = eol.join(rendered) + eol
    if tables:
        first, last = tables[0].map
        lines[first:last] = [table_text]
    else:
        lines[start:start] = [eol if eol_match else eol * 2, table_text, eol]
    updated = ''.join(lines)
    if updated != text:
        write_record(target, updated, expected_bytes=original)
    return {'ok': True, 'artifact': artifact, 'port_count': len(ports),
            'logical_interfaces': {name: len(group) for name, group in groups.items()}}


def port_locations(root: Path, module: str, ports: list[dict], *, generic: bool = False,
                   output_dir: str = "outputs") -> dict[str, list[tuple[str, int]]]:
    """Locate each port in verified RTL and equivalent captured/original source views."""
    from .verilog import strip_comments

    folder = f"{output_dir}/evidence"
    paths = [f"{folder}/{module}.sv"]
    source_map = None
    original_top = None
    if generic:
        paths = [f"{folder}/{module}.preprocessed.sv"]
        source_map = json.loads(local_path(root, f"{folder}/source_map.json").read_text(encoding="utf-8"))
        original_top = json.loads(local_path(root, f"{folder}/manifest.json").read_text(encoding="utf-8"))['rtl_source']
    result = {port['name']: [] for port in ports}
    for path in paths:
        text = strip_comments(local_path(root, path).read_text(encoding="utf-8"))
        declaration = re.search(rf"\bmodule\s+{re.escape(module)}\b", text)
        if declaration is None:
            continue
        end = re.search(r"\bendmodule\b", text[declaration.end():])
        body = text[declaration.end():declaration.end() + end.start()] if end else text[declaration.end():]
        for port in ports:
            name = port['name']
            if generic and isinstance(port.get('source_line'), int):
                ranges = [
                    (port.get('header_line', port['source_line']), port.get('header_end_line', port['source_line'])),
                    (port['source_line'], port.get('source_end_line', port['source_line'])),
                ]
                for line, end_line in ranges:
                    if not isinstance(line, int) or not isinstance(end_line, int) or not 1 <= line <= len(text.splitlines()) or end_line < line:
                        raise ValueError(f"Invalid AST source range for port {name}: {line}-{end_line}")
                    if source_map is not None and path == paths[0]:
                        for mapped_line in range(line, min(end_line, len(source_map)) + 1):
                            origin = source_map[mapped_line - 1]
                            result[name].append((origin['path'], origin['line']))
                            if origin['path'] == original_top:
                                result[name].append((f"{folder}/{module}.sv", origin['line']))
                    result[name].append((path, line))
                continue
            pattern = rf"(?<![\w$]){re.escape(name)}(?![\w$])"
            match = re.search(pattern, body)
            positions = {match.start()} if match else set()
            # Non-ANSI ports have both a header name and a body direction declaration.
            for part in re.finditer(r'\b(?:input|output|inout)\b[^;]*;', body):
                positions.update(part.start() + m.start() for m in re.finditer(pattern, part.group()))
            for position in sorted(positions):
                line = text.count("\n", 0, declaration.end() + position) + 1
                if source_map is not None and path == paths[0]:
                    origin = source_map[line - 1]
                    result[name].append((origin['path'], origin['line']))
                    if origin['path'] == original_top:
                        result[name].append((f"{folder}/{module}.sv", origin['line']))
                result[name].append((path, line))
    for name, locations in result.items():
        if not locations:
            raise ValueError(f"Cannot locate declared port {name} in the captured RTL")
    return result


MODEL_ANCHORS = re.compile(r'(?m)^(?:<a id="(?:overview|clock-reset|connections-[0-9a-f]+|(?:BEH|FEAT)-[A-Z0-9-]+)"></a>)+\n\n')


def model_navigation(text, model):
    """Attach reverse links to real headings without replacing any authored paragraphs."""

    source, _, _, trace = model_files(model.module)
    text = MODEL_ANCHORS.sub('', text)
    sections = document_sections(text)
    anchors = {"概览": ["overview"], "接口描述、时钟与复位": ["clock-reset"],
               "接口分组": [group_anchor("connections", group) for group in model.connections]}
    features = set(model.features)
    positions = {}
    for section in sections:
        title = section['title']
        if section['level'] == 4:
            match = re.match(r'BEH-[A-Z0-9]+(?:-[A-Z0-9]+)*', title)
            if not match or match.group() not in model.behaviors:
                continue
            name = match.group()
            feature = model.behaviors[name].feature
            keys = [name]
            while feature in features:
                features.remove(feature)
                keys.append(feature)
                feature = model.features[feature].parent
        else:
            keys = anchors.get(title, [])
        if keys:
            positions[section['line'] - 1] = keys
    for section in sections:
        if section['title'] == '功能说明':
            positions[section['line'] - 1] = sorted(features)
    lines = text.splitlines(keepends=True)
    for index, keys in positions.items():
        if keys:
            lines[index] = ''.join(map(marker, keys)) + '\n\n' + lines[index]
    links = f' · [机器记录]({source}) · [双向索引]({trace})'
    title = f'**{model.module} 设计文档**'
    return ''.join(lines).replace(links, '').replace(title, title + links, 1)


def update_metadata(
    root: Path,
    module: str,
    config: str,
    *,
    generic: bool = False,
    output_dir: str = "outputs",
) -> None:
    """Stamp authored documents without rewriting the generated verification plan."""
    from .figures import update_diagrams

    validator = validate_generic_evidence if generic else validate_evidence
    manifest, _ = validator(root, module, config, output_dir)
    paths = artifact_paths(root, module, output_dir)
    texts = [path.read_bytes().decode("utf-8") for path in paths]

    model = parse_model(local_path(root, paths[0].parent / f'{module}_model.yaml').read_text(encoding='utf-8'))
    texts[0] = model_navigation(texts[0], model)
    texts[0] = update_diagrams(paths[0].parent, texts[0], root=root, manifest=manifest)
    source_field = "source_baseline" if generic else "xiangshan_commit"
    values = {
        key: manifest[key]
        for key in ("module", "config", source_field, "rtl_sha256", "generation_status")
    }
    values["source_baseline"] = values[source_field]
    values.update(
        template_version=template_version(),
        date=date.today().isoformat(),
    )
    marker_values = {
        key: values[key]
        for key in ("module", "config", source_field, "rtl_sha256", "generation_status")
    }
    marker_values.update(template_version=values["template_version"], date=values["date"])
    marker = (
        "<!-- rtl2spec: "
        + json.dumps(marker_values, ensure_ascii=False, sort_keys=True)
        + " -->"
    )
    for index, text in enumerate(texts):
        if index == 1:
            continue
        lines = text.splitlines(keepends=True)
        source_records = {s["evidence_id"]: s for s in manifest["related_sources"]}
        for row in markdown_rows(text):
            cells = row["cells"]
            label = cells[0].strip("` ")
            updated = list(cells)
            # Only known value cells belong to this operation. Never rewrite prose hashes.
            field = next((key for key, labels in FIELDS.items() if label in labels), None)
            if field is not None and len(cells) in {2, 3}:
                value_index = len(cells) - 1
                value = str(values[field])
                old = cells[value_index]
                pattern = {
                    "template_version": r"v\d+\.\d+\.\d+",
                    "source_baseline": r"[0-9a-f]{40,64}",
                    "date": r"\d{4}-\d{2}-\d{2}",
                }.get(field, r"`[^`]*`")
                if re.search(pattern, old):
                    replacement = f"`{value}`" if pattern == r"`[^`]*`" else value
                    updated[value_index] = re.sub(pattern, lambda _: replacement, old, count=1)
                else:
                    updated[value_index] = value
            elif label in ARTIFACT_TEXT["rtl_hash_labels"] and len(cells) in {2, 3}:
                updated[-1] = f"`{values['rtl_sha256']}`"
            elif label == ARTIFACT_TEXT["rtl_evidence_label"] and len(cells) == 2:
                updated[1] = re.sub(r"SHA-256\s+`[0-9a-f]{64}`",
                                    lambda _: f"SHA-256 `{values['rtl_sha256']}`", cells[1])
            elif label in source_records and len(cells) == 5:
                updated[3] = re.sub(r"[0-9a-f]{64}", source_records[label]["sha256"], cells[3])
            if updated != cells:
                newline = "\r\n" if lines[row["line"]].endswith("\r\n") else "\n"
                lines[row["line"]] = "| " + " | ".join(updated) + " |" + newline
        text = "".join(lines)
        if index == 2:
            text = update_related_sources_report(
                text, manifest["related_sources"], dict(zip(paths[:2], texts[:2])), generic=generic
            )
        newline = "\r\n" if "\r\n" in text else "\n"
        if len(METADATA_RE.findall(text)) == 1:
            text = METADATA_RE.sub(lambda _: marker, text)
        else:
            text = METADATA_RE.sub("", text).rstrip() + newline * 2 + marker + newline
        texts[index] = text if text.startswith(("\n", "\r\n")) else newline + text
    for index in (0, 2):
        paths[index].write_text(texts[index], encoding="utf-8")
    print(
        "Updated document metadata; content and signoff conclusions require author review."
    )


def update_related_sources_report(
    text: str,
    related_sources: list[dict[str, object]],
    documents: dict[Path, str],
    *,
    generic: bool = False,
) -> str:
    """Replace the deterministic related-source section in the quality report."""
    rows = [
        RELATED_SOURCES_START,
        "",
        (
            "### Related source file references"
            if generic
            else "### Related module source references"
        ),
        "",
    ]
    if related_sources:
        rows.extend(
            [
                (
                    "The current document may cite these source files with the listed evidence IDs."
                    if generic
                    else "The current document may cite these modules with the listed evidence IDs."
                ),
                "",
                "| Evidence ID | Module | Source location | Source SHA-256 | Document references |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for source in related_sources:
            references = []
            for path, document_text in documents.items():
                numbers = [str(index) for index, line in enumerate(document_text.splitlines(), 1)
                           if source["evidence_id"] in line]
                if numbers:
                    references.append(f"{path.name} lines {', '.join(numbers)}")
            rows.append(
                "| {evidence_id} | {module} | `{path}:{line}` | `{sha256}` | {references} |".format(
                    references=", ".join(references) if references else "not cited yet",
                    **source,
                )
            )
    else:
        rows.append("No additional related module source was recorded for this generation.")
    rows.extend(["", RELATED_SOURCES_END])
    newline = "\r\n" if "\r\n" in text else "\n"
    block = newline.join(rows)
    pattern = re.compile(
        re.escape(RELATED_SOURCES_START) + r".*?" + re.escape(RELATED_SOURCES_END),
        re.S,
    )
    if pattern.search(text):
        return pattern.sub(block, text, count=1)
    return text.rstrip() + newline * 2 + block + newline
