"""File-only, single-turn review batches on UCAgent's Super/Sub service."""

from hashlib import sha256

from .receipts import canonical


def seal(path, data):
    raw = data if isinstance(data, bytes) else canonical(data).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.is_symlink() or path.read_bytes() != raw:
            raise ValueError(f"Changed frozen file {path.name}")
    else:
        with path.open("xb") as out:
            out.write(raw)
        path.chmod(0o400)
    return sha256(raw).hexdigest()
