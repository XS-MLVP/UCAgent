"""Deterministic document fields, traceability, source locations and execution claims."""

from __future__ import annotations

import re
import subprocess
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import documents
from .documents import ARTIFACT_TEXT, ID_RE, document_sections, markdown_rows, markdown_tokens, prose_text, port_locations
from .evidence import XIANGSHAN_SCHEMA_VERSION, local_path
from .generic_evidence import GENERIC_SCHEMA_VERSION
from .registers import check_registers
from .interface_definitions import check_document_interfaces, verified_definition

CONTRACT = ARTIFACT_TEXT['contract']
SECTIONS = CONTRACT['sections']
LOCATION_RE = re.compile(r'(.+\.(?:sv|v|vh|svh|scala|csv|json|md)):(\d+)(?:-(\d+))?$', re.I)


def cell_text(value: str) -> str:
    """Normalize inline presentation without altering identifiers or field meanings."""
    return re.sub(r'\s+', ' ', value.replace('`', '').replace('**', '')).strip()


def ids(value: str, prefix: str) -> set[str]:
    """Read exact identifiers of one kind, allowing multiple references in a cell."""
    return {item for item in ID_RE.findall(value) if item.startswith(prefix + '-')}


def bare_value(value: str) -> bool:
    """Identify empty/inapplicable labels even when surrounded by sentence punctuation."""
    value = cell_text(value)
    while value and (value[0].isspace() or unicodedata.category(value[0]).startswith('P')):
        value = value[1:]
    while value and (value[-1].isspace() or unicodedata.category(value[-1]).startswith('P')):
        value = value[:-1]
    return not value or value.casefold() in {v.casefold() for v in CONTRACT['bare_empty']}


def component_prose(tokens, index: int) -> bool:
    """Require an explanation in prose or a list, not only a link, figure or trace IDs."""
    paragraph = tokens[index]
    if paragraph.level != 0 and not (paragraph.level == 2 and tokens[index - 1].type == 'list_item_open'):
        return False
    words = []
    in_link = False
    for child in tokens[index + 1].children or []:
        if child.type in {'link_open', 'link_close'}:
            in_link = child.type == 'link_open'
        elif child.type == 'text' and not in_link:
            words.append(child.content)
    return not bare_value(ID_RE.sub('', ' '.join(words)))


def behavior_steps(prose: str) -> list[str]:
    """Read author-named actions or a sequence, excluding figures, references and tables."""
    tokens = markdown_tokens(prose)
    steps = []
    ordered = False
    for index, token in enumerate(tokens):
        if token.level == 0 and token.type in {'ordered_list_open', 'ordered_list_close'}:
            ordered = token.type == 'ordered_list_open'
        if token.type != 'paragraph_open':
            continue
        content = tokens[index + 1].content
        label = re.match(r'^\*\*([^*\n]+)\*\*[ \t]*[：:]', content)
        if (token.level == 0 and label) or (ordered and token.level == 2):
            value = content[label.end():] if label else content
            steps.append(ID_RE.sub('', value))
    return steps


def tables_by_section(text: str) -> dict[str, list[dict]]:
    """Associate actual top-level Markdown tables with their immediate heading."""
    sections = document_sections(text)
    result = {}
    table = None
    for row in markdown_rows(text):
        section = next((s for s in reversed(sections) if s['line'] <= row['line'] + 1), None)
        title = section['title'] if section else ''
        if row['header']:
            table = {'header': [cell_text(c) for c in row['cells']], 'rows': [], 'line': row['line'] + 1}
            result.setdefault(title, []).append(table)
        elif table is not None:
            table['rows'].append({**row, 'source_cells': row['cells'], 'cells': [cell_text(c) for c in row['cells']], 'line': row['line'] + 1})
    return result


def contract_template() -> str:
    """Read both halves of the shared ID and table contract."""
    return '\n\n'.join(path.read_text(encoding='utf-8') for path in (documents.TEMPLATE, documents.PLAN_TEMPLATE))


def contract_rows(text: str) -> dict[str, list[dict]]:
    """Read only canonical tables; supplemental prose tables never define entities."""
    template = tables_by_section(contract_template())
    actual = tables_by_section(text)
    result = {}
    for key, title in SECTIONS.items():
        expected = template.get(title, [])
        header = expected[0]['header'] if expected else None
        result[key] = [row for table in actual.get(title, []) if table['header'] == header for row in table['rows']]
    return result


def analysis_evidence_files(manifest: dict) -> set[str]:
    """List the extra files recorded by a validated XiangShan analysis manifest."""
    if manifest.get('schema_version') != XIANGSHAN_SCHEMA_VERSION:
        return set()
    files = {manifest['fmagent_handoff'], manifest['fmagent_ports_summary']}
    for module in manifest['modules']:
        files.update({module['rtl_source'], f"{module['rtl_name']}.preprocessed.sv", module['ports_file']})
    return files


