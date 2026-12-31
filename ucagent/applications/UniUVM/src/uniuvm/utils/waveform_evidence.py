"""Read bounded VCD evidence from a UVM simulation."""

from itertools import islice
from pathlib import Path
import re


def open_waveform_reader(path: Path):
    """Open the VCD recorded by either simulator without loading another application."""
    from wavekit import VcdReader

    return VcdReader(str(path))


def waveform_stamp(path: Path) -> list[int]:
    stat = path.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]


def _timescale(path: Path) -> str:
    with path.open(encoding="utf-8") as source:
        for line in source:
            tokens = line.split()
            if "$timescale" in tokens:
                entry = " ".join(tokens[tokens.index("$timescale") + 1:])
                for continuation in source:
                    if "$end" in entry:
                        break
                    entry += " " + continuation.strip()
                if match := re.match(r"\s*(\d+)\s*(fs|ps|ns|us|ms|s)\s+\$end\b", entry):
                    return f"{match[1]} {match[2]}"
                break
            if "$enddefinitions" in tokens:
                break
    raise ValueError(f"{path} 缺少有效的 VCD timescale")


def _samples(reader, signal, start: int, end: int):
    channels = (
        {"0": 0, "1": 1, "x": 0, "z": 0},
        {"0": 0, "1": 0, "x": 1, "z": 0},
        {"0": 0, "1": 0, "x": 0, "z": 1},
    )
    traces = [reader._load_value_changes(signal, mapping, start, end + 1) for mapping in channels]
    width = signal.width
    for (tick, value), (_, x_mask), (_, z_mask) in zip(*traces, strict=True):
        value, x_mask, z_mask = int(value), int(x_mask), int(z_mask)
        bits = "".join(
            "x" if x_mask & (1 << bit) else "z" if z_mask & (1 << bit) else "1" if value & (1 << bit) else "0"
            for bit in reversed(range(width))
        )
        yield {"signal": signal.full_name, "tick": max(int(tick), start), "value": bits}


def inspect_waveform(
    path: Path, *, query: str, offset: int, limit: int, signals: list[str],
    start_tick: int | None, end_tick: int | None,
) -> dict:
    timescale = _timescale(path)
    with open_waveform_reader(path) as reader:
        info = {"timescale": timescale, "begin_tick": reader.begin_time, "end_tick": reader.end_time}
        if not signals:
            matches = reader.get_matched_signals(query)
            return {
                **info, "total": len(matches), "offset": offset,
                "signals": [
                    {"signal": signal.full_name, "width": signal.width}
                    for signal in islice(matches.values(), offset, offset + limit)
                ],
            }
        if start_tick is None or end_tick is None or not reader.begin_time <= start_tick <= end_tick <= reader.end_time:
            raise ValueError("请指定有效的 VCD tick 范围，且起止点在波形时间范围内")
        samples = []
        truncated = []
        for name in dict.fromkeys(signals):
            matches = reader.get_matched_signals(name)
            exact = [signal for signal in matches.values() if signal.full_name == name]
            if len(exact) != 1:
                raise ValueError(f"请使用波形清单中的完整信号路径：{name}")
            rows = list(islice(_samples(reader, exact[0], start_tick, end_tick), limit + 1))
            if len(rows) > limit:
                truncated.append(name)
            samples.extend(rows[:limit])
        return {
            **info, "window": {"start_tick": start_tick, "end_tick": end_tick},
            "samples": samples, "truncated_signals": truncated,
        }
