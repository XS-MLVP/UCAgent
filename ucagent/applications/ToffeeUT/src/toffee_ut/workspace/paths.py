"""Workspace-safe paths, input fingerprints and atomic JSON files."""

from contextlib import contextmanager
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile


def local_path(workspace, relative, *, allow_root=False):
    """Resolve a relative path without permitting lexical or symlink escapes."""
    root = Path(workspace).resolve()
    if not isinstance(relative, str) or not relative.strip() or "\x00" in relative or "\\" in relative:
        raise ValueError(
            f"路径必须是工作区内的相对路径：需要非空字符串，且不能含反斜杠或空字符，实际收到 {relative!r}。"
            "这类路径无法在工作区内安全解析，后续读写可能越界。"
            "请改为形如 'ut_project/...' 的相对路径。")
    part = Path(relative)
    if part.is_absolute() or ".." in part.parts:
        raise ValueError(
            f"路径 {relative!r} 必须是工作区内的相对路径且不能包含 '..'。"
            "绝对路径或上级目录跳转会把读写带到工作区之外。请改用规范化的相对路径。")
    target = root / part
    try:
        resolved = target.resolve()
    except (OSError, RuntimeError) as error:
        raise ValueError(
            f"无法解析工作区路径 {relative!r}（可能包含失效的符号链接或不可访问的上级目录）。"
            "无法解析时不能安全读写该位置。请核对路径及链接目标后重试。") from error
    if not resolved.is_relative_to(root) or (resolved == root and not allow_root):
        raise ValueError(
            f"路径 {relative!r} 解析后落在允许的工作区之外或就是工作区根目录本身，"
            f"实际解析为 {resolved}（稳定标识 escapes workspace）。"
            "此类路径会让阶段读写越过工作区边界。"
            "请改用工作区内的具体路径。")
    return target


def direct_path(path):
    """Reject symbolic aliases and traversal, including inside a workspace."""
    path = Path(path).absolute()
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError) as error:
        raise ValueError(
            f"无法解析路径 {path}（可能是指向不存在目标的符号链接）。"
            "请提供可解析的原始路径后重试。") from error
    if path != resolved or '..' in path.parts:
        raise ValueError(
            f"必须使用原始真实路径，不能包含 '..' 或经过符号链接，实际收到 {path}。"
            "否则无法确认读写的是登记的文件本身。请改为直接路径。")
    return path


def review_source(workspace, document, reference):
    """Resolve a cited workspace file without allowing the review to cite itself."""
    if not isinstance(reference, str) or not reference.strip():
        raise ValueError(
            f"source 必须引用工作区内已存在的文件，可附带 #章节 锚点，实际为 {reference!r}。"
            "不存在的引用无法作为独立依据，审阅会失去可核对来源。请改为现存文件路径。")
    source = local_path(workspace, reference.split("#", 1)[0])
    if not source.is_file() or source.resolve() == document.resolve() or (document.exists() and source.samefile(document)):
        raise ValueError(
            f"引用的来源文件不可用：{reference} 不存在、不是普通文件，或与当前被审阅文档相同。"
            "来源必须独立于被审阅文档，否则无法证明结论有外部依据。请改引另一份已存在的文件。")
    return source


def write_once(path, content):
    """Publish complete bytes at a new name, without replacing concurrent contents."""
    with tempfile.NamedTemporaryFile(dir=path.parent) as draft:
        draft.write(content)
        draft.flush()
        os.link(draft.name, path)


def has_content(path):
    """Ignore a UTF-8 BOM and whitespace without loading a large source into memory."""
    with path.open(encoding="utf-8-sig", errors="replace") as stream:
        return any(block.strip() for block in iter(lambda: stream.read(4096), ""))


def digest(path):
    """Hash actual file bytes, including empty files."""
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def file_revision(path):
    """Identify a regular file revision, including changes that preserve its mtime."""
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(
            f"需要普通文件，实际 {path} 不是普通文件（可能是目录或链接）。"
            "无法据此计算稳定的文件修订号。请指向普通文件。")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def digest_revision(path, revision):
    """Read a file's hash and reject a revision that changed during the read."""
    result = digest(path)
    if file_revision(path) != revision:
        raise ValueError(
            f"读取 {path} 期间文件发生了变化（前后文件修订号不一致）。"
            "此时哈希可能对应旧内容，构建或审阅证据会失真。"
            "请停止并重试，确保没有并发修改。")
    return result


