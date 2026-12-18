"""Read evidence-linked design figures and render a bounded, offline SVG atlas."""

import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree as XML

from .architecture import IMAGE, architecture_svg
from .contracts import CONTRACT, bare_value, contract_rows, ids
from .documents import DIAGRAM_DETAILS, diagram_tokens, markdown_tokens
from .sketches import FONT_FAMILY, reference_sketches, sketch_fence, sketch_svg


FIG_ID = r'(?<![a-zA-Z0-9])FIG-[A-Z0-9]+(?:-[A-Z0-9]+)*'
FORMATS = {'mermaid': 'mmd', 'rtl-events': 'events.json', 'wavedrom': 'wave.json', 'xiangshan-arch': 'arch.json'}
CYCLE = re.compile(r'T(?:0|[1-9][0-9]?)')
CAPTION = re.compile(r'\[图 ([1-9][0-9]?) (.{1,20})\]\(#图示依据\) (.{1,60})')
CAPTION_NOISE = re.compile(r'(?<![a-zA-Z0-9])(?:FIG|P|E)-[A-Z0-9]|(?:条件|结论|依据)[:：]|[｜|<>\[\]`*\\\x00-\x1f]')
LABEL = r'[\w\u3000-\u303f\uff00-\uffef /+.，。：、（）()-]{1,40}'
NODE = rf'([A-Za-z][A-Za-z0-9_]{{0,31}})(?:\[({LABEL})\])?'
SVG = 'http://www.w3.org/2000/svg'


def export_enabled(cfg) -> bool:
    options = cfg.get_value('runtime_options', {}) if cfg is not None else {}
    if hasattr(options, 'as_dict'):
        options = options.as_dict()
    if not isinstance(options, dict):
        raise ValueError('runtime_options must be a YAML mapping')
    value = options.get('rtl2spec_export_figures', False)
    if type(value) is not bool:
        raise ValueError('runtime_options.rtl2spec_export_figures must be true or false (YAML boolean)')
    return value


@dataclass(frozen=True)
class Figure:
    identifier: str
    number: int
    title: str
    condition: str
    conclusion: str
    behaviors: frozenset[str]
    kind: str
    source: str
    line: int
    architecture: XML.Element | None = None


def flow_edges(source: str) -> tuple[str, dict, list]:
    """Parse the same restricted flowchart for both layout engines."""
    lines = [line.strip() for line in source.splitlines() if line.strip()]
    if not lines or lines[0] not in {'flowchart LR', 'flowchart TD'}:
        raise ValueError('use flowchart LR or flowchart TD')
    labels, edges = {}, []
    for line in lines[1:]:
        match = re.fullmatch(rf'{NODE}\s+-->\s*(?:\|({LABEL})\|\s*)?{NODE}', line)
        if not match:
            raise ValueError(f'use one A[名称] -->|用途| B[名称] edge per line: {line[:80]}')
        left, first, purpose, right, last = match.groups()
        for key, label in ((left, first), (right, last)):
            if key in labels and label and labels[key] not in (None, label):
                raise ValueError(f'conflicting labels for node {key}')
            labels[key] = label or labels.get(key)
        edges.append((left, right, purpose or ''))
    if not edges or len(edges) > 24 or len(labels) > 16:
        raise ValueError('use 1–24 edges and at most 16 nodes; split unrelated paths')
    direction = 'LR' if lines[0].endswith('LR') else 'TB'
    return direction, labels, edges


def flowchart(source: str) -> str:
    """Translate validated edges into a static Graphviz graph."""
    direction, labels, edges = flow_edges(source)
    dot = [f'digraph {{ rankdir={direction};', 'graph [bgcolor="white" pad="0.25" nodesep="0.45" ranksep="0.6"];',
           'node [shape=box style="rounded,filled" fillcolor="#eaf3f7" color="#28627b" fontname="sans-serif" margin="0.16,0.1"];',
           'edge [color="#435468" fontname="sans-serif" fontsize=12];']
    dot.extend(f'"{key}" [label="{label or key}"];' for key, label in labels.items())
    dot.extend(f'"{left}" -> "{right}" [label="{label}"];' for left, right, label in edges)
    return '\n'.join([*dot, '}'])


