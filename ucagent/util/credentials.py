"""Private service credentials shared by adapters and launchers."""


def credential(path):
    """Read one opaque line without including its contents in errors."""
    if path is None:
        return ""
    value = path.expanduser().read_text(encoding="utf-8").rstrip("\r\n")
    if not value or "\n" in value or "\r" in value:
        raise ValueError("Credential files must contain one nonempty line")
    return value
