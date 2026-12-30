"""Signed material selection inherited from the v9 full review (material.py)."""

from .locations import rtl_top
from rca.run_records import reference as run_reference
import re
from toffee_ut.workspace.paths import digest
from toffee_ut.simulation.waveform import waveform_revision
from .receipts import canonical
from rca.claim_review.packet import native_context, blind_material
from rca.case_review import first_failure
from functools import lru_cache


@lru_cache(32)
def _lines(p, version):
    return p.read_text(errors="replace").splitlines()


def lines(p):
    return _lines(p, p.stat().st_mtime_ns)


def search(p, patterns, n, context):
    if not patterns:
        return []
    rx = re.compile("|".join(map(re.escape, patterns)), re.I)
    hits = []
    for i, s in enumerate(lines(p)):
        matches = rx.findall(s)
        if matches:
            hits.append(
                (sum(min(28, len(x)) for x in set(matches)) + 5 * bool(re.search(r"<=|assign | = ", s)), i)
            )
    out = set()
    for _, i in sorted(hits, key=lambda x: (-x[0], x[1])):
        out.update(range(max(i - context, 0), min(i + context + 1, len(lines(p)))))
        if len(out) >= n:
            break
    return sorted(out)


def context(work, dut, run, node):
    """Preserve the v9 decoder gap for passing tests, never substitute an observation."""
    args = work, "ut_project", dut, run, node
    try:
        return native_context(*args, waveforms=True)
    except RuntimeError as error:
        row = run["cases"]["cases"][node]
        if (
            "unknown file format" not in str(error)
            or row["status"] != "PASS"
            or len(row.get("waveforms", [])) != 1
        ):
            raise
        relative = row["waveforms"][0]["path"]
        evidence = work / "ut_project", run["record"], relative
        revision = waveform_revision(*evidence)
        value = native_context(*args, waveforms=False)
        if waveform_revision(*evidence) != revision:
            raise ValueError("Waveform changed during source-only fallback")
        value["wave_gap"] = (
            "FST decoder rejected this registered file. Source and runner result only. "
            "Do not infer a DUT transaction or RTL behavior."
        )
        return value


def packet(w, d, run, doc, a, nodes, cache, standards):
    items = []
    for node in nodes:
        if node not in cache:
            row = run["cases"]["cases"][node]
            fail = {k: v["failure"] for k, v in row["phases"].items() if v.get("failure")}
            feat = context(w, rtl_top(w, d), run, node)
            cache[node] = dict(
                node=node,
                status=row["status"],
                failures=fail,
                first_failure=first_failure(fail.get("call", "")),
                **feat,
            )
        items.append(cache[node])
    v = blind_material(
        dict(native=items, dut=d, signature=run_reference(run["record"]), project="ut_project"), workspace=w
    )
    v.update(allegation=doc["text"], focus=a["claim"])
    refs = {}

    def add(p, key, idx):
        text = "\n".join(f"{key}L{i + 1} {lines(p)[i]}" for i in idx if lines(p)[i].strip())
        if text:
            v["sources"][key] = dict(name=p.name, path=p.name, digest=digest(p), text=text)

    spec = w / "specification.md"
    add(spec, "S1", range(len(lines(spec))))
    sig = [
        re.sub(r"\W+", "_", x).strip("_")
        for x in a["signals"] + re.findall(r"\x60([a-zA-Z0-9_.]+)\x60", doc["text"])
    ]
    sig = sorted({x for x in sig if 4 <= len(x) <= 100}, key=lambda x: (-len(x), x))[:65]
    terms = sorted(
        set(
            x.strip()
            for x in a["terms"]
            + re.findall(
                r"\b(?:[SH]FENCE(?:\.[A-Z]+)?|PBMT|VMID|ASID|GPF|PMP|AMOCAS|LR/SC)\b", doc["text"], re.I
            )
            if len(x.strip()) >= 3
        )
    )
    for j, p in enumerate(sorted(standards.glob("*.adoc")), 2):
        add(p, "S" + str(j), search(p, terms, 75, 4))
    top = w / (rtl_top(w, d) + "_RTL") / (rtl_top(w, d) + ".sv")
    add(top, "R1", range(len(lines(top))) if len(lines(top)) < 1400 else search(top, sig, 450, 4))
    for j, p in enumerate(sorted((w / "contract-context").glob("*.sv")), 2):
        add(p, "R" + str(j), search(p, [s for s in sig if len(s) >= 7], 45, 2))
    for k, x in v["sources"].items():
        refs[k] = dict(
            digest=x["digest"],
            lines=[int(n) for n, t in re.findall("^" + k + r"L(\d+) (.*)$", x["text"], re.M) if t.strip()],
        )
        if not k.startswith("T"):
            x["path"] = x["name"]
    raw = canonical(v).encode()
    if str(w.resolve()).encode() in raw or re.search(rb"/(?:home|Users)/[^/]+/", raw):
        raise ValueError("Local path in blind material")
    return raw, refs
