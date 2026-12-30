"""Verify source citations and cached model inputs before importing a review.

The caller selects the receipt file and supplies its independently frozen digest.
The request is the exact JSON body about to be used, never a model name or a
previously stored digest. No credentials, request text or model calls are needed.
"""
import hashlib
import json
from pathlib import Path
import re

from pydantic import BaseModel
from toffee_ut.workspace.paths import direct_path, local_path

from ..validation import fingerprint


def check_citation(workspace, facts, citation):
    """Check a verbatim single-line excerpt against an explicit frozen specification."""
    if isinstance(citation, BaseModel):
        citation = citation.model_dump()

    def reject(reason):
        return dict(ok=False, gaps=[reason], citation=None, sha256=None)

    if not isinstance(citation, dict):
        return reject('citation_requires_path_line_quote')
    name, number, quote = (citation.get(key) for key in ('path', 'line', 'quote'))
    if (not isinstance(name, str) or not name or type(number) is not int or number < 1
            or not isinstance(quote, str) or not quote.strip() or len(quote.splitlines()) != 1):
        return reject('citation_requires_path_line_quote')
    if citation.keys() - {'path', 'line', 'quote', 'sha256', 'version'}:
        return reject('unknown_citation_field')
    plan = facts['plan']
    if (name not in plan['specifications'] or name in plan.get('documents', ())
            or Path(name).name.lower() == 'catalog.json' or '.ucagent' in Path(name).parts):
        return reject('unregistered_specification')
    registered = facts['files'].get(name, {}).get('sha256')
    if not registered:
        return reject('missing_specification_fingerprint')
    try:
        base = Path(workspace).resolve()
        path = direct_path(local_path(base, name))
        if path.relative_to(base).as_posix() != name or not path.is_file() or path.stat().st_nlink != 1:
            return reject('invalid_specification_path')
        data = path.read_bytes()
        text = data.decode('utf-8')
    except (OSError, ValueError, RuntimeError):
        return reject('unreadable_specification')
    digest = hashlib.sha256(data).hexdigest()
    if digest != registered or citation.get('sha256', digest) != digest:
        return reject('specification_hash_mismatch')
    if 'version' in citation:
        version = citation['version']
        if not isinstance(version, str) or not version.strip():
            return reject('specification_version_mismatch')
        if version.startswith('sha256:'):
            matches = version == 'sha256:' + digest
        else:
            matches = re.search(r'(?<![\w.])' + re.escape(version) + r'(?!\w|\.\d)', text)
        if not matches:
            return reject('specification_version_mismatch')
    lines = text.splitlines()
    if number > len(lines):
        return reject('specification_line_out_of_range')
    if quote not in lines[number - 1]:
        return reject('specification_quote_mismatch')
    return dict(ok=True, gaps=[], citation=dict(path=name, line=number, quote=quote), sha256=digest)


def _object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError('duplicate JSON key')
        result[name] = value
    return result


def _invalid_constant(_):
    raise ValueError('invalid JSON number')


def _decode(data, label, gaps):
    if not isinstance(data, bytes) or not data.strip():
        gaps.append('missing_' + label)
        return {}
    try:
        value = json.loads(data.decode('utf-8'), object_pairs_hook=_object, parse_constant=_invalid_constant)
        if isinstance(value, dict):
            return value
    except (ValueError, RecursionError):
        pass
    gaps.append('invalid_' + label)
    return {}


def inspect_receipt(workspace, facts, receipt: bytes, *, current_request: bytes | None, origin: str,
                    receipt_sha256: str, review_sha256: str | None = None):
    """Check an operator-pinned receipt, collecting gaps without filling in missing evidence.

    For formal imports pass fingerprint(dict(claim=..., assessment=...)) as
    review_sha256. A standalone review may have a spec list at the top level.
    Old spec_line-only records always require a new citation. Matching a digest
    establishes input identity, not the correctness of the model's conclusion.
    """
    gaps = []
    entry = _decode(receipt, 'receipt', gaps)
    request = _decode(current_request, 'current_request', gaps)
    digest = hashlib.sha256(receipt).hexdigest() if isinstance(receipt, bytes) else None
    request_digest = hashlib.sha256(current_request).hexdigest() if isinstance(current_request, bytes) else None
    if not digest or digest != receipt_sha256:
        gaps.append('receipt_hash_mismatch')
    if not isinstance(origin, str) or not origin.strip():
        gaps.append('missing_receipt_origin')
    if not request_digest or request_digest != entry.get('input'):
        gaps.append('request_hash_mismatch')
    messages = request.get('messages')
    if (not isinstance(messages, list) or not messages
            or not all(isinstance(msg, dict) and isinstance(msg.get('role'), str) and msg['role'].strip()
                       for msg in messages)
            or not any(isinstance(m.get('content'), str) and m['content'].strip()
                       or isinstance(m.get('content'), list) and m['content'] for m in messages)):
        gaps.append('missing_request_messages')
    model = entry.get('model')
    if not isinstance(model, str) or not model.strip() or model != request.get('model'):
        gaps.append('model_mismatch')
    if not isinstance(entry.get('id'), str) or not entry['id'].strip():
        gaps.append('missing_response_id')
    if entry.get('finish') != 'stop':
        gaps.append('incomplete_response')
    review = entry.get('review')
    if not isinstance(review, dict):
        gaps.append('missing_review')
        review = {}
    try:
        review_digest = fingerprint(review)
    except (ValueError, UnicodeError, RecursionError):
        review_digest = None
        gaps.append('invalid_review')
    if review_sha256 is not None and review_sha256 != review_digest:
        gaps.append('review_hash_mismatch')
    claim = review.get('claim', review)
    refs = claim.get('spec') if isinstance(claim, dict) else None
    if not isinstance(refs, list) or not refs:
        refs = []
        gaps.append('missing_specification_citation')
    if 'spec_line' in review or isinstance(claim, dict) and 'spec_line' in claim:
        gaps.append('unbound_spec_line')
    checked, revisions = [], {}
    for i, ref in enumerate(refs):
        found = check_citation(workspace, facts, ref)
        if not found['ok']:
            gaps.extend(f'spec[{i}].{issue}' for issue in found['gaps'])
        elif found['citation'] in checked:
            gaps.append(f'spec[{i}].duplicate_citation')
        else:
            checked.append(found['citation'])
            revisions[found['citation']['path']] = found['sha256']
    recorded = entry.get('input')
    provenance = dict(origin=origin, receipt_sha256=digest, request_sha256=request_digest,
                      recorded_input=recorded if isinstance(recorded, str) and re.fullmatch(
                          '[a-f0-9]{64}', recorded) else None,
                      review_sha256=review_digest, model=model if isinstance(model, str) else None,
                      id=entry.get('id') if isinstance(entry.get('id'), str) else None,
                      specifications=revisions)
    return dict(ok=not gaps, reusable=not gaps, gaps=gaps,
                accepted_citations=[] if gaps else checked, provenance=provenance)