def timing_rows(kind: str, source: str) -> list:
    field = 'events' if kind == 'rtl-events' else 'signal'
    value = json.loads(source)
    if not isinstance(value, dict) or set(value) != {field} or not isinstance(value[field], list) or not 1 <= len(value[field]) <= 16:
        raise ValueError(f'expected a JSON object with 1–16 {field} rows')
    rows = value[field]
    if field == 'events':
        for row in rows:
            if (not isinstance(row, list) or len(row) != 3 or not all(isinstance(cell, str) and
                    re.fullmatch(LABEL, cell) for cell in row)):
                raise ValueError('each event must be [拍点或等待条件, 观察位置, 事件], plain text ≤40 characters')
        if all(CYCLE.fullmatch(row[0]) for row in rows):
            cycles = [int(row[0][1:]) for row in rows]
            if cycles != sorted(cycles):
                raise ValueError('order events by cycle')
    else:
        for row in rows:
            if (not isinstance(row, dict) or not isinstance(row.get('name'), str)
                    or not re.fullmatch(LABEL, row['name']) or not isinstance(row.get('wave'), str)
                    or not re.fullmatch(r'[01xz=-][01xz=.\-]{0,31}', row['wave'])):
                raise ValueError('use name and 1–32 wave cells; a hold (.) needs a preceding value')
            count = row['wave'].count('=')
            if count:
                data = row.get('data')
                if (set(row) != {'name', 'wave', 'data'} or re.search('[01]', row['wave'])
                        or not isinstance(data, list) or len(data) != count
                        or not all(isinstance(value, str) and value.strip() and len(value) <= 24
                                   and re.fullmatch(LABEL, value) for value in data)):
                    raise ValueError('bus/state rows use =, ., x, z or - and one plain data string (1–24 characters) per =')
            elif set(row) != {'name', 'wave'}:
                raise ValueError('only bus/state rows with = take data')
        if len({len(row['wave']) for row in rows}) != 1 or len({row['name'] for row in rows}) != len(rows):
            raise ValueError('use unique signal names and equal numbers of sampling slots')
    return rows


def wave_cells(row: dict):
    """Expand holds identically for the SVG and Markdown timing table."""
    data = iter(row.get('data', []))
    state = value = None
    for cell in row['wave']:
        if cell != '.':
            state = cell
            value = next(data) if cell == '=' else cell
        yield state, value


def figure_kind(token) -> str | None:
    for item in (token, *(token.children or [])):
        if item.type == 'image' or (item.type in {'html_inline', 'html_block'} and
                re.search(r'<\s*(?:img|svg|picture|object|embed|iframe)\b', item.content, re.I)):
            raise ValueError('place an evidence-linked figure fence in the design and reference its FIG- ID in the plan')
    if token.type != 'fence':
        return None
    info = token.info.strip().split()
    if not info or info[0].lower() not in FORMATS:
        return None
    if len(info) != 1 or info[0] not in FORMATS:
        raise ValueError(f'line {token.map[0]+1}: use the exact figure fence name {info[0].lower()}')
    return info[0]


def figure_index(lines: list[str], tokens) -> list[dict]:
    """Read just the figure appendix, not the potentially large port catalogue."""
    headings = [(token.map[0], tokens[index + 1].content) for index, token in enumerate(tokens)
                if token.type == 'heading_open' and token.level == 0]
    positions = [index for index, (_, title) in enumerate(headings) if title == CONTRACT['sections']['figures']]
    if not positions:
        return []
    first = positions[0]
    start = headings[first][0]
    end = headings[first + 1][0] if first + 1 < len(headings) else len(lines)
    rows = contract_rows('\n'.join(lines[start:end]))['figures']
    if len(positions) != 1 or not rows:
        raise ValueError(f'line {start+1}: 按模板填写一份“图示依据”表，没有正式图时删除该节。')
    return rows


