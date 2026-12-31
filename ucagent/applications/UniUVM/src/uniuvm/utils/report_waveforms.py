"""Build one UCAgent viewer snapshot per reported waveform, shared across sections."""

from collections import defaultdict
from pathlib import Path
import re

from ucagent.util.waveform_viewer import (
    build_waveform_metadata, build_waveform_viewer_markdown_link,
    normalize_waveform_viewer_payload, resolve_workspace_path,
)
from .waveform_evidence import open_waveform_reader


def _select(payload, evidence, ports, reader):
    samples = [sample for record in evidence for sample in record.get("samples", [])]
    if not samples:
        # Use the names actually dumped by the simulator, including vector bounds.
        names = {}
        if ports:
            for signal in reader.get_matched_signals("tb_top.dut.*").values():
                base = re.sub(r"\[-?\d+:-?\d+\]$", "", signal.full_name)
                if base in ports:
                    names[base] = signal.full_name
                if len(names) == len(ports):
                    break
        payload["signals"] = [names[p] for p in ports if p in names][:64]
        return
    payload["signals"] = list(dict.fromkeys(s["signal"] for s in samples))[:64]
    cursor = samples[0]["tick"]
    low = min([s["tick"] for s in samples] + [e["start_tick"] for e in evidence])
    high = max([s["tick"] for s in samples] + [e["end_tick"] for e in evidence])
    if low == high:
        # Give a single observation context on both sides, even at time zero.
        padding = max(1, (reader.end_time - reader.begin_time) // 5)
        low, high = max(reader.begin_time, low - padding), min(reader.end_time, high + padding)
    if low < high:
        payload.update(start=str(low), end=str(high), cursor=str(cursor))


def report_waveforms(workspace: Path, project: Path, dut: dict, latest: dict, bugs: list,
                     snapshots: dict) -> dict[Path, str]:
    """Return Markdown targets and collect unsigned payloads without writing files."""
    records = defaultdict(list)
    for run, row in latest.values():
        if row.get("waveform"):
            records[Path("runs", run, row["waveform"])]
    for bug in bugs:
        for occ in bug["occurrences"]:
            if occ.get("waveform"):
                group = records[Path(occ["waveform"])]
                if occ.get("waveform_evidence"):
                    group.append(occ["waveform_evidence"])

    ports = [dut[k]["port"] for k in ("clock", "reset") if dut.get(k)]
    ports.extend(dut.get("ports", {}).values())
    ports = list(dict.fromkeys(f"tb_top.dut.{p}" for p in ports))
    links = {}
    for path, evidence in records.items():
        try:
            wave = resolve_workspace_path(project, path.as_posix())
        except FileNotFoundError:
            continue  # Old bug records can outlive cleaned simulation directories.
        if wave.suffix.lower() != ".vcd" or not wave.is_file() or not wave.stat().st_size:
            continue
        meta, payload, _ = build_waveform_metadata(
            workspace, wave.relative_to(workspace).as_posix(), dut_name=dut["module"])
        try:
            with open_waveform_reader(wave) as reader:
                _select(payload, evidence, ports, reader)
        except (ValueError, OSError, RuntimeError):
            # Interrupted simulations may leave incomplete waveforms. Keep the raw link.
            continue
        snapshots[meta] = normalize_waveform_viewer_payload(payload)
        links[path] = build_waveform_viewer_markdown_link(
            meta, label="查看异常波形" if evidence else "查看波形")
    return links
