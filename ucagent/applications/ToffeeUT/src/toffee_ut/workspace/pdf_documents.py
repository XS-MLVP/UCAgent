"""Prepare page-traceable text for selected PDFs without changing the source documents."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess

from .paths import atomic_text, cached_digest, direct_path, local_path, write_json
from .spec_sources import source_record_path


def extract_pdfs(workspace, root, inventory, sources, *, authorize=lambda paths: None):
    """Extract only captured originals during inspect, leaving configuration discovery read-only."""
    workspace = Path(workspace).resolve()
    documents = inventory["documents"]
    for name, identity in documents.items():
        if Path(name).suffix.lower() != ".pdf":
            continue
        source = local_path(workspace, name)
        if sources.get(source.resolve().relative_to(workspace).as_posix()) != identity:
            raise ValueError(f"{name} 与启动时的 PDF 不一致，请由操作者确认版本后重启并重新盘点。")
        recovery = "请操作者提供可读的 PDF 或在 ut_documents 中改选经核对的文本版本，重启后重新盘点。"
        try:
            result = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", str(source), "-"],
                                    capture_output=True, timeout=120, check=False)
        except FileNotFoundError as error:
            raise ValueError(f"{name} 的 PDF 提取工具不可用。{recovery}") from error
        except subprocess.TimeoutExpired as error:
            raise ValueError(f"{name} 提取超时。{recovery}") from error
        if result.returncode:
            reason = "可能受密码保护" if b"password" in result.stderr.lower() else "无法解析"
            raise ValueError(f"{name} {reason}。{recovery}")
        raw = result.stdout.decode("utf-8")
        if not raw.strip():
            raise ValueError(f"{name} 未提取到文字，扫描件需要先做 OCR。{recovery}")
        companion = str(Path(name).with_suffix(".txt"))
        # A matching filename alone cannot establish that a supplied text is the same edition.
        companion_text = (local_path(workspace, companion).read_text(encoding="utf-8")
                          if companion in documents else None)
        # Only newlines advance ReadTextFile's physical cursor. A form feed does not.
        pages, lines = [], []
        parts = raw.removesuffix("\f").split("\f")
        for number, page in enumerate(parts, 1):
            start = len(lines) + 1
            lines.extend(page.splitlines())
            pages.append({"page": number, "start": start if page.strip() else None,
                          "end": len(lines) if page.strip() else None})
        rendered = "\n".join(lines) + "\n"
        supplied = companion_text == rendered or (
            companion_text == raw and all(not part or part.endswith("\n") for part in parts[:-1]))
        key = sha256(f"{name}\0{identity}".encode()).hexdigest()
        directory = direct_path(local_path(root, "results/documents"))
        text = local_path(workspace, companion) if supplied else directory / f"{key}.txt"
        index = directory / f"{key}.pages.json"
        authorize([index] if supplied else [text, index])
        if supplied and cached_digest(text) != documents[companion]:
            raise ValueError(f"{companion} 已变更，请确认输入版本并重新盘点。")
        if not supplied:
            with atomic_text(text) as stream:
                stream.write(rendered)
        write_json(index, {"source": name, "source_sha256": identity, "pages": pages})
        inventory.setdefault("pdf_text", {})[name] = {
            "text": text.relative_to(workspace).as_posix(), "sha256": cached_digest(text),
            "pages": index.relative_to(workspace).as_posix(), "pages_sha256": cached_digest(index)}


def validate_pdfs(workspace, inventory):
    """Bind the editable inventory to captured PDF, text and page-index identities."""
    documents = inventory["documents"]
    pdfs = {name for name in documents if Path(name).suffix.lower() == ".pdf"}
    entries = inventory.get("pdf_text", {})
    action = "请调用 UTProject(action='inspect') 重新提取 PDF 并复核行映射。"
    record, _ = source_record_path(workspace, inventory["dut"], inventory["project"])
    captured = json.loads(record.read_bytes()) if record.is_file() else {}
    if not isinstance(entries, dict) or set(entries) != pdfs:
        raise ValueError(f"PDF 来源与提取清单不匹配。{action}")
    if not isinstance(captured, dict) or captured.get("pdf_text", {}) != entries:
        raise ValueError(f"PDF 提取记录与本次盘点不一致。{action}")
    for name, entry in entries.items():
        for relative, expected in ((name, documents[name]), (entry["text"], entry["sha256"]),
                                   (entry["pages"], entry["pages_sha256"])):
            path = local_path(workspace, relative)
            if not path.is_file() or cached_digest(path) != expected:
                raise ValueError(f"{relative} 缺失或已变更。{action}")
        source = local_path(workspace, name).resolve().relative_to(Path(workspace).resolve()).as_posix()
        if captured["documents"].get(source) != documents[name]:
            raise ValueError(f"{name} 已变更，请确认输入版本并重启。{action}")
