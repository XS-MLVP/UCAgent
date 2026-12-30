"""Read selected FST/VCD nets at clock boundaries without guessing hierarchy."""
from bisect import bisect_left, bisect_right


def cycle_trace(wave, clock, signals, start=0, count=64):
    """Return pre-timestamp and settled values for each observed 0→1 transition.

    The first snapshot excludes changes stamped at the edge. Delta-cycle order
    inside that timestamp is not available in a collapsed waveform.
    """
    if start < 0 or count <= 0:
        raise ValueError("Expected nonnegative start and positive count")
    names = list(dict.fromkeys([clock, *signals]))
    candidates = {name: [] for name in names}
    for var in wave.all_vars():
        for key in {var.name, var.full_name} & candidates.keys():
            candidates[key].append(var)
    selected = {}
    for key, matches in candidates.items():
        if len(matches) != 1:
            raise ValueError(f"{key}: {len(matches)} matches, specify a unique full path")
        selected[key] = matches[0]
    if selected[clock].bitwidth != 1:
        raise ValueError("Clock must be one bit")
    ticks = []
    previous = None
    for time, value in selected[clock].tv:
        if previous == 0 and value == 1:
            ticks.append(time)
        previous = value
        if len(ticks) >= start + count:
            break
    rows = [dict(cycle=index, time=time, before={}, settled={})
            for index, time in enumerate(ticks[start:], start)]
    for key in names[1:]:
        changes = selected[key].tv
        times = [time for time, _ in changes]
        for row in rows:
            for phase, locate in (("before", bisect_left), ("settled", bisect_right)):
                index = locate(times, row["time"]) - 1
                row[phase][key] = changes[index][1] if index >= 0 else None
    return dict(paths={name: var.full_name for name, var in selected.items()}, rows=rows)
