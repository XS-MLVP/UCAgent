"""Resolve specification citations against a closed set of local source files."""

from collections import defaultdict, deque
from pathlib import Path
from itertools import chain
import hashlib
import posixpath
import re
from urllib.parse import unquote

from toffee_ut.workspace.paths import direct_path, local_path


_HEADING = re.compile(r'^ {0,3}(#{1,6}|={1,6})\s+(.+?)\s*$')
_TITLE_ID = re.compile(r'\s*\{#([^{}\s]+)\}\s*$')
_BLOCK_ID = re.compile(r'\[\[([^,\]\s]+)(?:,[^\]]*)?\]\]|\[#([^\]\s]+)\]')
_INLINE_ID = re.compile(r'\[#([^\]\s]+)\]#')
_INLINE_END = re.compile(r'(?<!\s)#(?=$|[\s.,;:!?)\]，。！？）])')
_HTML_ID = re.compile(r'<a\s+(?:name|id)=["\']([^"\']+)["\']\s*>(?:</a>)?', re.I)
_LINK = re.compile(
    r'<<(?P<asciidoc>[^<>,\n]*)(?:,[^<>]*)?>>'
    r'|(?<!\w)xref:(?P<xref>[^\s\[]*)\[[^\]]*\]'
    r'|(?<!!)\[[^\]\n]*\]\(\s*<?(?P<markdown>[^)>\s]*)>?(?:\s+["\'][^)]*["\'])?\s*\)'
)
_SECTION = re.compile(
    r'(?:\b(?:section|chapter|clause)\s+|§\s*)(\d+(?:\.\d+)*)(?![\w-])'
    r'|第\s*(\d+(?:\.\d+)*)\s*(?:[章节条]|部分)|(?:参见|参考|见)\s*(\d+(?:\.\d+)*)\s*节', re.I
)
_NAMED_SECTION = re.compile(r'(?:\b(?:section|chapter|clause)\s+|见)\s*["“]([^"”]+)["”]', re.I)
_INSN = re.compile(
    r'\binsn:([\w.-]+)\['
    r'|(?:\binstruction\s+|\bas (?:defined|specified) (?:for|by)\s+|\bsimilar to\s+|\bexecut(?:e|ing)\s+'
    r'|\bequivalent to\s+|\bsee\s+|参见\s*|参照\s*|遵循\s*|执行\s*|指令\s*)'
    r'[\x60*]?([a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)+)(?![a-z0-9_-])'
    r'|(?<![a-z0-9_-])([a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)+)[\x60*]?(?:\s+instructions?\b|\s*指令)'
    r'|(?<![a-z0-9_-])([a-z][a-z0-9_-]*)[\x60*]?\s*指令'
    r'|\binstruction\s+[\x60*]?((?-i:[A-Z][A-Z0-9_-]+))(?![\w.-])'
    r'|\b((?-i:[A-Z][A-Z0-9_-]+))[\x60*]?\s+instruction\b', re.I
)
_LOCATION = re.compile(r'L([1-9]\d{0,8})(?:-L?([1-9]\d{0,8}))?')
_BLOCK = re.compile(r'^\s*(\x60{3,}|~{3,}|-{4,}|\.{4,}|/{4,})')
_MANUAL = re.compile(r'(?:参见|参考|依据|遵循)\s*([^，。；、]{1,48}?(?:手册|接口列表文档|规范))')


def _token(text):
    """Index only named locations, never arbitrary occurrences of a search term."""
    return next(s for s in text.groups() if s is not None)