_cached_digest = lru_cache(maxsize=8192)(digest_revision)


def cached_digest(path, revision=None):
    """Reuse a content digest while the same file revision is visible."""
    path = Path(path).resolve(strict=True)
    return _cached_digest(path, file_revision(path) if revision is None else revision)


@contextmanager
def atomic_text(path):
    """Publish UTF-8 generated artifacts atomically in their destination directory."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            yield stream
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def write_json(path, data):
    """Replace a JSON file atomically without leaving a partially written record."""
    with atomic_text(path) as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def verification_sources(project, bench='.'):
    """Enumerate Python verification sources, not native assets or generated artifacts."""
    project = Path(project)
    start = project / bench
    excluded = {'docs', 'dut', 'results', 'rtl', 'inputs', 'guide_doc', 'tools', 'build', 'output'}
    for directory, dirs, files in os.walk(start):
        base = Path(directory)
        dirs[:] = sorted(n for n in dirs if n != '__pycache__' and not n.startswith('.')
                         and (base != project or n not in excluded))
        yield from (base / name for name in sorted(files) if name.endswith('.py'))


def source_identity(project, workspace=None, extra_paths=(), *, file_digest=cached_digest):
    """Identify source assets and declared inputs, reusing unchanged file digests."""
    project = Path(project).resolve()
    workspace = Path(workspace or project).resolve()
    files = {}
    grouped = (project / 'testbenches').is_dir()
    code = ('testbenches',) if grouped else ('env', 'tests')
    for folder in (*code, "docs/spec", "rtl", "dut", "tools"):
        root = project / folder
        if not root.exists():
            continue
        visited = set()
        for directory, dirs, names in os.walk(root, followlinks=True):
            resolved = Path(directory).resolve()
            if not resolved.is_relative_to(workspace) or resolved in visited:
                raise ValueError(
                    f"源码目录 {directory} 解析后越出工作区，或经符号链接重复进入同一目录。"
                    "继续遍历会漏算或重复计算源码指纹。请移除越界或循环的链接后重试。")
            visited.add(resolved)
            dirs[:] = sorted(name for name in dirs if name not in {"__pycache__", ".pytest_cache"})
            for name in sorted(names):
                path = Path(directory) / name
                if not path.resolve().is_relative_to(workspace):
                    raise ValueError(
                        f"源码文件 {path} 解析后越出工作区。"
                        "它的内容无法作为本工程源码被可靠记录。"
                        "请把文件留在工作区内，或移除该链接。")
                if path.suffix not in {".pyc", ".pyo"}:
                    files[path.relative_to(project).as_posix()] = file_digest(path)
    # Grouped testbenches can still import project-level fixtures and helper packages.
    for path in verification_sources(project):
        relative = path.relative_to(project).as_posix()
        if relative in files:
            continue
        if not path.resolve().is_relative_to(project):
            raise ValueError(
                f"Python 输入 {relative} 解析后越出所属工程目录。"
                "验证源码指纹会混入工程外的内容。请把文件移回工程内。")
        files[relative] = file_digest(path)
    for name in ("pytest.ini", "workspace.json", "ucv.json", "toffee.toml", "requirements.txt",
                 "results/input_inventory.json"):
        path = project / name
        if path.is_file():
            if not path.resolve().is_relative_to(workspace):
                raise ValueError(
                    f"工程输入 {name} 解析后越出工作区。"
                    "登记或构建会读取到工作区外的文件。请修正链接或路径。")
            files[name] = file_digest(path)
    inventory = project / "results/input_inventory.json"
    if inventory.is_file():
        value = json.loads(inventory.read_text())
        for key in ("documents", "rtl"):
            for relative in value[key]:
                files["workspace:" + relative] = file_digest(local_path(workspace, relative))
    for relative in extra_paths:
        key = "workspace:" + relative
        if key not in files:
            files[key] = file_digest(local_path(workspace, relative))
    return files
