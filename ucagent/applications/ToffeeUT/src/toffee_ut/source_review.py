"""Bind accepted line maps and static reviews to the versions they describe."""

from contextlib import ExitStack
import fcntl
import hashlib
import hmac
import json
from pathlib import Path

from .paths import cached_digest, file_revision, local_path, write_json
from .project import original_documents
from .runner import _signature
from .sources import source_record_path


def source_review(workspace, layout, dut, phase, *, checkpoints=(), record=False, reviewed_sources=None):
    """Validate per-source work and record its version only during the originating stage check."""
    from .audit import read_spec

    root = layout["root"]
    project = root.relative_to(Path(workspace).resolve()).as_posix()
    mapping = phase == "line_map"
    inventory_path = local_path(root, "results/input_inventory.json")
    inventory_version = file_revision(inventory_path)
    inventory = json.loads(inventory_path.read_bytes())
    if (not isinstance(inventory, dict) or inventory.get("dut") != dut
            or local_path(workspace, inventory.get("project"), allow_root=True) != root):
        raise ValueError("Input inventory belongs to another DUT or project; call UTProject(action='inspect')")
    inputs = original_documents(workspace, layout, inventory["documents"]) if mapping else inventory["rtl"]
    if mapping and any(Path(name).suffix.lower() not in {".md", ".txt", ".rst"} for name in inputs):
        raise ValueError("Line mapping needs physical text lines; convert sources to text and refresh the input inventory")
    document = (f"docs/spec/verification/{dut}-line-map.md" if mapping else f"docs/reviews/{dut}-static-review.md")
    path = local_path(root, document)
    result = {"paths": sorted(inputs), "completed": [], "stale": [], "issues": {}, "document": None}
    confirmed = [] if reviewed_sources is None else reviewed_sources
    if (not isinstance(confirmed, list) or any(not isinstance(name, str) or name not in inputs for name in confirmed)
            or len(set(confirmed)) != len(confirmed)):
        raise ValueError("reviewed_sources must list distinct paths from the current source inventory")
    confirmed = set(confirmed)
    if not inputs or not path.exists():
        return result
    document_version = file_revision(path)
    review = read_spec(path, "line_map" if mapping else "static_review", dut)
    result["document"] = review
    rows = review.get("sources")
    if not isinstance(rows, list):
        raise ValueError(f"{document}: sources must be a list of inventoried files")

    identity, _ = source_record_path(workspace, dut, project)
    record_path = f".ucagent/toffee_ut_source_reviews/{identity.stem}-{phase}"
    index = local_path(workspace, record_path + ".json")
    with ExitStack() as stack:
        if record:
            index.parent.mkdir(parents=True, exist_ok=True)
            lock = stack.enter_context(local_path(workspace, record_path + ".lock").open("a"))
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ValueError("Another source review check is updating this stage; retry Check") from error
        saved = {}
        if index.is_file():
            payload = json.loads(index.read_bytes())
            if not isinstance(payload, dict):
                raise ValueError("Source review record is invalid; ask the operator to restore it")
            signature = payload.pop("signature", None)
            if (not isinstance(signature, str) or not hmac.compare_digest(signature, _signature(workspace, payload))
                    or (payload.get("project"), payload.get("dut"), payload.get("phase")) != (project, dut, phase)
                    or not isinstance(payload.get("sources"), dict)):
                raise ValueError("Source review record is invalid; ask the operator to restore it")
            saved = payload["sources"]
        accepted = saved.copy()
        names, versions = set(), {}
        field = "lines" if mapping else "review"
        for row in rows:
            name = row.get("path") if isinstance(row, dict) else None
            if not isinstance(name, str) or name not in inputs or name in names:
                raise ValueError(f"{document}: enumerate every inventoried source once; invalid or duplicate path {name!r}")
            names.add(name)
            if set(row) != {"path", field}:
                result["issues"][name] = f"{name}: each source entry must contain only path and {field}"
                continue
            source = local_path(workspace, name)
            version = file_revision(source)
            versions[source] = version
            if mapping:
                raw = source.read_bytes()
                current = hashlib.sha256(raw).hexdigest()
            else:
                current = cached_digest(source, version)
            if current != inputs[name]:
                raise ValueError(f"Input changed: {name}; call UTProject(action='inspect') to refresh the inventory before continuing")
            previously_checked = saved.get(name)
            needs_confirmation = previously_checked is not None and name not in confirmed
            if previously_checked != current and (not record or needs_confirmation):
                result["stale"].append(name)
                continue
            if mapping:
                text = raw.decode("utf-8").splitlines()
                segments = row[field]
                if not isinstance(segments, list):
                    result["issues"][name] = f"{name}: lines must be a list of closed physical line ranges"
                    continue
                covered = set()
                for segment in segments:
                    if (not isinstance(segment, dict) or type(segment.get("start")) is not int
                            or type(segment.get("end")) is not int):
                        result["issues"][name] = f"{name}: line ranges need integer start and end"
                        break
                    first, last = segment["start"], segment["end"]
                    if not 1 <= first <= last <= len(text) or last - first >= 100:
                        result["issues"][name] = f"{name}: invalid line block {first}-{last}"
                        break
                    checkpoint = segment.get("checkpoint")
                    reason = segment.get("reason")
                    if (not isinstance(checkpoint, str) or checkpoint not in checkpoints
                            and (checkpoint != "IGNORE" or not isinstance(reason, str) or not reason.strip())):
                        result["issues"][name] = f"{name}:{first}-{last}: use an existing checkpoint or a reasoned IGNORE"
                        break
                    block = range(first, last + 1)
                    if not covered.isdisjoint(block):
                        result["issues"][name] = f"{name}:{first}-{last}: source line ranges overlap"
                        break
                    covered.update(block)
                if name not in result["issues"]:
                    missing = [i for i, line in enumerate(text, 1) if line.strip() and i not in covered]
                    if missing:
                        result["issues"][name] = f"{name}: nonblank source lines remain unmapped: {missing[:12]}"
            elif not isinstance(row[field], str) or not row[field].strip():
                result["issues"][name] = f"{name}: describe the actual RTL review"
            if name not in result["issues"]:
                result["completed"].append(name)
                accepted[name] = current

        if (file_revision(path) != document_version or file_revision(inventory_path) != inventory_version
                or any(file_revision(source) != version for source, version in versions.items())):
            raise ValueError("Source review inputs changed during Check; check the current files again")
        if record and accepted != saved:
            payload = {"project": project, "dut": dut, "phase": phase, "sources": accepted}
            write_json(index, {**payload, "signature": _signature(workspace, payload, create=True)})
    return result
