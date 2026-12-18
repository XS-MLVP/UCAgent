"""Annotate a known XiangShan architecture drawing from the evidence checkout."""

import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree as XML

from .sketches import FONT_FAMILY


IMAGE = 'images/xs-arch-kunminghu.svg'
IMAGE_SHA256 = '6283dd24acd15c4eab7b5a338fa1ed7fea3c1c8467378168823061122948d810'
LICENSE_SHA256 = 'dde9c094144dabf139105d8af29cd0a8581506fdbd3777c6f8e232d35fac673c'
REGIONS = {
    'bpu': ('分支预测', 661, 20, 532, 133),
    'ftq': ('取指目标队列', 293, 40, 318, 61),
    'icache': ('指令缓存', 46, 130, 156, 138),
    'ifu': ('取指', 293, 130, 318, 79),
    'ibuffer': ('指令缓冲', 293, 220, 318, 61),
    'decode': ('译码', 293, 298, 497, 32),
    'rename-dispatch': ('重命名与派发', 2, 351, 1216, 206),
    'rob': ('重排序缓冲区', 856, 220, 354, 114),
    'integer': ('整数执行区', 2, 561, 456, 216),
    'float': ('浮点执行区', 2, 781, 456, 221),
    'vector': ('向量执行区', 792, 561, 426, 236),
    'lsq': ('访存队列', 476, 745, 299, 49),
    'sbuffer': ('已提交存储缓冲区', 616, 825, 159, 44),
    'dcache': ('数据缓存', 616, 920, 159, 69),
    'l2': ('二级缓存', 844, 854, 358, 79),
    'l3': ('三级缓存', 844, 954, 358, 164),
}


def checked_asset(root: Path, name: str, expected: str) -> bytes:
    """Only load the precise layout and license for which the overlays were reviewed."""
    path = root.resolve() / 'third_party/XiangShan' / name
    if path.resolve() == path and path.is_file() and path.stat().st_size <= 2_000_000:
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() == expected:
            return data
    raise ValueError(f'{name} 缺失或版本不匹配，不能沿用昆明湖底图坐标。请按当前 RTL 用 mermaid 重绘并标明目标模块。')


def reference_links(tokens) -> set[str]:
    """Get real Markdown links from the appendix, not URLs in comments or example fences."""
    chapter = section = ''
    links = set()
    for index, token in enumerate(tokens):
        if token.type == 'heading_open' and not token.level:
            section = tokens[index+1].content
            if token.tag == 'h1':
                chapter = section
        elif chapter == '附录' and section == '参考资料' and token.type == 'inline':
            links.update(child.attrGet('href') for child in token.children or [] if child.type == 'link_open')
    return links


def architecture_svg(root: Path | None, manifest: dict | None, source: str, tokens) -> XML.Element:
    """Compose a self-contained, numbered location map without importing author-supplied XML."""
    if not root or not manifest or not manifest.get('xiangshan_commit'):
        raise ValueError('xiangshan-arch 只用于香山工作区；其他设计请用 mermaid 绘制系统位置。')
    module = manifest['module']
    spec = json.loads(source)
    if not isinstance(spec, dict) or spec.keys() != {'module', 'regions'} or spec['module'] != module:
        raise ValueError(f'图源仅填 module 和 regions，module 必须是当前目标 {module}。')
    regions = spec['regions']
    if (not isinstance(regions, list) or not 1 <= len(regions) <= 3
            or not all(isinstance(key, str) and key in REGIONS for key in regions)
            or len(set(regions)) != len(regions)):
        raise ValueError('regions 按读图顺序选择 1–3 个不重复的功能区，见 guide_doc/xiangshan_input_guide.md。')
    url = f"https://github.com/OpenXiangShan/XiangShan/blob/{manifest['xiangshan_commit']}/{IMAGE}"
    if url not in reference_links(tokens):
        raise ValueError(f'请在附录“参考资料”链接当前提交的[昆明湖总体架构图]({url})，说明图题版本与标注范围。')
    base = XML.fromstring(checked_asset(root, IMAGE, IMAGE_SHA256))
    license_text = checked_asset(root, 'LICENSE', LICENSE_SHA256).decode('utf-8')
    base.attrib.pop('content', None)
    for switch in base.iter('{http://www.w3.org/2000/svg}switch'):
        switch[:] = [switch.find('{http://www.w3.org/2000/svg}image')]
    XML.register_namespace('xlink', 'http://www.w3.org/1999/xlink')
    drawing = XML.Element('svg', viewBox='0 0 1300 1272', **{'font-family': FONT_FAMILY})
    XML.SubElement(drawing, 'metadata').text = (
        f'OpenXiangShan / XiangShan · {url}\n© 2020–2026 中国科学院计算技术研究所、'
        f'2021–2026 北京开源芯片研究院、2020–2022 鹏城实验室。改动：保留静态图层，增加定位标注。\n{license_text}')
    base.set('x', '40')
    base.set('y', '96')
    drawing.append(base)
    accent = '#bd123c'
    XML.SubElement(drawing, 'rect', width='1300', height='80', rx='10', fill='#f1f5fa')
    XML.SubElement(drawing, 'text', x='20', y='32', fill=accent, **{'font-size': '25', 'font-weight': 'bold'}).text = module
    XML.SubElement(drawing, 'text', x='1280', y='32', fill='#374c65', **{'font-size': '20', 'text-anchor': 'end'}).text = (
        '昆明湖 V2 参考图 · 标记功能位置，不表示 RTL 实例边界')
    overlay = XML.SubElement(drawing, 'g', id='location', transform='translate(40 96)')
    for number, key in enumerate(regions, 1):
        name, left, top, width, height = REGIONS[key]
        XML.SubElement(drawing, 'text', x=str(20 + 330*(number-1)), y='65', fill=accent,
                       **{'font-size': '22'}).text = f'{number}  {name}'
        for color, weight in [('white', '9'), (accent, '5')]:
            XML.SubElement(overlay, 'rect', x=str(left), y=str(top), width=str(width), height=str(height),
                           rx='8', fill='none', stroke=color, **{'stroke-width': weight})
        center = min(top + 28, top + height//2)
        XML.SubElement(overlay, 'circle', cx=str(left-16), cy=str(center), r='18', fill=accent,
                       stroke='white', **{'stroke-width': '2'})
        XML.SubElement(overlay, 'text', x=str(left-16), y=str(center+8), fill='white',
                       **{'text-anchor': 'middle', 'font-size': '23', 'font-weight': 'bold'}).text = str(number)
    XML.SubElement(drawing, 'text', x='40', y='1260', fill='#495f74', **{'font-size': '17'}).text = (
        '底图：OpenXiangShan / XiangShan · MulanPSL-2.0　　红框与序号为本文标注')
    return drawing
