"""Validate compact evidence locations and produce auditable, locator-only addenda."""

from collections import defaultdict
from copy import deepcopy
import hashlib
import json
import re

from ..validation import fingerprint

_LABEL = re.compile(r'[SRT][1-9]\d*')
_TOKEN = re.compile(r'([SRT][1-9]\d*)L([1-9]\d*)')
_INLINE = re.compile(r'(?<![A-Za-z0-9_])([SRT]\d+L\d+)(?![A-Za-z0-9_])')
_FIELDS = {'spec_refs': 'S', 'rtl_refs': 'R', 'test_refs': 'T', 'layer_refs': None}


def packet_digest(material):
    """The panel protocol hashes canonical UTF-8 (not ASCII escaped) JSON."""
    raw = json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _lines(material):
    """Only accept verbatim, numbered rows in the actual review packet."""
    out = {}
    for name, source in material['sources'].items():
        if not _LABEL.fullmatch(name):
            raise ValueError('Invalid packet source label')
        for row in source['text'].splitlines():
            token, sep, body = row.partition(' ')
            m = _TOKEN.fullmatch(token)
            if not sep or not m or m[1] != name or token in out:
                raise ValueError('Ambiguous or malformed packet row')
            out[token] = body
    return out


def _walk(value, path=()):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, list):
        for i, entry in enumerate(value):
            yield from _walk(entry, (*path, i))
    elif isinstance(value, dict):
        for key, entry in value.items():
            yield from _walk(entry, (*path, key))


def _check_catalog(material, catalog, read_source, index):
    if catalog['packet'] != packet_digest(material) or set(catalog['references']) != set(material['sources']):
        raise ValueError('Different registered evidence packet')
    allowed = set()
    for name, ref in catalog['references'].items():
        raw = read_source(ref['source'])
        if hashlib.sha256(raw).hexdigest() != ref['digest']:
            raise ValueError('Different source revision: ' + name)
        src = raw.decode().splitlines()
        for n in ref['lines']:
            token = name + 'L' + str(n)
            if (
                type(n) is not int
                or not 1 <= n <= len(src)
                or token not in index
                or token in allowed
                or not src[n - 1].startswith(index[token])
                or not index[token].strip()
            ):
                raise ValueError('Inconsistent source row: ' + token)
            allowed.add(token)
    return allowed


def inspect_panel(material, opinion, *, catalog=None, read_source=None):
    """Inspect references in lists and prose. Never search the preceding/following line."""
    if (
        not isinstance(opinion, dict)
        or not isinstance(opinion.get('layers', {}), dict)
        or not isinstance(material, dict)
        or not isinstance(material.get('sources'), dict)
    ):
        raise ValueError('Expected a source packet and a structured opinion')
    index = _lines(material)
    allowed = {key for key, text in index.items() if text.strip()}
    if catalog is not None:
        if not read_source:
            raise ValueError('An independently verified source reader is required')
        allowed = _check_catalog(material, catalog, read_source, index)
    sites = defaultdict(list)
    defects = []
    for field in ('spec_refs', 'test_refs', 'rtl_refs'):
        if not isinstance(opinion.get(field), list):
            raise ValueError('Expected all three reference arrays')
    for scope in (opinion, opinion.get('layers', {})):
        for field in _FIELDS:
            if field not in scope:
                continue
            values = scope[field]
            if not isinstance(values, list) or not all(isinstance(s, str) for s in values):
                raise ValueError('Expected an array of string references')
            if len(set(values)) != len(values):
                defects.append('duplicate_reference:' + field)
    for path, text in _walk(opinion):
        if len(path) >= 2 and path[-2] in _FIELDS:
            prefix = _FIELDS[path[-2]]
            if not _TOKEN.fullmatch(text) or (prefix and not text.startswith(prefix)):
                defects.append('malformed_reference:' + text)
            sites[text].append(list(path))
        else:
            for match in _INLINE.finditer(text):
                sites[match[1]].append(list(path))
    missing = sorted(set(sites) - allowed)
    valid = sorted(set(sites) & allowed)
    context = []
    for ref in missing:
        m = _TOKEN.fullmatch(ref)
        if not m or m[1] not in material['sources']:
            defects.append('unknown_source:' + ref)
        context.append(
            dict(
                ref=ref,
                sites=sites[ref],
                reason='blank' if ref in index and not index[ref].strip() else 'not_in_reviewable_packet',
            )
        )
    checks = {}
    if 'observations' in opinion:
        from .samples import panel_samples
        results = panel_samples(material, opinion['observations'])
        checks['observations'] = results
        for result in results:
            if result['status'] != 'match':
                defects.append('sample_' + result['status'] + ':' + result['node'])
    if 'required_samples' in material:
        from .samples import missing_sites
        absent = missing_sites(material['required_samples'], checks.get('observations', []))
        if absent:
            checks['missing_samples'] = absent
            defects.append('missing_required_samples')
    status = 'blocked' if defects else 'needs_citation' if missing else 'verified'
    return dict(
        **checks,
        status=status,
        material=packet_digest(material),
        opinion=fingerprint(opinion),
        registry=fingerprint(catalog) if catalog is not None else None,
        accepted=valid,
        issues=context,
        defects=sorted(set(defects)),
    )


