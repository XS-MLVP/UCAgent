"""Rebuild v9 split materials from raw reports and signed native nodes. No verdict input."""
from rca.run_records import reference as run_reference
from hashlib import sha256
import json
import re

from rca.run_records import archived_run
from .material import packet
from .protocol import SPLIT
from .receipts import TRANSPORT_RETRIES, canonical, checked, verify_run


def sections(work):
    sequence = {"S": 0, "D": 0}
    for path in sorted((work / "reports").glob("*.md")):
        kind = "S" if "_static_" in path.name else "D"
        lines = path.read_text().splitlines()
        pattern = r"^\s*- <BG-STATIC-" if kind == "S" else r"^### "
        starts = [i for i, line in enumerate(lines) if re.match(pattern, line)]
        for start in starts:
            end = next((k for k in range(start+1, len(lines)) if lines[k].startswith("## ") or k in starts), len(lines))
            sequence[kind] += 1
            yield kind + f"{sequence[kind]:02}", dict(file=path.name, first=start+1, last=end,
                                                     text="\n".join(lines[start:end]))


def split_prompt(doc, nodes):
    return SPLIT + "\n" + canonical(dict(report=doc, tests={i+1: name for i, name in enumerate(nodes)}))


def partition(parts, nodes, make, limit=710000):
    if not parts or any(not p["claim"].strip() or not isinstance(p["tests"], list)
                        or any(type(t) is not int or not 1 <= t <= len(nodes) for t in p["tests"])
                        or any(not isinstance(p[k], list) or not all(isinstance(s,str) for s in p[k])
                               for k in ("terms","signals")) for p in parts):
        raise ValueError("Invalid split or test mapping")

    def subset(indices):
        return sorted({nodes[n-1] for j in indices for n in parts[j]["tests"]})

    def batch(indices, tests):
        if len(tests) <= 17 or len(indices) == 1:
            selected = [parts[i] for i in indices]
            terms = {k: [x for p in selected for x in p[k]] for k in ("terms", "signals")}
            terms["claim"] = [p["claim"] for p in selected]
            raw, refs = make(terms, tests)
            if len(raw) <= limit or len(indices) == 1 and len(tests) <= 1:
                if len(raw) >= 1500000:
                    raise ValueError("Irreducible oversized packet")
                yield indices, tests, raw, refs
                return
        if len(indices) > 1:
            mid = len(indices)//2
            for ids in (indices[:mid], indices[mid:]):
                yield from batch(ids, subset(ids))
        else:
            mid = len(tests)//2
            yield from batch(indices, tests[:mid])
            yield from batch(indices, tests[mid:])

    indices = list(range(len(parts)))
    bundles = list(batch(indices, subset(indices)))
    for i in indices:
        related = [tests for ids, tests, _, _ in bundles if i in ids]
        if not related or not set(subset([i])) <= {t for tests in related for t in tests}:
            raise ValueError("Lost test coverage in partition")
    return bundles


def load_native(work):
    meta = json.loads((work / "record.json").read_bytes())
    run = archived_run(work, "ut_project", meta["run"])
    if run_reference(run['record']) != meta["signature"]:
        raise ValueError("Native run changed")
    return run, sorted(run["cases"]["cases"])


def rebuild(work, standards, *, seen=None):
    run, nodes = load_native(work)
    seen = set() if seen is None else seen
    docs = dict(sections(work))
    locks = json.loads((work / "split.lock").read_bytes())
    if not docs or set(locks) != set(docs):
        raise ValueError("Incomplete raw sections")
    cache = {}
    for key, doc in docs.items():
        folder = work / "split" / key
        sealed = checked(folder / "sealed.json", locks[key])
        prompt = split_prompt(doc, nodes)
        if (sealed["prompt"] != sha256(prompt.encode()).hexdigest() or type(sealed["attempt"]) is not int
                or not 1 <= sealed["attempt"] <= 5 + TRANSPORT_RETRIES
                or json.loads((folder / "original.json").read_bytes()) != doc):
            raise ValueError("Different split context")
        if sealed["attempt"] > 5:
            from .online import invoke

            def validate(value):
                partition(value, nodes, lambda *_: (b"", {}))
                return value

            invoke(folder, prompt, None, validate, readonly=True)
        parts = verify_run(folder / str(sealed["attempt"]), sealed["receipt"], prompt, seen)
        if parts != sealed["value"]:
            raise ValueError("Split differs from model output")

        def make(terms, tests, doc=doc):
            return packet(work, work.name, run, doc, terms, tests, cache, standards)

        bundles = partition(parts, nodes, make)
        for j, (ids, tests, raw, refs) in enumerate(bundles, 1):
            yield dict(item=key if len(bundles)==1 else f"{key}.{j}", section=key, indices=ids,
                       dut=work.name, count=len(ids), nodes=tests, references=refs, packet=sha256(raw).hexdigest()), raw