def check_figure_gaps(tables, open_states, fail) -> None:
    """Keep expert handoffs in the appendix, separate from verified diagrams."""
    header = CONTRACT['figure_gap_header']
    titles = set()
    for section, section_tables in tables.items():
        for table in section_tables:
            columns = table['header']
            if header[0] not in columns and not set(header[2:]).issubset(columns):
                continue
            if section != '补图需求' or columns != header or not table['rows']:
                fail('FIGURE_GAP', 'Put a populated 待专家补图 table under 附录 → 补图需求, using the five canonical columns', table['line'])
                continue
            for row in table['rows']:
                title, open_id, *details = row['cells']
                if (row['raw_count'] != len(header) or bare_value(title) or title in titles or 'FIG-' in title
                        or not re.fullmatch(r'OPEN-[A-Z0-9]+(?:-[A-Z0-9]+)*', open_id)
                        or open_states.get(open_id) not in {'Open', 'Deferred'}
                        or any(bare_value(value) or value in {'AI不方便生成', '缺少资料', '待专家补齐'} for value in details)):
                    fail('FIGURE_GAP', 'Name the missing view (not a FIG ID), cite one active OPEN ID, and specify the reason, missing input and expert acceptance action', row['line'])
                titles.add(title)


def source_locations(value: str, artifact: Path, root: Path) -> list[tuple[str, int, int]]:
    """Parse inline path:line[-line] and local Markdown #Lline[-Lline] references."""
    found = []
    for token in markdown_tokens(value):
        if token.type != 'inline':
            continue
        for child in token.children or []:
            if child.type == 'code_inline':
                match = LOCATION_RE.fullmatch(child.content.strip())
                if match:
                    path, start, end = match.groups()
                    found.append((path, int(start), int(end or start)))
            elif child.type == 'link_open':
                link = urlsplit(child.attrGet('href') or '')
                match = re.fullmatch(r'L(\d+)(?:-L?(\d+))?', link.fragment)
                if not link.scheme and not link.netloc and link.path and match:
                    path = local_path(root, artifact.parent / unquote(link.path)).relative_to(root).as_posix()
                    found.append((path, int(match[1]), int(match[2] or match[1])))
    # Canonical location cells may contain a plain path without code formatting.
    match = LOCATION_RE.fullmatch(value.strip())
    if match and not found:
        found.append((match[1], int(match[2]), int(match[3] or match[2])))
    return list(dict.fromkeys(found))


def check_reading_path(design, module, sections, tables, rows, template_tables, fail) -> None:
    """Require a short bilingual introduction and real links to the detailed appendix."""
    appendix = next((item for item in sections if item['title'] == '附录'), None)
    if not appendix:
        return
    basis = next((item['line'] for item in sections if item['title'] == SECTIONS['basis']), appendix['line'])
    index_end = next((item['line'] for item in sections if item['line'] > basis), basis)
    introduction = '\n'.join(design.splitlines()[:index_end - 1])
    links = set()
    index_links = set()
    anchors = {item['title']: '#' + re.sub(r'[^\w -]', '', item['title']).lower().replace(' ', '-') for item in sections}
    for token in markdown_tokens(introduction):
        if token.type != 'inline' or token.map is None:
            continue
        line = token.map[0] + 1
        for child in token.children or []:
            if child.type != 'link_open':
                continue
            link = unquote(child.attrGet('href'))
            if link.startswith('#') and link not in anchors.values():
                fail('APPENDIX_LINK', f'文内跳转 {link} 没有对应标题，请修正锚点或删去失效链接。', line)
            if line < appendix['line']:
                links.add(link)
            elif line > basis:
                index_links.add(link)
    index_link = f'{module}_verification_plan_zh.md#证据索引'
    if index_link not in index_links:
        fail('APPENDIX_LINK', f'在附录“行为依据”加入 [证据索引]({index_link})。', basis)
    interfaces = {row['cells'][0] for row in rows['interfaces']}
    interface_header = template_tables['接口概述'][0]['header']
    summaries = {**CONTRACT['summary_headers'], '接口概述': interface_header, '接口和数据流': interface_header}
    for index, section in enumerate(sections):
        title, line = section['title'], section['line']
        if line > appendix['line']:
            anchor = anchors[title]
            if anchor not in links:
                fail('APPENDIX_LINK', f'在正文相关段落加入 [{title}]({anchor})，不要只在附录内链接。', line)
            if title == '专项明细' and not any(table['rows'] for table in tables.get(title, [])):
                fail('TABLE_FIELDS', f'填写{title}表格，或移除不适用的小节及链接。', line)
            if title == '补图需求' and not any(table['header'] == CONTRACT['figure_gap_header'] for table in tables.get(title, [])):
                fail('FIGURE_GAP', '在补图需求下填写待专家补图表与对应草图，或移除该节及链接。', line)
        elif section['tables'] and title != SECTIONS['glossary']:
            end = sections[index+1]['line'] if index+1 < len(sections) else appendix['line']
            local = [table for table in tables.get(title, []) if line < table['line'] < end]
            header = summaries.get(title)
            if not header or len(local) != 1 or local[0]['header'] != header or not 1 <= len(local[0]['rows']) <= 8:
                hint = f'可保留一张 1–8 行的短表：{" | ".join(header)}。' if header else ''
                fail('BODY_TABLE', f'把“{title}”的明细表移到附录。{hint}', line)
                continue
            for row in local[0]['rows']:
                if row['raw_count'] != len(header) or any(bare_value(cell) for cell in row['cells']):
                    fail('BODY_TABLE', f'{title}：逐列写清各项，不留空或填占位符。', row['line'])
                if title == '接口概述' and row['cells'][0] not in interfaces:
                    fail('BODY_TABLE', '接口概述首列须使用附录“接口分组”中的逻辑接口名。', row['line'])
    glossary = tables.get(SECTIONS['glossary'], [])
    if len(glossary) != 1 or not rows['glossary']:
        fail('GLOSSARY', '在概览开头用一张术语表解释读懂本模块所需的中英文术语。')
    for row in rows['glossary']:
        chinese, english, meaning = row['cells']
        if (any(bare_value(cell) for cell in row['cells']) or not re.search('[a-zA-Z]', english)
                or not all(re.search(r'[\u4e00-\u9fff]', value) for value in (chinese, meaning))):
            fail('GLOSSARY', '填写中文术语、英文名称及在本模块中的中文解释。', row['line'])


