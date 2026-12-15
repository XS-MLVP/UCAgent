"""Read evidence-linked design figures and render a bounded, offline SVG atlas."""

import json
import re
import shutil
import subprocess
import textwrap
from dataclasses import dataclass
from xml.etree import ElementTree as XML

from .contracts import contract_rows
from .documents import markdown_tokens
from .sketches import reference_sketches, sketch_fence, sketch_svg


FIG_ID = r'FIG-[A-Z0-9]+(?:-[A-Z0-9]+)*'
REFERENCE = r'(?:P|E)-[A-Z0-9]+(?:-[A-Z0-9]+)*'
FORMATS = {'mermaid': 'mmd', 'rtl-events': 'events.json', 'wavedrom': 'wave.json'}
CYCLE = re.compile(r'T(?:0|[1-9][0-9]?)')
CAPTION = re.compile(rf'({FIG_ID})｜([^｜]+)｜条件：([^｜]+)｜结论：([^｜]+)｜依据：({REFERENCE}(?:, {REFERENCE})+)')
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
    title: str
    condition: str
    conclusion: str
    references: str
    kind: str
    source: str
    line: int


def flowchart(source: str) -> str:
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
    dot = [f'digraph {{ rankdir={direction};', 'graph [bgcolor="white" pad="0.25" nodesep="0.45" ranksep="0.6"];',
           'node [shape=box style="rounded,filled" fillcolor="#eaf3f7" color="#28627b" fontname="sans-serif" margin="0.16,0.1"];',
           'edge [color="#435468" fontname="sans-serif" fontsize=10];']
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
            if (not isinstance(row, dict) or set(row) != {'name', 'wave'} or not isinstance(row['name'], str)
                    or not re.fullmatch(LABEL, row['name']) or not isinstance(row['wave'], str)
                    or not re.fullmatch(r'[01x][01x.]{0,31}', row['wave'])):
                raise ValueError('each signal needs name and wave: first cell 0/1/x, then 0/1/x/.')
        if len({len(row['wave']) for row in rows}) != 1 or len({row['name'] for row in rows}) != len(rows):
            raise ValueError('use unique signal names and equal numbers of sampling slots')
    return rows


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


def design_figures(text: str, tokens) -> list[Figure]:
    from .review import behavior_ids

    figures = []
    lines = text.splitlines()
    identifiers, captions = set(), set()
    for token in tokens:
        kind = figure_kind(token)
        if not kind:
            continue
        end = token.map[1]
        if end < len(lines) and not lines[end].strip():
            end += 1
        caption = CAPTION.fullmatch(lines[end]) if end < len(lines) else None
        if not caption or token.level or len(figures) >= 32 or len(token.content.encode()) > 8192:
            raise ValueError(f'line {token.map[0]+1}: use a top-level figure and its FIG- caption from guide_doc/design_document_guide.md (max 32 figures, 8 KiB each)')
        figure = Figure(*caption.groups(), kind, token.content, token.map[0] + 1)
        if figure.identifier in identifiers or len(figure.identifier) > 64:
            raise ValueError(f'duplicate or oversized figure ID: {figure.identifier}')
        if any(not item.strip() or len(item) > 180 or re.search(r'[<>\[\]`\\\x00-\x1f]', item)
               for item in (figure.title, figure.condition, figure.conclusion)):
            raise ValueError(f'{figure.identifier}: use plain text for title, condition and conclusion')
        try:
            if figure.kind == 'mermaid':
                flowchart(figure.source)
            else:
                timing_rows(figure.kind, figure.source)
        except (ValueError, RecursionError) as exc:
            raise ValueError(f'{figure.identifier} at line {token.map[0]+1}: {exc}') from exc
        identifiers.add(figure.identifier)
        captions.add(end)
        figures.append(figure)
    for token in tokens:
        if token.type == 'inline' and token.map and CAPTION.fullmatch(token.content) and token.map[0] not in captions:
            raise ValueError(f'line {token.map[0]+1}: caption without a supported figure fence')
    if figures:
        known = set(behavior_ids(text)) | {row['cells'][0] for row in contract_rows(text)['evidence']}
        for figure in figures:
            refs = figure.references.split(', ')
            if set(refs) - known or not all(any(ref.startswith(prefix) for ref in refs) for prefix in ('P-', 'E-')):
                raise ValueError(f'{figure.identifier}: cite defined behavior and evidence IDs; got {figure.references}')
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
                       **{'font-family': 'sans-serif', 'font-size': str(size)}).text = text

    def line(left, top, right, bottom, color='#c6d4df', stroke=1):
        XML.SubElement(svg, 'line', x1=str(left), y1=str(top), x2=str(right), y2=str(bottom),
                       stroke=color, **{'stroke-width': str(stroke)})

    height = 114 + 44 * len(rows)
    if figure.kind == 'rtl-events' and all(CYCLE.fullmatch(row[0]) for row in rows):
        cycles = [int(row[0][1:]) for row in rows]
        contiguous = cycles[-1] - cycles[0] < 16
        ticks = list(range(cycles[0], cycles[-1]+1)) if contiguous else sorted(set(cycles))
        first = max(130, max(len(row[1]) for row in rows)*17 + 40)
        detail = first + (len(ticks)-1)*52 + 42
        width = max(680, detail + max(len(row[2]) for row in rows)*17 + 36)
        label(20, 32, '单事务事件 · RTL 推导示意，非实测波形', size=20)
        label(20, 70, '观察位置', size=14)
        label(detail, 70, '可观察事件', size=14)
        for column, cycle in enumerate(ticks):
            left = first + column*52
            label(left-9, 69, f'T{cycle}', size=14)
            line(left, 78, left, height-38)
        for index, (cycle, (_, observer, event)) in enumerate(zip(cycles, rows)):
            top = 100 + index*44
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
        label(20, 32, '单事务事件顺序 · RTL 推导示意，非实测波形', size=20)
        for left, title in ((22, '拍点 / 条件'), (observer, '观察位置'), (event, '可观察事件')):
            label(left, 72, title, '#476478', 14)
        for index, row in enumerate(rows):
            top = 105 + 44 * index
            line(18, top-23, width-18, top-23)
            for left, cell in zip((22, observer, event), row):
                label(left, top, cell)
        label(20, height-10, '仅列所示事件；行距不代表时间，未标拍点不代表低电平。', size=13)
    else:
        start = max(120, max(len(row['name']) for row in rows) * 17 + 32)
        slots = len(rows[0]['wave'])
        width = max(500, start + slots*42 + 24)
        label(20, 32, '逐拍电平 · RTL 推导示意，非实测波形', size=20)
        for slot in range(slots):
            left = start + slot*42
            label(left+8, 65, f'T{slot}', size=13)
            line(left, 72, left, height-34)
        for index, row in enumerate(rows):
            top = 86 + 44 * index
            label(18, top+10, row['name'])
            previous = None
            for slot, cell in enumerate(row['wave']):
                state = previous if cell == '.' else cell
                left = start + slot*42
                level = top + (18 if state == '0' else 0)
                if state == 'x':
                    label(left+14, top+12, '×', '#687c89')
                else:
                    line(left, level, left+42, level, '#14677a', 3)
                    if previous in ('0', '1') and state != previous:
                        line(left, top, left, top+18, '#14677a', 3)
                previous = state
        label(18, height-10, '×：电平未知；相邻列为等长采样时隙。', size=13)
    svg.set('viewBox', f'0 0 {width} {height}')
    return svg