def _document(lines, adoc):
    """Return block boundaries, anchor targets and lines eligible for link parsing."""
    names = defaultdict(set)
    headings, anchors, code = {}, defaultdict(set), set()
    fence = None
    for n, text in enumerate(lines, 1):
        opening = _BLOCK.match(text)
        if fence or (opening and (adoc or opening[1][0] in '~' + chr(96))):
            code.add(n)
            if fence:
                if text.strip() == fence:
                    fence = None
            else:
                fence = opening[1]
            continue
        if adoc and text.lstrip().startswith('//'):
            code.add(n)
            continue
        heading = _HEADING.match(text)
        if heading:
            headings[n] = len(heading[1])
            title = heading[2].rstrip('#').strip()
            explicit = _TITLE_ID.search(title)
            if explicit:
                anchors[n].add(explicit[1])
                title = title[:explicit.start()]
            else:
                slug = re.sub(r'[^\w\s-]', '', title.lower()).strip()
                anchors[n].add('_' + '_'.join(slug.split()) if adoc else '-'.join(slug.split()))
            anchors[n].add('section:' + title)
            number = re.match(r'^(?:第\s*|(?:Section|Chapter|Clause)\s+)?(\d+(?:\.\d+)*)(?:\.?\s|[章节条]|$)', title, re.I)
            if number:
                anchors[n].add('section:' + number[1])
            # Require an entire named instruction heading, not just a word match.
            insn = re.fullmatch(r'(?:Instruction\s+)?([\w-]+(?:\.[\w-]+)+)(?:\s+instruction)?', title, re.I)
            if insn and not any(key.casefold() == insn[1].casefold() for key in anchors.get(n - 1, ())):
                anchors[n].add('instruction:' + insn[1].casefold())
        if adoc:
            # A norm can end midway through the same line that starts another
            # norm. Preserve the whole physical line in both source ranges.
            for match in _BLOCK_ID.finditer(text):
                if not _INLINE_ID.match(text, match.start()):
                    anchors[n].add(_token(match))
        for match in _HTML_ID.finditer(text):
            anchors[n].add(match[1])

    # Attach a standalone label to the following section or paragraph. An empty
    # label cannot stand in for a nearby, unrelated clause.
    end = len(lines)
    stack = []
    for n in range(len(lines), 0, -1):
        text = lines[n - 1]
        if n in headings:
            while stack and headings[stack[-1]] > headings[n]:
                stack.pop()
            end = stack[-1] - 1 if stack else len(lines)
            if end and _BLOCK_ID.fullmatch(lines[end - 1].strip()):
                end -= 1
            stack.append(n)
        elif not text.strip() or n in code:
            end = n - 1
        elif n in anchors:
            standalone = (_BLOCK_ID.fullmatch(text.strip()) or _HTML_ID.fullmatch(text.strip()))
            if standalone and (end <= n or n + 1 in anchors and n + 1 not in headings):
                end = n - 1
            elif not standalone and re.search(r'#\s*$', text):
                end = n
        if n in anchors:
            for key in anchors[n]:
                names[key].add((n, end))
                if re.fullmatch(r'[\w-]+(?:\.[\w-]+)*', key):
                    names['instruction:' + key.casefold()].add((n, end))
            if n not in headings:
                end = n - 1
    if adoc:
        closing = None
        for n in range(len(lines), 0, -1):
            text = lines[n - 1]
            if not text.strip() or n in code or n in headings or _BLOCK_ID.fullmatch(text.strip()):
                closing = None
                continue
            markers = list(_INLINE_END.finditer(text))
            for tag in reversed(list(_INLINE_ID.finditer(text))):
                while markers and markers[-1].start() >= tag.end():
                    closing = n
                    markers.pop()
                names[tag[1]].add((n, closing or n - 1))
                closing = None
            if markers:
                closing = n
    return names, code


def _links(path, text):
    """Yield syntactic references only. Includes and remote links are never read."""
    for link in _LINK.finditer(text):
        ref = unquote(link[link.lastgroup].strip())
        doc, mark, label = ref.partition('#')
        if mark or link.lastgroup == 'markdown' or doc.lower().endswith(('.adoc', '.md')):
            if doc.startswith('/') or re.match(r'^[A-Za-z][\w+.-]*:', doc):
                yield link.lastgroup, dict(path=doc, anchor=label)
                continue
            target = posixpath.normpath(posixpath.join(posixpath.dirname(path), doc)) if doc else path
            if doc and not posixpath.splitext(doc)[1] and link.lastgroup == 'asciidoc':
                target += '.adoc'
            label_line = _LOCATION.fullmatch(label)
            if label_line:
                yield link.lastgroup, dict(path=target, line=int(label_line[1]),
                                           end=int(label_line[2] or label_line[1]))
            elif label or mark or not doc:
                yield link.lastgroup, dict(path=target, anchor=label)
            else:
                yield link.lastgroup, dict(path=target)
        else:
            yield link.lastgroup, dict(anchor=ref)
    plain = _LINK.sub(' ', text)
    for regex in (_SECTION, _NAMED_SECTION):
        for ref in regex.finditer(plain):
            yield 'section', dict(anchor='section:' + _token(ref))
    for ref in _INSN.finditer(plain):
        yield 'instruction', dict(anchor='instruction:' + _token(ref).casefold())
    for ref in _MANUAL.finditer(plain):
        yield 'manual', dict(anchor=ref[1])