def check_design_scope(rows, sections, figures, fail) -> None:
    """Bind optional design content to the evidence-backed decisions in the plan."""
    titles = {item['title'] for item in sections}
    sources = {row['cells'][0] for row in rows['evidence']}
    for label in ('软件配置', '关键时序'):
        matches = [row for row in rows['scope'] if row['cells'][0] == label]
        if len(matches) != 1:
            line = next((item['line'] for item in sections if item['title'] == SECTIONS['scope']), 1)
            fail('DESIGN_SCOPE', f'Give one {label} decision with a reason and E-* in 适用性', line)
            continue
        line = matches[0]['line']
        _, decision, basis = matches[0]['cells']
        if not ids(basis, 'E').intersection(sources) or bare_value(ID_RE.sub('', basis)):
            fail('DESIGN_SCOPE', f'{label}: explain applicability and cite the defining E-*', line)
        if label == '软件配置':
            if decision not in {'Present', 'None'} or (decision == 'Present') != (label in titles):
                fail('SOFTWARE_CONFIG', 'Include a separate 软件配置 chapter exactly when software configuration is Present', line)
            continue
        required = ids(decision, 'P')
        listed = re.split(r'[、,，\s]+', decision)
        if decision != 'None' and (set(listed) != required or len(listed) != len(required)):
            fail('TIMING_FIGURE', 'List the P-* needing timing diagrams, or None with an explanation', line)
        illustrated = set()
        for figure in figures:
            if figure.kind not in {'rtl-events', 'wavedrom'}:
                continue
            owner = next((item for item in reversed(sections) if item['line'] < figure.line), None)
            related = ids(owner['title'], 'P') & figure.behaviors if owner else set()
            if not related:
                fail('TIMING_FIGURE', f'{figure.identifier}: place the timing diagram in the P-* it illustrates and cite that P-*', figure.line)
            illustrated.update(related)
        if required != illustrated:
            fail('TIMING_FIGURE', f'Provide a timing diagram in each 关键时序 P-* and list the illustrated behaviors; missing={sorted(required - illustrated)}, unlisted={sorted(illustrated - required)}', line)