def read_caption(lines: list[str], tokens, index: int, number: int) -> tuple[int, str, str]:
    """Require a single linked caption paragraph directly after the diagram."""
    end = tokens[index].map[1]
    if end < len(lines) and not lines[end].strip():
        end += 1
    paragraph = tokens[index + 1] if index + 1 < len(tokens) else None
    caption = CAPTION.fullmatch(lines[end]) if end < len(lines) else None
    if (caption and int(caption[1]) == number and paragraph and paragraph.type == 'paragraph_open'
            and paragraph.map == [end, end+1] and all(value == value.strip() and not CAPTION_NOISE.search(value)
            and re.search('[\u4e00-\u9fff]', value) and not bare_value(value) for value in caption.groups()[1:])):
        return end, caption[2], caption[3]
    raise ValueError(f'line {end+1}: 图下单独一行写 [图 {number} 中文图名](#图示依据) 一句读图要点。图名不超过 20 字，说明不超过 60 字，不列字段或编号。')


def design_figures(text: str, tokens, plan: str, *, root: Path | None = None, manifest: dict | None = None) -> list[Figure]:
    """Bind each figure to evidence, its caption and the relevant document section."""
    from .review import behavior_ids

    tokens = diagram_tokens(tokens)
    figures = []
    lines = text.splitlines()
    rows = figure_index(lines, tokens)
    behaviors = set(behavior_ids(text)) if rows else set()
    has_base = (root is not None and manifest and manifest.get('xiangshan_commit')
                and (root/'third_party/XiangShan'/IMAGE).is_file())
    registry = contract_rows(plan) if rows or has_base else {}
    evidence = {row['cells'][0] for row in registry.get('evidence', [])}
    identifiers, captions = set(), set()
    chapter = section = ''
    located = False
    location_gap = False
    for index, token in enumerate(tokens):
        if token.type == 'heading_open' and not token.level:
            section = tokens[index+1].content
            if token.tag == 'h1':
                chapter = section
        appendix = chapter == '附录'
        in_location = (chapter, section) == ('概览', '系统位置')
        if token.type == 'inline' and token.map and token.map[0] not in captions:
            if in_location and 'OPEN-LOCATION' in ids(token.content, 'OPEN'):
                location_gap = True
            if CAPTION.fullmatch(token.content) or (not appendix and re.search(FIG_ID, token.content)):
                raise ValueError(f'line {token.map[0]+1}: 图注应紧跟图源，图 ID 只写在附录“图示依据”。')
        kind = figure_kind(token)
        if not kind:
            continue
        number = len(figures) + 1
        line = token.map[0] + 1
        if appendix or token.level or number > 32 or len(token.content.encode()) > 8192:
            raise ValueError(f'line {line}: 正式图用正文顶层围栏，全篇最多 32 张，每张不超过 8 KiB。')
        end, title, conclusion = read_caption(lines, tokens, index, number)
        label = f'图 {number} {title}'
        if number > len(rows) or rows[number-1]['cells'][0] != label or rows[number-1]['raw_count'] != 5:
            raise ValueError(f'line {line}: 在附录“图示依据”第 {number} 行按模板登记“{label}”。')
        _, identifier, condition, related, sources = rows[number-1]['cells']
        if not re.fullmatch(FIG_ID, identifier) or identifier in identifiers or len(identifier) > 64:
            raise ValueError(f'{label}: 在“图示依据”填写唯一的 FIG- 图 ID，最多 64 字符。')
        if bare_value(condition) or len(condition) > 180 or re.search(r'[<>\[\]`\\\x00-\x1f]', condition):
            raise ValueError(f'{label}: 在“图示依据”用不超过 180 字的纯文本说明适用条件与范围。')
        for field, known, prefix in ((related, behaviors, 'P'), (sources, evidence, 'E')):
            refs = field.split('、')
            if len(set(refs)) != len(refs) or not set(refs) <= known:
                raise ValueError(f'{label}: “图示依据”须引用已定义的 {prefix}-*，用顿号分隔且不重复。')
        drawing = None
        try:
            if kind == 'mermaid':
                _, nodes, _ = flow_edges(token.content)
                if has_base and in_location:
                    target = re.compile(rf'(?<![a-zA-Z0-9_]){re.escape(manifest["module"])}(?![a-zA-Z0-9_])')
                    located |= any(target.search(name or key) for key, name in nodes.items())
            elif kind == 'xiangshan-arch':
                if not in_location or any(item.kind == kind for item in figures):
                    raise ValueError('在概览的“系统位置”放一张香山架构定位图，多个区域合并标注。')
                drawing = architecture_svg(root, manifest, token.content, tokens)
                located = True
            else:
                timing_rows(kind, token.content)
        except (ValueError, RecursionError) as exc:
            raise ValueError(f'{label} at line {line}: {exc}') from exc
        figure = Figure(identifier, number, title, condition, conclusion, frozenset(related.split('、')),
                        kind, token.content, line, drawing)
        identifiers.add(figure.identifier)
        captions.add(end)
        figures.append(figure)
    if len(rows) != len(figures):
        raise ValueError(f'“图示依据”第 {len(figures)+1} 行没有对应的正式图，请删除多余行或补齐正文图源和图注。')
    if has_base and not located and not (location_gap and any(
            row['cells'][0] == 'OPEN-LOCATION' and row['cells'][4] in {'Open', 'Deferred'} for row in registry['open'])):
        raise ValueError('请在概览“系统位置”用 xiangshan-arch 标注功能区或用 mermaid 重绘并标明目标模块名。'
                         '无法核实位置时在该节说明 OPEN-LOCATION，并在验证计划登记为 Open 或 Deferred。')
    return figures