def _note_context(lines, skipped, norms, selected):
    """Return structural context around cited AsciiDoc notes. A nearby norm is never a replacement."""
    i = 0
    while i < len(lines):
        text = lines[i].strip()
        if i + 1 in skipped or not (text == '[NOTE]' or text.startswith('NOTE: ')):
            i += 1
            continue
        start = i + 1
        i += 1
        complete = True
        if text == '[NOTE]' and i < len(lines) and re.fullmatch('={4,}', lines[i].strip()):
            marker = lines[i].strip()
            i += 1
            while i < len(lines) and (i + 1 in skipped or lines[i].strip() != marker):
                i += 1
            complete = i < len(lines)
            if complete:
                i += 1
        else:
            while i < len(lines) and lines[i].strip() and not _HEADING.match(lines[i]):
                i += 1
        hits = sorted(n for n in selected if start <= n <= i)
        if not hits:
            continue
        prev = start - 1
        while prev > 0 and not lines[prev - 1].strip():
            prev -= 1
        adjacent = [dict(line=first, end=last) for first, last in sorted(norms) if last == prev]
        yield dict(
            kind='explanatory_note',
            line=start,
            end=i,
            closed=complete,
            cited=hits,
            preceding_marked_norm=adjacent[0] if len(adjacent) == 1 else None,
        )


