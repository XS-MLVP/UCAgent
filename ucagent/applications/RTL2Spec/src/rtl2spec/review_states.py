"""Verify public state reset records against the captured XiangShan RTL."""

import hashlib
import json
from pathlib import Path

from .contracts import SECTIONS, contract_rows, ids, source_locations
from .documents import document_sections, markdown_tokens
from .evidence import local_path
from .review import assignment_projection, validate_behavior_facts
from .sv_frontend import assignment_facts, expression_tokens, has_reset_port, reset_mode, state_drive_lines


def state_tables(text: str) -> tuple[list[dict], list[dict], list[dict]]:
    """Select only the design's Appendix B state table and top-level open items."""
    sections = document_sections(text)
    parents = {}
    heading = None
    for section in sections:
        if section['level'] <= 2:
            heading = section['title'] if section['level'] == 2 else None
        parents[section['line']] = (heading, section['level'], section['title'])
    tables = contract_rows(text)
    rows = {}
    for key in ('states', 'open'):
        expected = ('附录 B：参数、编码、状态与复位', 3, SECTIONS[key]) if key == 'states' else (SECTIONS[key], 2, SECTIONS[key])
        rows[key] = [row for row in tables[key] if next(
            (parents[line] for line in reversed(parents) if line < row['line']), None) == expected]
    return rows['states'], rows['open'], tables['evidence']


def state_baseline(text: str, reset_port: str) -> dict:
    """Bind the state table and complete definitions of its evidence and open items."""
    states, opens, evidence = state_tables(text)
    references = ' '.join(row['cells'][5] for row in states)
    lines = text.splitlines()
    selected = [*states, *(row for row in opens if row['cells'][0] in ids(references, 'OPEN')),
                *(row for row in evidence if row['cells'][0] in ids(references, 'E'))]
    payload = json.dumps([lines[row['line'] - 1] for row in selected], ensure_ascii=False).encode()
    return {'state_fingerprint': hashlib.sha256(payload).hexdigest(), 'state_reset_port': reset_port}


def overlaps(fact: dict, first: int, last: int) -> bool:
    """Match the inclusive physical line range of an assignment."""
    return fact['start_line'] <= last and first <= fact['end_line']


