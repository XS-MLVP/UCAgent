"""Connect each expert review question to the reviewed obligations and frozen ISA text."""

from bisect import bisect_right
from pathlib import Path
import re

from .checkers.act4_review_checker import read_review_quote


def plain(text):
    """Keep source headings, questions and multiline requirements inside one Markdown list item."""
    return re.sub(r'([\\`*\[\]<>])', r'\\\1', ' '.join(text.split()))


def section_titles(path, lines):
    """Index explicit manual headings, excluding fenced examples and AsciiDoc listings."""
    suffix = Path(path).suffix.lower()
    if suffix not in {'.adoc', '.asciidoc', '.md', '.markdown'}:
        return {}
    asciidoc = suffix in {'.adoc', '.asciidoc'}
    heading = re.compile(r'={1,6}\s+(.+)' if asciidoc else r'#{1,6}\s+(.+)')
    fence = None
    titles = {}
    for number, line in enumerate(lines, 1):
        if fence:
            if line.strip() == fence:
                fence = None
        elif block := re.match(r'(`{3,}|~{3,})', line):
            fence = block.group(1)
        elif asciidoc and line in {'----', '....', '////'}:
            fence = line
        elif match := heading.fullmatch(line):
            titles[number] = plain(match.group(1))
    return titles


def expert_review_focus(base, prefix, drafts, accepted, design, requirements):
    """Render review prompts, not DUT results, using only issue-specific ISA links."""
    section = ['## Expert review focus', '',
               'These are questions for the reviewer, not DUT results. Compare the ISA plan with the final review; '
               'check applicability on the actual DUT before using the proposed stimulus and expected result.', '']
    pending = [item for item in accepted['findings'] if item['status'] in {'deferred', 'not_fixed'}]
    if not drafts and not pending:
        return section + ['No ACT4 PR or open finding. Check the asset checklist for separate dependency repairs and limitations.', '']

    manual = prefix + 'review/isa-plan-accepted.json'
    section += [f'[ISA plan and quoted passages]({manual}) · [Reviewed obligations]({prefix}review/final-accepted.json). '
                'Line numbers refer to the frozen manual files in the workspace.', '']
    if not requirements:
        section += ['**ISA plan limitations:** ' + plain(' '.join(design['plan']['limitations'])), '']
    allowed = {f'isa-references/{path}': entry['sha256'] for path, entry in design['inputs']['references'].items()}
    sources, headings = {}, {}

    def location(citation):
        """Resolve the nearest source title without guessing a manual section number."""
        read_review_quote(base / 'review', citation, allowed, sources)
        path = citation['path']
        first, last = citation['lines']
        if path not in headings:
            titles = section_titles(path, sources[path])
            headings[path] = list(titles), titles
        numbers, titles = headings[path]
        index = bisect_right(numbers, first)
        title = f'{titles[numbers[index - 1]]} — ' if index else ''
        return f'{title}`{path}:{first}-{last}`'

    def review_links(issues):
        """Join findings through retained obligation IDs, including gaps closed during repair."""
        linked = {issue: [] for issue in issues if issue in requirements}
        selected = set(issues)
        obligations = [item for item in accepted['review_obligations']
                       if selected.intersection(item['findings'] + item['plan_items'])]
        for issue in issues:
            if issue in requirements:
                continue
            if not issue.startswith('F'):
                raise ValueError(f'{issue}: select an accepted ISA requirement from review/isa-plan-accepted.json')
            matches = [item for item in obligations if issue in item['findings']]
            if not any(item['plan_items'] for item in matches):
                section.append(f'- **ISA Manual · {issue}:** No linked ISA requirement. Verify the relevant rule separately; '
                               'this finding alone does not establish an ISA violation.')
            for item in matches:
                for identity in item['plan_items']:
                    linked.setdefault(identity, []).append(f'{issue} → {item["id"]}')
        for identity, routes in linked.items():
            if identity not in requirements:
                raise ValueError(f'review/final-accepted.json: {identity} is missing from the accepted ISA plan; repeat review_repair')
            item = requirements[identity]
            locations = '; '.join(dict.fromkeys(location(citation) for citation in item['basis']))
            mapping = f' (via {", ".join(routes)})' if routes else ''
            section.append(f'- **ISA Manual · {identity}**{mapping}: {locations}. {plain(item["requirement"])}')
            section.append(f'  - **DUT scenario:** {plain(item["applicability"])} **Stimulus:** {plain(item["stimulus"])} '
                           f'**Observe:** {plain(item["observation"])}')
        for item in obligations:
            targets = ', '.join(item['targets'])
            rules = ', '.join(identity for identity in item['plan_items'] if identity in linked) or 'no linked ISA requirement'
            reason = '' if item['status'] == 'implemented' else ' ' + plain(item['reason'])
            section.append(f'- **Final review · {item["id"]}** ({item["status"]}, {plain(targets)}) · {rules}: '
                           f'{plain(item["requirement"])}{reason}')
        section.append('')

    for draft in drafts:
        label, focus = draft['label'], draft['review_focus']
        section.extend([f'### {label} · {", ".join(draft["issues"])} — {plain(draft["title"])}', '',
                        f'- **Review first:** `{focus["path"]}` in the [standalone patch](prs/{label}/changes.patch). {plain(focus["check"])}',
                        f'- **DUT focus:** {plain(focus["dut"])}'])
        review_links(draft['issues'])
    for item in pending:
        identity = item['id']
        section.extend([f'### Open finding · {identity}', '',
                        f'- **Review first:** [{identity}]({prefix}review-results/final.md#finding-{identity}) '
                        f'at {plain(item["location"])}: {plain(item["problem"])}',
                        f'- **Next action:** {plain(item["next_action"])}'])
        review_links([identity])
    return section