def check_plan(tokens, figures: list[Figure]) -> None:
    known = {figure.identifier for figure in figures}
    for token in tokens:
        if sketch_fence(token):
            raise ValueError('keep the reference sketch beside its design handoff; cite only its OPEN- item as a dependency in the plan')
        if figure_kind(token):
            raise ValueError('keep the figure in the design document; cite its FIG- ID and sampling rule in the plan')
        if token.type == 'inline':
            missing = set(re.findall(FIG_ID, token.content)) - known
            if missing:
                raise ValueError(f'undefined design figure in verification plan: {sorted(missing)}')


def timing_svg(figure: Figure) -> XML.Element:
    rows = timing_rows(figure.kind, figure.source)
    svg = XML.Element('svg')

    def label(left, top, text, color='#19364b', size=16):
        XML.SubElement(svg, 'text', x=str(left), y=str(top), fill=color,
                       **{'font-family': FONT_FAMILY, 'font-size': str(size)}).text = text

    def line(left, top, right, bottom, color='#c6d4df', stroke=1):
        XML.SubElement(svg, 'line', x1=str(left), y1=str(top), x2=str(right), y2=str(bottom),
                       stroke=color, **{'stroke-width': str(stroke)})

    height = 74 + 44 * len(rows)
    if figure.kind == 'rtl-events' and all(CYCLE.fullmatch(row[0]) for row in rows):
        cycles = [int(row[0][1:]) for row in rows]
        contiguous = cycles[-1] - cycles[0] < 16
        ticks = list(range(cycles[0], cycles[-1]+1)) if contiguous else sorted(set(cycles))
        first = max(130, max(len(row[1]) for row in rows)*17 + 40)
        detail = first + (len(ticks)-1)*52 + 42
        width = max(680, detail + max(len(row[2]) for row in rows)*17 + 36)
        label(20, 30, '观察位置', size=14)
        label(detail, 30, '可观察事件', size=14)
        for column, cycle in enumerate(ticks):
            left = first + column*52
            label(left-9, 29, f'T{cycle}', size=14)
            line(left, 38, left, height-38)
        for index, (cycle, (_, observer, event)) in enumerate(zip(cycles, rows)):
            top = 60 + index*44
            label(20, top+5, observer)
            line(first-16, top, detail-22, top, '#dce4e7')
            XML.SubElement(svg, 'circle', cx=str(first+ticks.index(cycle)*52), cy=str(top), r='6', fill='#14677a')
            label(detail, top+5, event)
        legend = '每列一拍；空格表示未标注事件，不代表低电平。' if contiguous else '仅列有观察点的拍，不按列距推算延迟。'
        label(20, height-10, '圆点表示该拍事件。' + legend, size=13)
    elif figure.kind == 'rtl-events':
        observer = max(100, max(len(row[0]) for row in rows) * 17 + 42)
        event = observer + max(148, max(len(row[1]) for row in rows) * 17 + 32)
        width = max(620, event + max(len(row[2]) for row in rows) * 17 + 40)
        for left, title in ((22, '拍点 / 条件'), (observer, '观察位置'), (event, '可观察事件')):
            label(left, 32, title, '#476478', 14)
        for index, row in enumerate(rows):
            top = 65 + 44 * index
            line(18, top-23, width-18, top-23)
            for left, cell in zip((22, observer, event), row):
                label(left, top, cell)
        label(20, height-10, '仅列所示事件；行距不代表时间，未标拍点不代表低电平。', size=13)
    else:
        start = max(120, max(len(row['name']) for row in rows) * 17 + 32)
        slots = len(rows[0]['wave'])
        pitch = max([48] + [24 + sum(9 if char.isascii() else 15 for char in value)
                            for row in rows for value in row.get('data', [])])
        width = max(500, start + slots*pitch + 24)
        for slot in range(slots):
            left = start + slot*pitch
            label(left+8, 25, f'T{slot}', size=13)
            line(left, 32, left, height-34)
        for index, row in enumerate(rows):
            top = 46 + 44 * index
            label(18, top+10, row['name'])
            previous = None
            for slot, (state, value) in enumerate(wave_cells(row)):
                left = start + slot*pitch
                level = top + (18 if state == '0' else 0)
                if state == '=':
                    XML.SubElement(svg, 'path', d=f'M{left} {top+9} l6 -12 h{pitch-12} l6 12 -6 12 h-{pitch-12} Z',
                                   fill='#eaf3f7', stroke='#14677a')
                    label(left+10, top+14, value, size=14)
                elif state in 'xz-':
                    label(left+14, top+12, {'x': '×', 'z': 'Z', '-': '—'}[state], '#687c89')
                else:
                    line(left, level, left+pitch, level, '#14677a', 3)
                    if previous in ('0', '1') and state != previous:
                        line(left, top, left, top+18, '#14677a', 3)
                previous = state
        symbols = ''.join(row['wave'] for row in rows)
        legend = ''.join(note for key, note in (('x', '×：电平未知。'), ('z', 'Z：高阻。'), ('-', '—：不判定。')) if key in symbols)
        label(18, height-10, legend + '相邻列为等长采样时隙。', size=13)
    svg.set('viewBox', f'0 0 {width} {height}')
    return svg


