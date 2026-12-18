"""Pair expert handoffs with readable, explicitly unverified diagrams."""

from dataclasses import dataclass
import re
import textwrap
from xml.etree import ElementTree as XML

from .contracts import CONTRACT, bare_value, contract_rows, tables_by_section
from .documents import diagram_tokens


WARNING = '参考草图（未核验，非实测）'
FONT_FAMILY = 'Noto Sans CJK SC, Microsoft YaHei, PingFang SC, sans-serif'
TEXT = r'[\w\u3000-\u303f\uff00-\uffef /+.,:（）()-]{1,48}'
EDGE = re.compile(rf'(?:已知：({TEXT}) \[(E-[A-Z0-9]+(?:-[A-Z0-9]+)*)\]|待核：({TEXT})？) ┄\?→ 待核：({TEXT})？')


@dataclass(frozen=True)
class Sketch:
    title: str
    open_id: str
    source: str
    edges: list[tuple[str, str | None, str]]


def sketch_fence(token):
    return token.type == 'fence' and token.info.strip().lower().split()[:1] == ['rtl-sketch']


def reference_sketches(design, tokens, plan):
    """Require exactly one adjacent sketch per gap, in row order, using only local evidence."""
    fences = {token.map[0]: token for token in diagram_tokens(tokens) if sketch_fence(token)}
    header = CONTRACT['figure_gap_header']
    if not fences and header[0] not in design:
        return []
    tables = sorted((table for group in tables_by_section(design).values() for table in group
                     if table['header'] == header and table['rows']), key=lambda table: table['line'])
    lines = design.splitlines()
    rows = contract_rows(plan)
    evidence = {row['cells'][0] for row in rows['evidence']}
    active = {row['cells'][0] for row in rows['open'] if row['cells'][4] in {'Open', 'Deferred'}}
    sketches = []
    for table in tables:
        position = table['rows'][-1]['line']
        for row in table['rows']:
            title, open_id = row['cells'][:2]
            while position < len(lines) and not lines[position].strip():
                position += 1
            token = fences.pop(position, None)
            prefix = f'line {row["line"]} ({open_id}, {title[:48]})'
            if token is None or token.level or token.info.strip() != 'rtl-sketch':
                raise ValueError(f'{prefix}: add one top-level rtl-sketch diagram immediately after the handoff table, in row order')
            if open_id not in active or not re.fullmatch(r'OPEN-[A-Z0-9]+(?:-[A-Z0-9]+)*', open_id) or len(open_id) > 64:
                raise ValueError(f'{prefix}: bind the sketch to a defined Open or Deferred item')
            contents = token.content.splitlines()
            if (len(sketches) >= 32 or len(title) > 100 or re.search(r'[<>\[\]`\\\x00-\x1f]', title)
                    or len(token.content.encode()) > 8192 or not 2 <= len(contents) <= 9
                    or contents[0] != f'{WARNING}｜{open_id}｜{title}'):
                raise ValueError(f'{prefix}: start with {WARNING}｜{open_id}｜the exact table title, then draw 1–8 edges (max 32 sketches)')
            edges = []
            for index, line in enumerate(contents[1:]):
                match = EDGE.fullmatch(line)
                if not match:
                    raise ValueError(f'line {position+3+index}: draw 已知：观察点 [E-ID] ┄?→ 待核：具体问题？; if neither endpoint is known use 待核：具体问题？ on the left')
                known, ref, unknown, question = match.groups()
                if (ref and ref not in evidence) or any(bare_value(value) or not value.strip('？? ') for value in (known or unknown, question)):
                    raise ValueError(f'line {position+3+index}: specify both endpoints and cite a defined E-ID for each known observation')
                edges.append((known or unknown, ref, question))
            sketches.append(Sketch(title, open_id, token.content, edges))
            position = token.map[1]
    if fences:
        raise ValueError(f'line {min(fences)+1}: rtl-sketch has no matching handoff row at this location')
    return sketches


def sketch_svg(sketch):
    """Render the same relationships as the inline text, without an external renderer."""
    canvas = XML.Element('svg', xmlns='http://www.w3.org/2000/svg', role='img', **{'aria-labelledby': 'title desc'})
    XML.SubElement(canvas, 'title', id='title').text = f'{WARNING}：{sketch.title}'
    XML.SubElement(canvas, 'desc', id='desc').text = sketch.source
    XML.SubElement(canvas, 'rect', width='100%', height='100%', fill='white')

    def label(left, top, value, size=16):
        XML.SubElement(canvas, 'text', x=str(left), y=str(top), fill='#253749',
                       **{'font-family': FONT_FAMILY, 'font-size': str(size)}).text = value

    label(20, 30, WARNING, 21)
    top = 57
    for part in textwrap.wrap(f'{sketch.open_id} · {sketch.title}', width=48):
        label(20, top, part)
        top += 22
    label(20, top, '虚线只连接待核问题，不代表已证实的连线、先后或固定延迟。', 14)
    top += 18
    for observer, ref, question in sketch.edges:
        left = textwrap.wrap(('已知：' if ref else '待核：') + observer, 20)
        if ref:
            left.extend(textwrap.wrap(ref, 36))
        else:
            left[-1] += '？'
        right = textwrap.wrap('待核：' + question, 20)
        right[-1] += '？'
        height = max(len(left), len(right)) * 22 + 22
        for start, content, color in [(16, left, '#e7f3f6' if ref else '#fff2d9'), (502, right, '#fff2d9')]:
            XML.SubElement(canvas, 'rect', x=str(start), y=str(top), width='366', height=str(height), rx='6', fill=color, stroke='#647788')
            for index, part in enumerate(content):
                label(start+12, top+24+index*22, part)
        middle = top + height//2
        XML.SubElement(canvas, 'path', d=f'M382 {middle} H495', fill='none', stroke='#7a5715', **{'stroke-dasharray': '5 4'})
        XML.SubElement(canvas, 'path', d=f'M486 {middle-5} l9 5 -9 5', fill='none', stroke='#7a5715')
        label(431, middle-5, '?')
        top += height + 12
    canvas.set('viewBox', f'0 0 884 {top}')
    canvas.set('width', '884')
    canvas.set('height', str(top))
    return XML.tostring(canvas, encoding='utf-8', xml_declaration=True)