def contract_context(workspace, specifications, citations, *, dependencies=(), note_context=False, max_depth=3,
                     max_lines=160, max_chars=32000, max_refs=64, max_bytes=8*1024**2):
    """Return a deterministic JSON-compatible transitive citation context.

    Roots are {path, line, quote?}. Each dependency maps one such source to a
    target {path, line, end?} or {anchor, path?}. Explicit paths are relative to
    the workspace, links are relative to the document. No files other than the
    registered specifications may become evidence. Each limit is a hard cap.
    """
    if any(type(v) is not int or v < 0 for v in (max_depth, max_lines, max_chars, max_refs, max_bytes)):
        raise ValueError('Expected nonnegative integer reference limits')
    documents, index, skipped = {}, defaultdict(set), {}
    normative = defaultdict(set)
    digests, gaps, edges = {}, [], []
    pending, selected, expanded = deque(), defaultdict(dict), set()
    declared = defaultdict(list)
    truncated = False
    chars = count = refs = 0

    def gap(reason, source, reference):
        nonlocal truncated
        if reason.startswith('limit_'):
            truncated = True
        gaps.append(dict(reason=reason, source=source, reference=reference))

    specifications = set(specifications)
    for path in sorted(specifications):
        file = direct_path(local_path(workspace, path))
        if '.ucagent' in Path(path).parts or Path(path).as_posix() != path:
            raise ValueError('Invalid independent specification path')
        try:
            if not file.is_file() or file.stat().st_nlink != 1:
                gap('unavailable_document', {}, path)
                continue
            with file.open('rb') as handle:
                raw = handle.read(max_bytes + 1)
            if len(raw) > max_bytes:
                gap('limit_bytes', {}, path)
                continue
            max_bytes -= len(raw)
            lines = raw.decode('utf-8').splitlines()
        except (OSError, UnicodeDecodeError):
            gap('unavailable_document', {}, path)
            continue
        digests[path] = hashlib.sha256(raw).hexdigest()
        documents[path] = lines
        names, skipped[path] = _document(lines, file.suffix.lower() in {'.adoc', '.asciidoc'})
        for name, spans in names.items():
            index[name].update((path, first, last) for first, last in spans)
            if name.startswith('norm:'):
                normative[path].update((first, last) for first, last in spans if last > first)

    def resolve(ref, source, kind):
        if not isinstance(ref, dict):
            raise ValueError('A reference must be a mapping')
        path, line, name = (ref.get(k) for k in ('path', 'line', 'anchor'))
        if (path is not None and not isinstance(path, str)) or (name is not None and not isinstance(name, str)):
            raise ValueError('Reference paths and anchors must be strings')
        if (kind == 'source' and (not path or line is None or 'end' in ref)
                or name is not None and ('line' in ref or 'end' in ref)):
            gap('invalid_reference', source, ref)
            return
        if path is not None and path not in documents:
            gap('unregistered_document' if path not in specifications else 'unavailable_document', source, ref)
            return
        if name is not None:
            choices = {x for x in index.get(name, ()) if path is None or path == x[0]}
            if not name or len(choices) != 1:
                gap('ambiguous' if choices else 'unresolved', source, ref)
                return
            path, first, last = next(iter(choices))
        elif line is not None:
            first, last = line, ref.get('end', line)
        elif kind in ('markdown', 'xref', 'asciidoc') and path:
            first, last = 1, len(documents[path])
        else:
            gap('invalid_reference', source, ref)
            return
        if (not path or type(first) is not int or type(last) is not int
                or not 1 <= first <= last <= len(documents[path])):
            gap('invalid_range', source, ref)
            return
        original = documents[path][first - 1]
        if 'sha256' in ref and ref['sha256'] != digests[path]:
            gap('digest_mismatch', source, ref)
            return
        if 'quote' in ref and (not isinstance(ref['quote'], str) or not ref['quote'].strip()
                               or ref['quote'] not in original):
            gap('quote_mismatch', source, ref)
            return
        if not original.strip() and first == last:
            gap('empty_line', source, ref)
            return
        return path, first, last

    def add(span, depth):
        nonlocal count, chars
        if span in expanded:
            return
        expanded.add(span)
        path, first, last = span
        for n in range(first, last + 1):
            if n in selected[path]:
                continue
            text = documents[path][n - 1]
            if count >= max_lines or chars + len(text) > max_chars:
                gap('limit_lines' if count >= max_lines else 'limit_chars',
                    dict(path=path, line=n), dict(path=path, line=first, end=last))
                break
            selected[path][n] = text
            count += 1
            chars += len(text)
            pending.append((path, n, depth))

    for dep in dependencies:
        if not isinstance(dep, dict) or set(dep) != {'source', 'target'} or not isinstance(dep['target'], dict):
            raise ValueError('Each dependency must contain source and target mappings')
        source, target = dep['source'], dep['target']
        span = resolve(source, {}, 'source')
        if span:
            declared[span[0], span[1]].append(('declared', target))
    roots = []
    for root in citations:
        span = resolve(root, {}, 'source')
        if span:
            roots.append(span)
            add(span, 0)
    # Preserve the precise cited line. Include the complete marked norm
    # separately so a sentence split across lines cannot lose its conditions.
    for path, line, _ in roots:
        for first, last in sorted(normative[path]):
            if first <= line <= last:
                add((path, first, last), 0)
    if not count and not gaps:
        gap('empty_citations', {}, {})
    while pending:
        path, n, depth = pending.popleft()
        origin = dict(path=path, line=n)
        auto = _links(path, documents[path][n - 1]) if n not in skipped[path] else ()
        seen = set()
        for kind, ref in chain(declared[path, n], auto):
            key = (kind, tuple(sorted(ref.items())))
            if key in seen:
                continue
            seen.add(key)
            if refs >= max_refs:
                gap('limit_refs', origin, ref)
                pending.clear()
                break
            refs += 1
            span = resolve(ref, origin, kind)
            if not span:
                if kind == 'instruction' and gaps[-1]['reason'] == 'unresolved':
                    gaps[-1]['navigation_only'] = True
                continue
            doc, first, last = span
            target = dict(path=doc, line=first, end=last)
            if 'anchor' in ref:
                target['anchor'] = ref['anchor']
            edges.append(dict(source=origin, kind=kind, target=target))
            if span not in expanded and depth >= max_depth:
                gap('limit_depth', origin, target)
                continue
            add(span, depth + 1)
    # Supply structural context after all requested clauses under the same budget.
    # It is navigation only. Do not follow new links or manufacture an obligation.
    notes = []
    if note_context:
        for path in sorted({p for p, n, end in roots}):
            if Path(path).suffix.lower() not in {'.adoc', '.asciidoc'}:
                continue
            cited = {n for p, n, end in roots if p == path}
            for block in _note_context(documents[path], skipped[path], normative[path], cited):
                nearby = block['preceding_marked_norm']
                for span in filter(None, (nearby, block)):
                    add((path, span['line'], span['end']), 0)
                complete = block['closed'] and all(
                    n in selected[path] for span in filter(None, (nearby, block))
                    for n in range(span['line'], span['end'] + 1))
                notes.append(dict(path=path, **block, complete=complete))
    sources = {path: dict(sha256=digests[path], lines=[dict(line=n, text=text) for n, text in sorted(rows.items())])
               for path, rows in sorted(selected.items()) if rows}
    return dict(status='incomplete' if gaps else 'complete', sources=sources,
                edges=edges, gaps=gaps, truncated=truncated, **({'note_context': notes} if notes else {}))