def captioned_svg(drawing: XML.Element, figure: Figure) -> bytes:
    _, _, drawing_width, drawing_height = map(float, drawing.attrib['viewBox'].split())
    width = max(760, int(drawing_width) + 32)
    canvas = XML.Element(f'{{{SVG}}}svg', role='img', **{'aria-labelledby': 'title description'})
    XML.SubElement(canvas, 'title', id='title').text = figure.title
    XML.SubElement(canvas, 'desc', id='description').text = f'{figure.condition.rstrip("。")}。{figure.conclusion}'
    XML.SubElement(canvas, 'rect', width='100%', height='100%', fill='white')
    XML.SubElement(canvas, 'text', x='22', y='34', fill='#173848',
                   **{'font-size': '21', 'font-family': FONT_FAMILY}).text = figure.title
    if figure.kind in {'rtl-events', 'wavedrom'}:
        XML.SubElement(canvas, 'text', x=str(width-22), y='34', fill='#41576a',
                       **{'font-size': '14', 'font-family': FONT_FAMILY, 'text-anchor': 'end'}).text = 'RTL 推导，非实测'
    top = 48
    for label in drawing.iter(f'{{{SVG}}}text'):
        label.set('font-family', FONT_FAMILY)
    drawing.set('x', str(int((width - drawing_width) / 2)))
    drawing.set('y', str(top))
    drawing.set('width', str(drawing_width))
    drawing.set('height', str(drawing_height))
    canvas.append(drawing)
    top += int(drawing_height)
    canvas.set('viewBox', f'0 0 {width} {top+18}')
    canvas.set('width', str(width))
    canvas.set('height', str(top+18))
    XML.register_namespace('', SVG)
    return XML.tostring(canvas, encoding='utf-8', xml_declaration=True)