def correction_request(material, opinion, *, catalog=None, read_source=None):
    """A correction cannot influence the diagnosis. The reviewer only gets disputed text and source rows."""
    result = inspect_panel(material, opinion, catalog=catalog, read_source=read_source)
    if result['status'] != 'needs_citation':
        raise ValueError('Only isolated, repairable locator errors can be supplemented')
    refs = {v['ref'] for v in result['issues']}
    names = {_TOKEN.fullmatch(ref)[1] for ref in refs}
    text = [
        dict(field=list(path), text=s)
        for path, s in _walk(opinion)
        if s not in refs and any(m[1] in refs for m in _INLINE.finditer(s))
    ]
    return dict(
        ticket=fingerprint(result),
        issues=result['issues'],
        passages=text,
        sources={
            k: v
            for k, v in _lines(material).items()
            if k.strip()
            and _TOKEN.fullmatch(k)[1] in names
            and v.strip()
            and (
                catalog is None
                or int(_TOKEN.fullmatch(k)[2]) in catalog['references'][_TOKEN.fullmatch(k)[1]]['lines']
            )
        },
    )


def supplement_panel(material, opinion, response, *, catalog=None, read_source=None):
    """Accept only explicitly attested unique quotations. Return a new view, never edit the source ballot."""
    if catalog is None or read_source is None:
        raise ValueError('Supplement requires a registered packet and pinned sources')
    req = correction_request(material, opinion, catalog=catalog, read_source=read_source)
    if (
        not isinstance(response, dict)
        or set(response) != {'ticket', 'corrections'}
        or response['ticket'] != req['ticket']
        or not isinstance(response['corrections'], list)
    ):
        raise ValueError('Stale ticket, or an attempt to change more than citations')
    missing = {v['ref'] for v in req['issues']}
    fixes = {}
    for row in response['corrections']:
        if not isinstance(row, dict) or set(row) != {'ref', 'target', 'quote'}:
            raise ValueError('Only a citation, replacement locator and exact quote are admissible')
        ref, new, quote = (row[k] for k in ('ref', 'target', 'quote'))
        if not all(isinstance(v, str) for v in (ref, new, quote)) or ref not in missing or ref in fixes:
            raise ValueError('Unexpected or duplicate correction')
        label = _TOKEN.fullmatch(ref)[1]
        if new not in req['sources'] or _TOKEN.fullmatch(new)[1] != label:
            raise ValueError('Target is not a registered row of the same source')
        if not quote.strip() or quote != quote.strip() or len(quote.splitlines()) != 1:
            raise ValueError('An exact single-line quote is required')
        matches = [x for x, t in req['sources'].items() if _TOKEN.fullmatch(x)[1] == label and quote in t]
        if matches != [new] or (len(quote) < 12 and quote != req['sources'][new].strip()):
            raise ValueError('Absent, ambiguous, or insufficient quote')
        registered = catalog['references'][label]
        raw = read_source(registered['source'])
        if hashlib.sha256(raw).hexdigest() != registered['digest']:
            raise ValueError('Source changed while checking addendum')
        # The excerpt may omit duplicates, including copies in a non-applicable chapter.
        locations = [n for n, s in enumerate(raw.decode().splitlines(), 1) if quote in s]
        if locations != [int(_TOKEN.fullmatch(new)[2])]:
            raise ValueError('Quote is not unique in the registered source')
        fixes[ref] = new
    if set(fixes) != missing or len(set(fixes.values())) != len(fixes):
        raise ValueError('Unresolved or conflated references')
    corrected = deepcopy(opinion)
    for path, text in _walk(opinion):
        if not path:
            continue
        new = _INLINE.sub(lambda m: fixes.get(m[1], m[1]), text)
        if new == text:
            continue
        if path[-1] in ('verdict', 'mechanism', 'contract', 'intent', 'path'):
            raise ValueError('Do not change decision fields')
        parent = corrected
        for key in path[:-1]:
            parent = parent[key]
        parent[path[-1]] = new
    checked = inspect_panel(material, corrected, catalog=catalog, read_source=read_source)
    if checked['status'] != 'verified':
        raise ValueError('The complete addendum still fails the citation checks')
    return dict(
        status='locator_verified',
        ticket=req['ticket'],
        original=fingerprint(opinion),
        corrections=response['corrections'],
        corrected=corrected,
        check=checked,
        scope='location_only',
    )