def validate_states(root: Path, module: str, output_dir: str, baseline: dict, design: Path, text: str,
                    target: Path, states: object, ports: list[dict], source_modules: dict[str, str]) -> None:
    """Require one source-grounded record or live open-item exemption per state row."""
    reset_port = baseline['state_reset_port']
    if not isinstance(states, list):
        raise ValueError(f'{target}: states must be a list of records for {design}')
    if not has_reset_port(ports, reset_port):
        return
    rows, opens, evidence = state_tables(text)
    by_id = {row['cells'][0]: row for row in rows}
    if len(by_id) != len(rows):
        raise ValueError(f'{design}: duplicate Appendix B state IDs')
    records = {}
    for index, state in enumerate(states):
        if not isinstance(state, dict) or set(state) != {'id', 'register', 'reset'} or not isinstance(state['id'], str):
            raise ValueError(f'{target}: states[{index}] must contain id, register and reset')
        identifier = state['id']
        if identifier in records or identifier not in by_id:
            raise ValueError(f'{target}: duplicate or unknown state ID {identifier} in {design}')
        records[identifier] = state
    if missing := by_id.keys() - records.keys():
        raise ValueError(f'{target}: missing Appendix B state records from {design}: {", ".join(sorted(missing))}')

    open_states = {row['cells'][0]: row['cells'][4] for row in opens}
    locations = {row['cells'][0]: source_locations(row['source_cells'][2], design, root) for row in evidence}
    rtl = f'{output_dir}/evidence/{module}.sv'
    view = f'{output_dir}/evidence/{module}.preprocessed.sv'
    # All captured source pairs have verified physical line correspondence.
    views = {path: f'{output_dir}/evidence/{name}.preprocessed.sv' for path, name in source_modules.items()}
    assignments = None
    drives = {}
    lines = {}

    def drive_inventory(path: str) -> set[int]:
        """Read recognized drive structures from the active view of each cited module."""
        active = views[path]
        if active not in drives:
            source = local_path(root, active).read_text(encoding='utf-8')
            drives[active] = state_drive_lines(source, source_modules[path])
        return drives[active]

    for identifier, state in records.items():
        row = by_id[identifier]
        location = f'{design}:{row["line"]}: {identifier}'
        register, reset = state['register'], state['reset']
        refs = row['cells'][5]
        driving = []
        for ref in sorted(ids(refs, 'E')):
            for path, first, last in locations.get(ref, []):
                if path not in views:
                    continue
                if path not in lines:
                    lines[path] = local_path(root, path).read_text(encoding='utf-8').splitlines()
                if not 1 <= first <= last <= len(lines[path]) or not any(s.strip() for s in lines[path][first - 1:last]):
                    raise ValueError(f'{location}: invalid {ref} driving evidence range {path}:{first}-{last}')
                driving.append((path, first, last))
        if register is None:
            open_id = reset.get('open') if isinstance(reset, dict) and set(reset) == {'open'} else None
            if not any(any(first <= line <= last for line in drive_inventory(path)) for path, first, last in driving):
                cited = ', '.join(f'{path}:{first}-{last}' for path, first, last in driving)
                raise ValueError(f'{location}: an open exemption requires a driving RTL E-* citation overlapping an assignment or instance connection. Cited: {cited or "none"}')
            if not isinstance(open_id, str) or ids(refs, 'OPEN') != {open_id} or open_states.get(open_id) not in {'Open', 'Deferred'}:
                raise ValueError(f'{location}: an open exemption must cite the same defined Open/Deferred OPEN-* item')
            continue
        if not isinstance(register, str) or not register.strip():
            raise ValueError(f'{target}: {identifier}.register must be a nonempty name or null')
        ranges = [item for item in driving if item[0] in {rtl, view}]
        if assignments is None:
            source = local_path(root, view).read_text(encoding='utf-8')
            assignments = assignment_facts(source, module, analysis=True, reset_port=reset_port)
        matching = [fact for fact in assignments if fact.get('direct_target') == register and fact.get('edge_triggered')]
        if not any(overlaps(fact, first, last)
                   for _, first, last in ranges for fact in matching):
            raise ValueError(f'{location}: state E-* evidence must overlap an edge-triggered DUT assignment to {register} in {view}')
        if reset == 'none':
            reset_names = {reset_port, '\\' + reset_port}
            for candidate in matching:
                expressions = [candidate['rhs'], *(guard['condition'] for guard in candidate['guards'])]
                if (reset_names.intersection(expression_tokens(candidate['event'], event=True))
                        or any(reset_names.intersection(expression_tokens(expr)) for expr in expressions)):
                    first, last = candidate['start_line'], candidate['end_line']
                    raise ValueError(f'{location}: assignment to {register} at {view}:{first}-{last} depends on reset; cannot confirm none')
            if '无复位' not in row['cells'][4]:
                raise ValueError(f'{location}: reset column must state 无复位')
            continue
        if not isinstance(reset, dict) or set(reset) != {'fact'}:
            raise ValueError(f'{target}: {identifier}.reset must be none or an object containing fact')
        fact = reset['fact']
        validate_behavior_facts(root, [{'id': identifier, 'fact_status': 'asserted', 'facts': [fact]}],
                                baseline, target, evidence_ranges={identifier: ranges}, analysis=True,
                                source_views={rtl: view})
        if fact['lhs'] != register or not reset_mode(fact, reset_port):
            raise ValueError(f'{location}: reset.fact must assign to {register} in the outermost reset then branch')
        projection = assignment_projection(fact)
        for citation in fact['evidence']:
            path = citation['path']
            if path not in {rtl, view} or not any(
                       reset_mode(candidate, reset_port) and assignment_projection(candidate) == projection
                       and citation['start_line'] <= candidate['start_line'] <= candidate['end_line'] <= citation['end_line']
                       and any(overlaps(candidate, first, last)
                               for _, first, last in ranges) for candidate in matching):
                raise ValueError(f'{location}: reset assignment must overlap the driving E-* and use the configured input guard')
        if not any(child.type == 'code_inline' and child.content == fact['rhs']
                   for token in markdown_tokens(row['source_cells'][4]) for child in token.children or []):
            raise ValueError(f'{location}: reset column must contain the exact backtick-quoted RHS {fact["rhs"]!r}')