def captioned_svg(drawing: XML.Element, figure: Figure) -> bytes:
    _, _, drawing_width, drawing_height = map(float, drawing.attrib['viewBox'].split())
    width = max(760, int(drawing_width) + 32)
    canvas = XML.Element(f'{{{SVG}}}svg', role='img', **{'aria-labelledby': 'title description'})
    XML.SubElement(canvas, 'title', id='title').text = f'{figure.identifier} · {figure.title}'
    XML.SubElement(canvas, 'desc', id='description').text = f'{figure.condition}。{figure.conclusion}。{figure.references}'
    XML.SubElement(canvas, 'rect', width='100%', height='100%', fill='white')
    top = 6

    def paragraph(text, size, color):
        nonlocal top
        for part in textwrap.wrap(text, width=max(1,(width-48)//size), break_on_hyphens=False):
            top += size + 7
            XML.SubElement(canvas, 'text', x='22', y=str(top), fill=color,
                           **{'font-size': str(size), 'font-family': 'sans-serif'}).text = part

    paragraph(figure.identifier, 13, '#466c7b')
    paragraph(figure.title, 21, '#173848')
    paragraph(f'条件：{figure.condition}', 15, '#41576a')
    top += 14
    drawing.set('x', '16')
    drawing.set('y', str(top))
    drawing.set('width', str(drawing_width))
    drawing.set('height', str(drawing_height))
    canvas.append(drawing)
    top += int(drawing_height) + 4
    paragraph(f'结论：{figure.conclusion}', 15, '#173848')
    paragraph(f'依据：{figure.references}', 12, '#41576a')
    canvas.set('viewBox', f'0 0 {width} {top+18}')
    XML.register_namespace('', SVG)
    return XML.tostring(canvas, encoding='utf-8', xml_declaration=True)


def atlas(design: str, *, include_formal: bool = True) -> dict[str, bytes]:
    tokens = markdown_tokens(design)
    figures = design_figures(design, tokens) if include_formal else []
    sketches = reference_sketches(design, tokens)
    if not include_formal and not sketches:
        return {}
    files = {}
    index = ['\n# 设计图册\n', '各图均由已验收的设计文档生成；图示不是仿真记录。\n']
    for figure in figures:
        if figure.kind == 'mermaid':
            executable = shutil.which('dot')
            if not executable:
                raise ValueError(f'{figure.identifier}: offline flowchart export needs Graphviz dot on PATH; install it and rerun finalize')
            try:
                rendered = subprocess.run([executable, '-Tsvg'], input=flowchart(figure.source).encode(),
                                          capture_output=True, timeout=20, check=True)
                svg = XML.fromstring(rendered.stdout)
            except (OSError, subprocess.SubprocessError, XML.ParseError) as exc:
                raise ValueError(f'{figure.identifier}: SVG rendering failed; check Graphviz and rerun finalize') from exc
            if svg.tag != '{http://www.w3.org/2000/svg}svg' or not svg.findall('.//{http://www.w3.org/2000/svg}path'):
                raise ValueError(f'{figure.identifier}: dot did not render an SVG graph; check Graphviz and rerun finalize')
        else:
            svg = timing_svg(figure)
        source_name = f'{figure.identifier}.{FORMATS[figure.kind]}'
        files[f'figures/{source_name}'] = figure.source.encode()
        files[f'figures/{figure.identifier}.svg'] = captioned_svg(svg, figure)
        index.extend([f'## {figure.identifier}：{figure.title}\n', f'![{figure.title}]({figure.identifier}.svg)\n',
                      f'条件：{figure.condition}。结论：{figure.conclusion}。\n',
                      f'依据：{figure.references}。[查看图源]({source_name})\n'])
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
    files['figures/README.md'] = ('\n'.join(index)).encode()
    return files