def validate_contract(root: Path, module: str, manifest: dict, ports: list[dict], design: str,
                      plan: str, report: str, output_dir: str, *, figures=()) -> list[dict]:
    """Reject objective omissions and contradictions without judging natural-language truth."""
    errors = []
    artifact = f'{output_dir}/{module}_design_document_zh.md'
    plan_artifact = f'{output_dir}/{module}_verification_plan_zh.md'
    report_artifact = f'{output_dir}/{module}_document_quality_review.md'
    pages = ((artifact, design), (plan_artifact, plan), (report_artifact, report))
    design_prefix = design + '\n\n'
    plan_offset = len(design_prefix.splitlines())
    specification = design_prefix + plan
    template_text = contract_template()
    sections = document_sections(specification)
    lines = specification.splitlines()
    tables = tables_by_section(specification)
    template_tables = tables_by_section(template_text)
    rows = contract_rows(specification)
    open_states = {row['cells'][0]: row['cells'][4] for row in rows['open']}

    def fail(code: str, detail: str, line: int = 1, *, target: str | None = None) -> None:
        """Bound diagnostics to one artifact, machine rule and concrete repair action."""
        if target is None:
            target, line = (plan_artifact, line - plan_offset) if line > plan_offset else (artifact, line)
        guide = {artifact: 'design_document_guide.md', plan_artifact: 'verification_plan_guide.md',
                 report_artifact: 'quality_review_guide.md'}[target]
        errors.append({'artifact': target, 'line': line, 'rule': code, 'error': detail,
                       'next_action': f'Repair {code} at the indicated artifact/line using guide_doc/{guide}; rerun Check.'})

    def section_body(section: dict) -> tuple[str, int]:
        """Return one heading's body and its first body line, excluding child sections."""
        index = sections.index(section)
        end = sections[index + 1]['line'] - 1 if index + 1 < len(sections) else len(lines)
        return '\n'.join(lines[section['line']:end]), section['line'] + 1

    design_sections = [section for section in sections if section['line'] <= plan_offset]
    check_reading_path(design, module, design_sections, tables, rows, template_tables, fail)
    check_figure_gaps(tables, open_states, fail)

    requirements = {item['title']: item['description'] for item in CONTRACT['required_prose_sections']}
    component_titles = {section['line']: component[0]['title'] for component in documents.function_components(design_sections)
                        for section in component if section['level'] == 3}
    for section in sections:
        title = section['title']
        if title not in requirements:
            continue
        body, line = section_body(section)
        tokens = markdown_tokens(body)
        component = component_titles.get(section['line'])
        paragraphs = [token for index, token in enumerate(tokens) if token.type == 'paragraph_open'
                      and not tokens[index + 1].content.startswith(('[图 ', '!['))
                      and (not component or component_prose(tokens, index))
                      and not bare_value(re.sub(r'\[[^\]]+\]\(#[^)]+\)', '', tokens[index + 1].content))]
        if title in {'概览', '功能说明', '接口描述、时钟与复位'}:
            first_list = next((token for token in tokens if token.level == 0
                               and token.type in {'bullet_list_open', 'ordered_list_open'}), None)
            if title == '功能说明' and not (first_list and any(
                    first_list.map[0] <= item.map[0] < first_list.map[1] for item in paragraphs)):
                fail('FEATURE_LIST', '在展开组件前分条概括主要功能和组件分工。', line)
            paragraphs = [item for item in paragraphs if item.level == 0
                          and (not first_list or item.map[0] < first_list.map[0])]
        if not paragraphs:
            scope = f'{component} / {title}' if component else title
            fail('REQUIRED_PROSE', f'{scope}：{requirements[title]}', line)

    intro = design.splitlines()[:sections[0]['line'] - 1] if sections else []
    links = {child.attrGet('href') for token in markdown_tokens('\n'.join(intro)) for child in token.children or []
             if child.type == 'link_open'}
    if f'{module}_verification_plan_zh.md' not in links:
        fail('VERIFICATION_PLAN_LINK', f'Link to {module}_verification_plan_zh.md beside the document title')

    # Headers come from the same template used by the writer, not a second schema.
    for section in sections:
        title = section['title']
        expected_title = next((t for t in template_tables if t.startswith('CASE-')), '') if title.startswith('CASE-') else title
        for expected in template_tables.get(expected_title, []):
            matching = [t for t in tables.get(title, []) if t['header'] == expected['header']]
            needs_rows = title == SECTIONS['states'] or (ports and title in {SECTIONS['interfaces'], SECTIONS['ports']})
            if needs_rows and not any(table['rows'] for table in matching):
                fail('TABLE_FIELDS', f'{title}: fill the table or omit an inapplicable optional section', section['line'])
            if not matching:
                fail('TABLE_HEADER', 'Required table header is missing or has renamed/reordered columns', section['line'])
            for table in matching:
                for row in table['rows']:
                    if row['raw_count'] != len(expected['header']) or any(not c for c in row['cells']):
                        fail('TABLE_FIELDS', 'Each row needs the canonical column count and nonempty cells; explain inapplicability instead of leaving cells empty', row['line'])

    # Known template placeholders are rejected; HDL indexes and arbitrary brackets are valid.
    placeholders = set(re.findall(r'\[[^\[\]\n]+\](?!\()', prose_text(template_text)))
    for target, text in pages:
        for index, line in enumerate(prose_text(text).splitlines(), 1):
            if re.search(r'\b(?:TODO|TBD)\b', line) or any(p in line for p in placeholders):
                fail('PLACEHOLDER', 'Replace authoring placeholders with facts, a reasoned inapplicability statement or a defined OPEN-* item', index, target=target)

    definitions = {prefix: {} for prefix in ('P','CASE','FG','FC','CK','E','COV','OPEN','STATE')}

    def define(prefix: str, identifier: str, line: int) -> None:
        """Register exactly one canonical definition, permitting references elsewhere."""
        if not re.fullmatch(prefix + r'-[A-Z0-9]+(?:-[A-Z0-9]+)*', identifier):
            fail('ID_FORMAT', f'Expected one {prefix}-* definition', line)
        elif identifier in definitions[prefix]:
            fail('ID_DUPLICATE', f'Duplicate canonical definition: {identifier}', line)
        else:
            definitions[prefix][identifier] = line

    behavior_bodies = {}
    for index, section in enumerate(sections):
        prefix = 'P' if section['title'].startswith('P-') else 'CASE' if section['title'].startswith('CASE-') else None
        if prefix is None:
            continue
        names = ids(section['title'], prefix)
        identifier = next(iter(names)) if len(names) == 1 else ''
        define(prefix, identifier, section['line'])
        if identifier not in definitions[prefix]:
            continue
        end = sections[index + 1]['line'] - 1 if index + 1 < len(sections) else len(lines)
        body = '\n'.join(lines[section['line']:end])
        if prefix == 'P':
            behavior_bodies[identifier] = body
            prose = prose_text(body)
            steps = behavior_steps(prose)
            if len(steps) < 2 or any(bare_value(value) for value in steps):
                fail('BEHAVIOR_FIELD', f'{identifier}: use at least two populated **动作**：说明 paragraphs or numbered steps, from trigger and legal input to timing and result', section['line'])
            closed = sorted(item for item in ids(prose, 'OPEN') if open_states.get(item) not in {'Open', 'Deferred'})
            if closed:
                fail('OPEN_STATE', f'{identifier}: evidence cannot rely on closed or undefined OPEN-* items: {", ".join(closed)}', section['line'])

    cited = set()
    for row in rows['basis']:
        behavior, references = row['cells']
        entries = re.split(r'[、,，\s]+', references)
        if (behavior not in behavior_bodies or behavior in cited
                or set(entries) != ids(references, 'E') or len(set(entries)) != len(entries)):
            fail('BEHAVIOR_EVIDENCE', f'{behavior}: 在附录“行为依据”中每个 P-* 只列一行，填写对应的 E-* 编号。', row['line'])
        cited.add(behavior)
    for behavior in behavior_bodies.keys() - cited:
        fail('BEHAVIOR_EVIDENCE', f'{behavior}: 在附录“行为依据”补充该行为的 E-*。', definitions['P'][behavior])
    for section in design_sections:
        if section['title'].startswith('专题：'):
            body, line = section_body(section)
            if not ids(prose_text(body), 'P') or bare_value(ID_RE.sub('', prose_text(body))):
                fail('DESIGN_TOPIC', '专题需解释集成决策并引用相关 P-*；不适用则删除。', line)

    groups = next((s for s in sections if s['title'] == SECTIONS['groups']), None)
    fc_groups = {}
    if groups:
        end = next((s['line'] - 1 for s in sections if s['line'] > groups['line']), len(lines))
        group = None
        for offset, line in enumerate(prose_text('\n'.join(lines[groups['line']:end])).splitlines(), groups['line'] + 1):
            match = re.fullmatch(r'\s*`?<(FG-[A-Z0-9-]+)>`?\s*', line)
            if match:
                group = match[1]
                define('FG', group, offset)
            match = re.match(r'^\s*[-*]\s+`?(FC-[A-Z0-9-]+)`?(?![\w-])', line)
            if match:
                define('FC', match[1], offset)
                if group is None:
                    fail('FC_GROUP', f'{match[1]} needs an enclosing FG-* definition', offset)
                fc_groups[match[1]] = group

    for key, prefix, column in [('plan','CK',2), ('coverage','COV',0), ('open','OPEN',0),
                               ('evidence','E',0), ('states','STATE',0)]:
        for row in rows[key]:
            define(prefix, row['cells'][column], row['line'])
    reference_lines = prose_text(specification).splitlines()
    for row in markdown_rows(specification):
        if row['header']:
            reference_lines[row['line']] = ''
    for prefix, mapping in definitions.items():
        unknown = sorted(ids('\n'.join(reference_lines), prefix) - mapping.keys())
        if unknown:
            first = next(index for index, line in enumerate(reference_lines, 1) if unknown[0] in ids(line, prefix))
            fail('ID_UNDEFINED', f'Undefined {prefix} references: {", ".join(unknown[:12])}', first)

    plans = {}
    for row in rows['plan']:
        cells = row['cells']
        ck = cells[2]
        plans[ck] = {'fc': ids(cells[1], 'FC'), 'p': ids(cells[4], 'P'),
                     'case': ids(cells[8], 'CASE'), 'cov': ids(cells[8], 'COV'), 'line': row['line']}
        if cells[0] not in {'P0','P1','P2'} or not plans[ck]['fc'] or not plans[ck]['p']:
            fail('PLAN_FIELDS', f'{ck}: use P0/P1/P2 and explicit FC-* and P-* references', row['line'])
    for behavior, body in behavior_bodies.items():
        active_open = {open_id for open_id in ids(body, 'OPEN') if open_states.get(open_id) in {'Open', 'Deferred'}}
        if not any(behavior in plan['p'] for plan in plans.values()) and not active_open:
            fail('BEHAVIOR_PLAN', f'{behavior}: provide a Testplan check or document an OPEN-* planning gap', definitions['P'][behavior])
    traces = {}
    for row in rows['ck_trace']:
        c = row['cells']
        ck = c[0]
        if ck in traces:
            fail('TRACE_DUPLICATE', f'{ck}: use one trace row with multiple references when needed', row['line'])
        traces[ck] = row
        if ck in plans:
            for field, observed in [('fc',ids(c[1],'FC')), ('case',ids(c[5],'CASE')), ('cov',ids(c[6],'COV'))]:
                if observed != plans[ck][field]:
                    fail('CK_TRACE', f'{ck}: {field} references disagree with Testplan', row['line'])
    if set(plans) != set(traces):
        fail('CK_TRACE', 'Testplan and CK trace must contain the same CK definitions', target=plan_artifact)
    fc_trace = {}
    for row in rows['fc_trace']:
        c = row['cells']
        fc = c[0]
        if fc in fc_trace:
            fail('TRACE_DUPLICATE', f'{fc}: duplicate FC trace row', row['line'])
        fc_trace[fc] = row
        linked = [p for p in plans.values() if fc in p['fc']]
        expected = set().union(*(p['p'] for p in linked))
        if ids(c[1], 'FG') != {fc_groups.get(fc)} or ids(c[3], 'P') != expected:
            fail('FC_TRACE', f'{fc}: FG/P references disagree with functional grouping and Testplan', row['line'])
        # Row numbers are a public reference, not a prose claim; validate ranges explicitly.
        numbers = set()
        valid = bool(re.fullmatch(r'\d+(?:\s*-\s*\d+)?(?:\s*[,;]\s*\d+(?:\s*-\s*\d+)?)*', c[4]))
        if valid:
            for part in re.split(r'[,;]', c[4]):
                ends = [int(n) for n in part.split('-')]
                if not 1 <= ends[0] <= ends[-1] <= len(rows['plan']):
                    valid = False
                    break
                numbers.update(range(ends[0], ends[-1] + 1))
        expected_numbers = {i for i, p in enumerate(rows['plan'], 1) if fc in ids(p['cells'][1], 'FC')}
        if not valid or numbers != expected_numbers:
            fail('FC_TRACE_ROWS', f'{fc}: Testplan row numbers do not identify its current checks', row['line'])
    if set(fc_trace) != set(definitions['FC']):
        fail('FC_TRACE', 'Each defined FC needs one trace row', target=plan_artifact)

    for title, scenario_tables in tables.items():
        if not title.startswith('CASE-'):
            continue
        case = next(iter(ids(title, 'CASE')), '')
        for table in scenario_tables:
            if len(table['header']) != 5:
                continue
            for row in table['rows']:
                linked = ids(row['cells'][4], 'CK') & plans.keys()
                owners = set().union(*(plans[ck]['fc'] for ck in linked))
                for ck in linked:
                    if case not in plans[ck]['case']:
                        fail('CASE_TRACE', f'{case}/{ck}: scenario references contradict Testplan', row['line'])
                if linked and not ids(row['cells'][4], 'FC').issubset(owners):
                    fail('CASE_TRACE', f'{case}: FC references do not belong to its listed checks', row['line'])

    logical = {}
    for row in rows['interfaces']:
        name = row['cells'][0]
        if name in logical:
            fail('INTERFACE_DUPLICATE', f'Duplicate logical interface: {name}', row['line'])
        if any(bare_value(cell) for cell in row['cells']):
            fail('INTERFACE_GROUP', f'{name}: describe the group purpose, participants and integration constraints', row['line'])
        logical[name] = row
    check_design_scope(rows, sections, figures, fail)
    generic = manifest['schema_version'] == GENERIC_SCHEMA_VERSION
    locations = port_locations(root, module, ports, generic=generic, output_dir=output_dir)
    seen_groups = set()
    previous_group = None
    for row in rows['ports']:
        c = row['cells']
        group = c[1]
        if group != previous_group:
            if group in seen_groups:
                fail('PORT_GROUP_ORDER', f'{c[0]}: move this row next to the other {group} ports in 端口明细', row['line'])
            seen_groups.add(group)
            previous_group = group
        if group not in logical:
            fail('INTERFACE_UNDEFINED', f'{c[0]}: logical interface is not defined in the interface table', row['line'])
        if bare_value(c[6]) or bare_value(c[2]):
            fail('PORT_FIELDS', f'{c[0]}: describe the signal and its clock domain; specify combinational or asynchronous where applicable', row['line'])
        cited = source_locations(row['source_cells'][3], root / artifact, root)
        if c[0] in locations and not any(path == expected_path and start <= at <= end
                for path, start, end in cited for expected_path, at in locations[c[0]]):
            fail('PORT_LOCATION', f'{c[0]}: location does not include the current RTL declaration of {c[0]}', row['line'])

    registered = {f'{output_dir}/evidence/{module}.sv', f'{output_dir}/evidence/ports.csv', f'{output_dir}/evidence/manifest.json'}
    registered.update(s['path'] for s in manifest['related_sources'])
    registered.update(f'{output_dir}/evidence/{name}' for name in analysis_evidence_files(manifest))
    if generic:
        registered.update(s['path'] for s in manifest['source_state']['files'])
        registered.update({f'{output_dir}/evidence/{module}.preprocessed.sv', f'{output_dir}/evidence/source_map.json'})
    source_cache = {}
    for target, text in pages:
        candidates = [(line, i) for i, line in enumerate(prose_text(text).splitlines(), 1)]
        candidates += [(cell, row['line'] + 1) for row in markdown_rows(text) for cell in row['cells']]
        checked = set()
        for value, line in candidates:
            try:
                for name, start, end in source_locations(value, root / target, root):
                    if (name, start, end) in checked:
                        continue
                    checked.add((name, start, end))
                    path = local_path(root, name)
                    normalized = path.relative_to(root).as_posix()
                    if normalized not in source_cache:
                        allowed = normalized in registered
                        if not allowed and not generic and normalized.startswith('third_party/XiangShan/'):
                            relative = path.relative_to(root / 'third_party/XiangShan').as_posix()
                            allowed = subprocess.run(['git', '-C', str(root/'third_party/XiangShan'), 'ls-files', '--error-unmatch', '--', relative], capture_output=True).returncode == 0
                        if not allowed:
                            raise ValueError(f'Unregistered source location: {name}')
                        source_cache[normalized] = path.read_text(encoding='utf-8').splitlines()
                    source_lines = source_cache[normalized]
                    if not 1 <= start <= end <= len(source_lines) or not any(s.strip() for s in source_lines[start-1:end]):
                        raise ValueError(f'Invalid or empty source range: {name}:{start}-{end}')
            except (OSError, ValueError) as exc:
                fail('SOURCE_LOCATION', str(exc), line, target=target)
    evidence_locations = {}
    for row in rows['evidence']:
        identifier = row['cells'][0]
        try:
            evidence_locations[identifier] = source_locations(row['source_cells'][2], root / artifact, root)
        except ValueError:
            continue
        if not evidence_locations[identifier]:
            fail('EVIDENCE_LOCATION', f'{identifier} needs a local source path and line range', row['line'])

    definition = verified_definition(root, module, manifest) if 'interface_definition' in manifest else None
    contract_tables = [table for table in tables.get(SECTIONS['ports'], [])
                       if table['header'] == ARTIFACT_TEXT['interface_contract_header']]
    attribute_tables = []
    for title, section_tables in tables.items():
        for table in section_tables:
            if table['header'] == ARTIFACT_TEXT['signal_attribute_header']:
                if title != SECTIONS['ports']:
                    fail('SIGNAL_ATTRIBUTE', 'Move the signal attribute table into 端口明细', table['line'])
                else:
                    attribute_tables.append(table)
    rtl_ids = {identifier for identifier, locations in evidence_locations.items()
               if any(Path(path).suffix.lower() in {'.sv', '.v', '.vh', '.svh', '.scala'} for path, _, _ in locations)}
    check_document_interfaces(definition, rows, contract_tables, attribute_tables, rtl_ids, fail)

    register_schema = CONTRACT['register_map']
    register_titles = {section['title'] for section in design_sections} & {'内置寄存器', '寄存器明细'}
    present = any(row['cells'][:2] == [register_schema['scope'], 'Present'] for row in rows['scope'])
    if len(register_titles) != (2 if present else 0):
        fail('REGISTER_TABLE', '仅在软件寄存器映射为 Present 时同时提供正文“内置寄存器”和附录“寄存器明细”。')
    register_tables = []
    for title, section_tables in tables.items():
        for table in section_tables:
            if table['header'] in (register_schema['addresses'], register_schema['fields']):
                if title != '寄存器明细':
                    fail('REGISTER_TABLE', 'Move the register map and fields into 附录 → 寄存器明细', table['line'])
                else:
                    register_tables.append(table)
    check_registers(root, module, manifest, ports, output_dir, rows['scope'], register_tables,
                    evidence_locations, open_states, fail)

    # This workflow has no execution-evidence producer. Authored success cannot certify a run.
    state_sets = {'coverage': (8, {'Planned','Unrun','Open','Blocked','NotApplicable'}),
                  'properties': (4, {'Planned','Implemented','Unrun','Blocked','NotApplicable'}),
                  'ck_trace': (4, {'Planned','Implemented','Unrun','Blocked','NotApplicable'}),
                  'open': (4, {'Open','Closed','Deferred'})}
    for key, (column, allowed) in state_sets.items():
        for row in rows[key]:
            if row['cells'][column] not in allowed:
                fail('STATUS_VALUE', f'{key}: expected one of {", ".join(sorted(allowed))}; execution success requires verified execution evidence unavailable in this workflow', row['line'])
            if key in {'properties','ck_trace'} and row['cells'][-1] not in {'OPEN','Blocked','NotApplicable'}:
                fail('SIGNOFF_EVIDENCE', 'Property/check signoff cannot claim Closed or Pass without verified execution evidence', row['line'])
            if key == 'properties' and row['cells'][1] not in {'Assume','Assert','Cover'}:
                fail('PROPERTY_TYPE', 'Property type must be Assume, Assert or Cover', row['line'])
            if 'NotApplicable' in {row['cells'][column], row['cells'][-1]}:
                explanation = row['cells'][1 if key == 'coverage' else 2]
                if bare_value(explanation):
                    fail('APPLICABILITY_REASON', f'{key}: explain why this item is not applicable', row['line'])
    property_rows = {}
    for row in rows['properties']:
        ck = row['cells'][0]
        if ck in property_rows:
            fail('ID_DUPLICATE', f'Duplicate property row: {ck}', row['line'])
        property_rows[ck] = row
        if ck in traces and row['cells'][4:] != [traces[ck]['cells'][4], traces[ck]['cells'][7]]:
            fail('PROPERTY_TRACE', f'{ck}: property and trace states disagree', row['line'])
    signoff = {}
    for row in rows['signoff']:
        c = row['cells']
        if c[0] in signoff:
            fail('STATUS_DUPLICATE', 'Duplicate signoff item', row['line'])
        signoff[c[0]] = c[1]
        if c[0] == 'I/O mapping' and c[1] not in {'Pass','Blocked'}:
            fail('STATUS_VALUE', 'I/O mapping status must be Pass or Blocked', row['line'])
        if c[0] == 'Testplan' and c[1] not in {'Pass','Review'}:
            fail('STATUS_VALUE', 'Testplan status must be Pass or Review', row['line'])
    required_signoff = {r['cells'][0] for r in template_tables[SECTIONS['signoff']][0]['rows']}
    if not required_signoff.issubset(signoff):
        fail('SIGNOFF_FIELDS', 'Retain every canonical signoff item, including unexecuted activities', target=plan_artifact)
    state_label = CONTRACT['state_labels']['document']
    if state_label in signoff and signoff[state_label] not in {'Draft','Review','Frozen'}:
        fail('DOCUMENT_STATE', 'Choose one document state: Draft, Review or Frozen', target=plan_artifact)
    for row in rows['control']:
        if row['cells'][0] == CONTRACT['state_labels']['control_document'] and row['cells'][1] != signoff.get(state_label):
            fail('DOCUMENT_STATE', 'Document control and signoff states disagree', row['line'])
    for target, text in pages:
        for table_list in tables_by_section(text).values():
            for table in table_list:
                columns = [i for i, h in enumerate(table['header']) if h in CONTRACT['status_headers']]
                for row in table['rows']:
                    c = row['cells']
                    # A review *about* formal/coverage is not a claim that those tools ran.
                    execution = c[0].casefold() in {label.casefold() for label in CONTRACT['execution_labels']}
                    for column in columns:
                        value = c[column]
                        if execution and value not in {'Unrun','Blocked','NotApplicable','Open','Planned'}:
                            fail('SIGNOFF_EVIDENCE', 'Execution status must remain Unrun/Open/Blocked/Planned or explained NotApplicable; no execution evidence was produced', row['line'], target=target)
                        if execution and value == 'NotApplicable' and bare_value(c[-1]):
                            fail('APPLICABILITY_REASON', 'Explain why this verification activity is not applicable', row['line'], target=target)
                        if target == report_artifact and c[0] in signoff and value != signoff[c[0]]:
                            fail('REPORT_STATUS', 'Quality report contradicts the verification plan signoff table', row['line'], target=target)
    return errors
