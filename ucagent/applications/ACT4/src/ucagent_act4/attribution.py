"""Distinguish generation-run credit from the original authorship of ACT sources."""

from fnmatch import fnmatchcase
import hashlib
from itertools import takewhile
from pathlib import Path

from .generation_assets import GENERATION_EXTENSION_PATHS
from .xiangshan_bundle import safe_path


APPLICATION_URL = 'https://github.com/XS-MLVP/UCAgent/tree/main/ucagent/applications/ACT4'
APPLICATION_LINK = f'[UCAgent ACT4]({APPLICATION_URL})'
SOURCE_MARKER = 'Generated/Assisted by UCAgent'
SOURCE_COMMENT = f'# {SOURCE_MARKER}（{APPLICATION_URL}）'
PR_COAUTHOR = 'Co-authored-by: UnityChip verfication AI-Agent<unitychip@bosc.ac.cn>'
GENERATOR_PATTERNS = tuple(pattern for pattern in GENERATION_EXTENSION_PATHS
                           if pattern.startswith('generators/testgen/') and pattern.endswith('.py'))


class SourceAttributionError(ValueError):
    """Identify the working source and correction without modifying reviewed assets."""

    def __init__(self, name: str, correction: str):
        super().__init__(f'{name}: {correction}')
        self.name = name
        self.correction = correction


def validate_source_attribution(original: Path, working: Path, before: dict, after: dict) -> None:
    """Check new testgen implementation headers against the imported tree, not manifest labels."""
    original_hashes = {entry['sha256'] for entry in before.values() if entry['kind'] == 'file'}
    comment = SOURCE_COMMENT.encode()
    marker = SOURCE_MARKER.encode()
    for name, entry in after.items():
        if entry['kind'] != 'file' or before.get(name) == entry or entry['sha256'] in original_hashes:
            continue
        content = safe_path(working, name).read_bytes()
        generator = Path(name).name != '__init__.py' and any(fnmatchcase(name, pattern) for pattern in GENERATOR_PATTERNS)
        if generator and name not in before:
            lines = content.splitlines(keepends=True)
            header = takewhile(lambda line: not line.strip() or line.startswith(b'#'), lines)
            if content.count(marker) != 1 or not any(line.rstrip(b'\r\n') == comment for line in header):
                raise SourceAttributionError(name, f'Put exactly one standalone comment in the new generator header: {SOURCE_COMMENT}')
            unmarked = b''.join(line for line in lines if line.rstrip(b'\r\n') != comment)
            if hashlib.sha256(unmarked).hexdigest() in original_hashes:
                raise SourceAttributionError(name, 'Remove the new UCAgent header from this copy of an imported source')
        elif marker in content:
            previous = (safe_path(original, name).read_bytes() if before.get(name, {}).get('kind') == 'file' else b'')
            if content.count(marker) > previous.count(marker):
                raise SourceAttributionError(name, 'Remove the added UCAgent attribution; credit this change in the manifest and PR, not in this file')