def edge_svg(source: str) -> XML.Element:
    """Draw each directed connection explicitly when automatic graph layout is unavailable."""
    _, labels, edges = flow_edges(source)
    routes = [(labels[left] or left, purpose, labels[right] or right) for left, right, purpose in edges]
    widths = [max(184, 48 + 16 * max(map(len, column))) for column in zip(*routes)]
    drawing = XML.Element('svg', viewBox=f'0 0 {sum(widths)} {len(routes)*62}')
    for index, route in enumerate(routes):
        center = 31 + 62*index
        start = 0
        for column, (label, width) in enumerate(zip(route, widths)):
            if column == 1:
                XML.SubElement(drawing, 'path', d=f'M{start} {center+8} h{width} l-10 -5 m10 5 l-10 5',
                               fill='none', stroke='#28627b', **{'stroke-width': '2'})
            else:
                XML.SubElement(drawing, 'rect', x=str(start+1), y=str(center-22), width=str(width-2),
                               height='44', rx='6', fill='#eaf3f7', stroke='#28627b')
            XML.SubElement(drawing, 'text', x=str(start+width//2), y=str(center+(-2 if column == 1 else 5)),
                           fill='#173848', **{'text-anchor': 'middle', 'font-family': FONT_FAMILY}).text = label
            start += width
    return drawing


def figure_svg(figure: Figure, *, inline: bool = False) -> bytes:
    """Render a validated figure without requiring any browser-side diagram plug-in."""
    if figure.architecture is not None:
        return captioned_svg(figure.architecture, figure)
    if figure.kind != 'mermaid':
        return captioned_svg(timing_svg(figure), figure)
    executable = shutil.which('dot')
    if not executable and inline:
        return captioned_svg(edge_svg(figure.source), figure)
    if not executable:
        raise ValueError(f'{figure.identifier}: offline flowchart export needs Graphviz dot on PATH; install it and rerun finalize')
    try:
        rendered = subprocess.run([executable, '-Tsvg'], input=flowchart(figure.source).encode(),
                                  capture_output=True, timeout=20, check=True)
        svg = XML.fromstring(rendered.stdout)
    except (OSError, subprocess.SubprocessError, XML.ParseError) as exc:
        raise ValueError(f'{figure.identifier}: SVG rendering failed; check Graphviz and retry') from exc
    if svg.tag != f'{{{SVG}}}svg' or not svg.findall(f'.//{{{SVG}}}path'):
        raise ValueError(f'{figure.identifier}: dot did not render an SVG graph; check Graphviz and retry')
    return captioned_svg(svg, figure)


def update_diagrams(folder: Path, design: str, plan: str, *, check: bool = False,
                    root: Path | None = None, manifest: dict | None = None) -> str:
    """Materialize local previews during metadata, or verify every link and byte without writing."""
    tokens = markdown_tokens(design)
    if not any(token.type == 'fence' and (figure_kind(token) or sketch_fence(token)) for token in tokens):
        return design
    figures = design_figures(design, tokens, plan, root=root, manifest=manifest)
    sketches = reference_sketches(design, tokens, plan)
    return inline_diagrams(folder, design, tokens, figures, sketches, check=check)


def inline_diagrams(folder: Path, design: str, tokens, figures, sketches, *, check: bool) -> str:
    """Bind already validated diagram sources to their adjacent image, preserving surrounding Markdown."""
    blocks = [token for token in diagram_tokens(tokens) if token.type == 'fence'
              and (figure_kind(token) or sketch_fence(token))]
    if not blocks:
        return design
    figure_iter = iter(figures)
    sketch_iter = enumerate(sketches, 1)
    newline = '\r\n' if '\r\n' in design else '\n'
    lines = design.splitlines(keepends=True)
    assets = {}
    replacements = []
    for token in blocks:
        if sketch_fence(token):
            number, sketch = next(sketch_iter)
            filename = f'diagrams/sketch-{number:02d}.svg'
            label = f'未核验参考草图 {number}'
            data = sketch_svg(sketch)
        else:
            figure = next(figure_iter)
            filename = f'diagrams/{figure.number:02d}.svg'
            label = f'图 {figure.number} {figure.title}'
            data = figure_svg(figure, inline=True)
        path = folder / filename
        if path.parent.is_symlink() or path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f'{path}: use a local regular file without symlinks and rerun metadata')
        start, end = token.map
        first, last = token.meta.get('source_span', token.map)
        source = ''.join(lines[first:last]).rstrip('\r\n')
        image = f'![{label}]({filename})'
        block = (newline*2).join([image, DIAGRAM_DETAILS, source, '</details>']) + newline
        if start and lines[start-1].strip():
            block = newline + block
        if end < len(lines) and lines[end].strip():
            block += newline
        if check:
            if (block != ''.join(lines[start:end]) or not path.is_file() or path.read_bytes() != data):
                raise ValueError(f'line {start+1}: {filename} 与图源不一致或缺失，核对图源后重跑 metadata/generic_metadata。')
        else:
            replacements.append((start, end, block))
            assets[path] = data
    for path, data in assets.items():
        path.parent.mkdir(exist_ok=True)
        if path.is_file() and path.read_bytes() == data:
            continue
        with tempfile.TemporaryDirectory(dir=path.parent) as staging:
            staged = Path(staging) / path.name
            staged.write_bytes(data)
            staged.replace(path)
    for start, end, block in reversed(replacements):
        lines[start:end] = [block]
    return ''.join(lines)