def review_citations(workspace, facts, review):
    """Report *every* bad physical locator at once, before the normal signed gates.

    A suggested site never modifies the proposal. A new draft must pass all
    attribution, scope, version, role and independence checks.
    """
    from toffee_ut.workspace.paths import direct_path, local_path
    from . import Citation
    from .assessment import version_matches

    issues = []
    corpus = {}
    valid = 0

    def visit(value, site=(), version=None):
        nonlocal valid
        if isinstance(value, Citation):
            ref = value

            def problem(reason, **fields):
                issues.append(dict(field=list(site), reason=reason, citation=ref.model_dump(), **fields))

            meta = facts['files'].get(ref.path)
            if not meta or 'error' in meta:
                problem('unregistered_or_unreadable_source')
                return
            if ref.path not in corpus:
                path = direct_path(local_path(workspace, ref.path))
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != meta['sha256']:
                    raise ValueError('Source changed during citation preflight')
                corpus[ref.path] = data.decode().splitlines()
            if version and not version_matches(workspace, facts['files'], ref.path, version):
                problem('wrong_revision')
                return
            text = corpus[ref.path]
            if not ref.quote.strip() or len(ref.quote.splitlines()) != 1:
                problem('invalid_quote')
                return
            if 1 <= ref.line <= len(text) and ref.quote in text[ref.line - 1]:
                valid += 1
                return
            # Use an exact unique literal in this same pinned file. No nearest-line fallback.
            candidates = [i for i, v in enumerate(text, 1) if ref.quote in v]
            hint = {}
            if len(candidates) == 1 and (
                len(ref.quote) >= 12 or text[candidates[0] - 1].strip() == ref.quote
            ):
                hint = dict(candidate_line=candidates[0], candidate_sha256=meta['sha256'])
            reason = (
                'out_of_range'
                if ref.line > len(text)
                else 'blank'
                if not text[ref.line - 1].strip()
                else 'mismatch'
            )
            problem(reason, **hint)
        elif hasattr(value, 'model_fields_set'):
            for field in type(value).model_fields:
                visit(getattr(value, field), (*site, field), getattr(value, 'version', None))
        elif isinstance(value, dict):
            for k, v in value.items():
                visit(v, (*site, k))
        elif isinstance(value, list):
            for i, v in enumerate(value):
                visit(v, (*site, i))

    visit(review)
    context = {
        key: v['note_context']
        for key, v in facts.get('contracts', {}).get('claims', {}).items()
        if v.get('note_context')
    }
    return dict(
        status='needs_citation' if issues else 'verified',
        proposed=fingerprint(review.model_dump()),
        valid=valid,
        issues=issues,
        scope='locations_only',
        **({'note_context': context} if context else {}),
    )


def panel_command(packet_path, opinion_path, *, catalog=None, root=None, reply=None, request=False):
    """CLI adapter. A source registry is provided by the operator, never by the opinion."""
    from pathlib import Path
    from toffee_ut.workspace.paths import direct_path, local_path
    from .intake import _object, _invalid_constant

    def load(p):
        return json.loads(p.read_bytes(), object_pairs_hook=_object, parse_constant=_invalid_constant)

    packet = load(packet_path)
    ballot = load(opinion_path)
    if isinstance(ballot, dict) and 'opinion' in ballot:
        ballot = ballot['opinion']
    if not isinstance(packet, dict) or not isinstance(ballot, dict):
        raise ValueError('Expected packet and opinion objects')
    if (catalog is None) != (root is None):
        raise ValueError('Use --catalog with --source-root')
    opts = {}
    if catalog is not None:
        records = load(catalog)
        rows = records if isinstance(records, list) else [records]
        selected = [r for r in rows if r.get('packet') == packet_digest(packet)]
        if len(selected) != 1:
            raise ValueError('Expected exactly one matching registered packet')

        def source(name):
            if '.ucagent' in Path(name).parts:
                raise ValueError('Invalid evidence source')
            return direct_path(local_path(root.resolve(), name)).read_bytes()

        opts = dict(catalog=selected[0], read_source=source)
    if reply:
        if not opts:
            raise ValueError('A verified source catalog is required for a citation addendum')
        return supplement_panel(packet, ballot, load(reply), **opts)
    if request:
        return correction_request(packet, ballot, **opts)
    return inspect_panel(packet, ballot, **opts)
