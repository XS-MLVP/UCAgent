"""Portable, read-only checks for one DVSpec document snapshot, without a project or tool runtime."""

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from markdown_it import MarkdownIt

from .model_views import csr_appendix, is_generated, model_files, render_views, seal_document
from .verification_model import VerificationModel, parse_model


@dataclass(frozen=True)
class Package:
    """A checked four-file snapshot; its digest is not a verification result or a signature."""

    model: VerificationModel
    raw: str
    design: str
    sha256: str
    file_sha256: dict[str, str]


def read_file(directory: Path, name: str) -> bytes:
    """Read one regular file without following a package or member symlink."""
    path = directory / name
    if directory.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError(f'{path}: expected a regular document file')
    return path.read_bytes()


def validate_model(raw: str, module: str, config: str | None = None) -> VerificationModel:
    """Check the complete model and match the requested handoff identity."""
    model = parse_model(raw)
    if model.module != module or config is not None and model.config != config:
        raise ValueError(f'{model_files(module)[0]}: expected module={module}, config={config}; '
                         f'got module={model.module}, config={model.config}')
    return model


def authored_body(text: str) -> str:
    """Remove only the reserved model binding from an editable design, including stale bindings."""
    return re.sub(r'\r?\n\r?\n<!-- \w+_model\.yaml sha256:[0-9a-f]{64} -->\r?\n'
                  r'<!-- dvspec-authored:[0-9a-f]{64} -->(?:\r?\n|\Z)', '', text)


def design_navigation(tokens):
    """Collect real destinations and local links, not examples in code or comments."""
    explicit = Counter()
    headings = set()
    links = []
    for index, token in enumerate(tokens):
        if token.type == 'heading_open' and token.level == 0:
            title = ''.join(child.content for child in tokens[index + 1].children if child.type in {'text', 'code_inline'})
            slug = re.sub(r'[^\w -]', '', title).lower().replace(' ', '-')
            headings.add(slug)
        if token.type != 'inline' or not token.map:
            continue
        children = token.children or []
        for position, child in enumerate(children):
            if child.type == 'link_open':
                href = unquote(child.attrGet('href'))
                if href.startswith('#'):
                    links.append((href[1:], token.map[0] + 1))
            if child.type == 'html_inline' and position + 1 < len(children):
                match = re.fullmatch(r'<a id="([^"\s]+)">', child.content)
                if match and children[position + 1].type == 'html_inline' and children[position + 1].content == '</a>':
                    explicit[match[1]] += 1
    invalid = {key for key, count in explicit.items() if count != 1 or key in headings}
    invalid.update(key for key, _ in links if key not in headings and key not in explicit)
    return explicit, links, invalid


def validate_package(files: dict[str, bytes], module: str, config: str | None = None,
                     *, expected_sha256: str | None = None) -> Package:
    """Verify projections and navigation against the same bytes that the caller will consume."""
    names = model_files(module)
    for name in names:
        if name not in files:
            raise ValueError(f'{name}: missing document')
    source, design_name, plan, trace = names
    raw = files[source].decode()
    model = validate_model(raw, module, config)
    design = files[design_name].decode()
    if '\ufffd' in design:
        raise ValueError(f'{design_name}: 文本含 Unicode 替换字符 U+FFFD，请核对原文和文件编码')
    preview = is_generated(design)
    views = render_views(model, raw, preview=preview)
    for name, content in views.items():
        if files[name] != content.encode():
            raise ValueError(f'{name}: regenerate this projection from {source}')
    if not preview:
        body = authored_body(design)
        if model.csr_views and body.count(csr_appendix(model)) != 1:
            raise ValueError(f'{design_name}: refresh the CSR appendix from {source}')
        if seal_document(body, module, raw) != design:
            raise ValueError(f'{design_name}: review the edited design against {source} and refresh its binding')
        if any(f']({name})' not in body for name in (source, trace)):
            raise ValueError(f'{design_name}: link to {source} and {trace}')
        anchors, _, invalid = design_navigation(MarkdownIt('commonmark').enable('table').parse(body))
        destinations = set(re.findall(r'\]\(' + re.escape(design_name) + r'#([^)]+)\)', views[plan] + views[trace]))
        invalid.update(key for key in destinations if anchors[key] != 1)
        invalid.update(key for key in anchors if key.startswith(('BEH-', 'FEAT-'))
                       and key not in model.behaviors and key not in model.features)
        if invalid:
            raise ValueError(f'{design_name}: missing, duplicate or unknown anchors: {sorted(invalid)[:8]}')
    hashes = {name: hashlib.sha256(files[name]).hexdigest() for name in sorted(names)}
    manifest = ''.join(f'{name}:{digest}\n' for name, digest in hashes.items())
    checksum = hashlib.sha256(manifest.encode()).hexdigest()
    if expected_sha256 is not None and checksum != expected_sha256:
        raise ValueError(f'{module}: stale package; expected {expected_sha256}, got {checksum}')
    return Package(model, raw, design, checksum, hashes)


def load_package(directory: Path, module: str, config: str | None = None,
                 *, expected_sha256: str | None = None) -> Package:
    """Load the four required files only; do not resolve model SRC paths or read external evidence."""
    files = {name: read_file(directory, name) for name in model_files(module)}
    return validate_package(files, module, config, expected_sha256=expected_sha256)