def atlas(design: str, plan: str, *, include_formal: bool = True, design_path: str | None = None,
          root: Path | None = None, manifest: dict | None = None) -> dict[str, bytes]:
    """Export only figure assets and their index, linking to the accepted design when packaged."""
    tokens = markdown_tokens(design)
    figures = design_figures(design, tokens, plan, root=root, manifest=manifest)
    sketches = reference_sketches(design, tokens, plan)
    files = {}
    index = ['\n# 设计图册\n', '各图均由已验收的设计文档生成；图示不是仿真记录。\n']
    for figure in figures if include_formal else []:
        source_name = f'{figure.identifier}.{FORMATS[figure.kind]}'
        files[f'figures/{source_name}'] = figure.source.encode()
        files[f'figures/{figure.identifier}.svg'] = figure_svg(figure)
        label = f'图 {figure.number}'
        if design_path:
            label = f'[{label}](../{quote(design_path)}#图示依据)'
        index.append(f'![{figure.title}]({figure.identifier}.svg)\n\n{label} {figure.conclusion} [查看图源]({source_name})\n')
    if sketches:
        index.extend(['## 专家参考草图（未核验，非实测）\n', '虚线表示待核问题；这些草图不计入正式设计图数。\n'])
        for number, sketch in enumerate(sketches, 1):
            name = f'sketches/{number:02d}-{sketch.open_id}'
            files[f'figures/{name}.svg'] = sketch_svg(sketch)
            files[f'figures/{name}.txt'] = sketch.source.encode()
            index.extend([f'### {sketch.open_id}：{sketch.title}\n',
                          f'![未核验参考草图]({name}.svg) · [查看文字图源]({name}.txt)\n'])
    if not figures and not sketches:
        index.append('本设计文档未使用图，详情见正文。\n')
    if include_formal or sketches:
        files['figures/README.md'] = ('\n'.join(index)).encode()
    return files
