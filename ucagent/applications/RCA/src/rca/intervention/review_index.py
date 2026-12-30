"""Lossless content-addressed trial handoff. Only compact facts go in claim.json."""

from copy import deepcopy
from collections import Counter
import json

from .archive import require
from ..validation import fingerprint

LINK = "$evidence"


def pack_review(complete):
    data = deepcopy(complete)
    files = {}

    def ref(value):
        key = fingerprint(value)
        path = f"review_inputs/data/{key}.json"
        files[path] = value
        return {LINK: path, "sha256": key, "count": len(value)}

    index = {"nodes": {}, "experiments": {}, "candidates": {}}
    for node, item in list(data["failures"].items()):
        index["nodes"][node] = {"before": ref(item)}
    data["failures"] = ref({k: v["before"] for k, v in index["nodes"].items()})
    for key, value in data["historical_input_experiments"].items():
        index["experiments"][key] = dict(node=value["action"]["node"], details=ref(value))
    data["historical_input_experiments"] = ref({k: v["details"] for k, v in index["experiments"].items()})
    for candidate in data["observations"]:
        key = candidate["id"]
        for node, state in candidate["matrix"].items():
            change = candidate["first_failure_changes"].get(node)
            index["nodes"][node][key] = {"effect": state, "change": ref(change) if change else None}
        index["candidates"][key] = dict(
            effects=dict(Counter(candidate["matrix"].values())),
            failure_locations_changed=[
                n for n, v in candidate["matrix"].items() if v not in ("unchanged", "recovered")
            ],
            outside_target_outputs=len(candidate["wave_comparison"]["outside_target"]),
        )
        for field in (
            "matrix",
            "posthoc_output_details",
            "first_failure_changes",
            "unexplained_output_changes",
        ):
            if field in candidate:
                val = candidate[field]
                if field == "first_failure_changes":
                    val = {n: index["nodes"][n][key]["change"] for n in val}
                candidate[field] = ref(val)
        for stage in candidate["runs"].values():
            stage["failures"] = ref(stage["failures"])
        detail = candidate["wave_comparison"]
        for field in ("static", "outside_target", "output_changes", "input_changes"):
            if field in detail and len(detail[field]) > 3:
                detail[field] = ref(detail[field])
        if detail.get("target_differences"):
            detail["target_differences"] = ref(detail["target_differences"])
        index["candidates"][key]["sample"] = candidate["sample"]
        index["candidates"][key]["run_counts"] = {
            k: {"cases": v["cases"], "failed": v["failures"]["count"]} for k, v in candidate["runs"].items()
        }
        index["candidates"][key]["protected_losses"] = detail.get("protected_losses", [])
    data["observations"] = [ref(row) for row in data["observations"]]
    for key in ("window", "native_window", "claims"):
        if key in data:
            data[key] = ref(data[key])
    files["review_inputs/nodes.json"] = index["nodes"]
    files["review_inputs/probes.json"] = index["experiments"]
    data["review_index"] = {
        "nodes": "review_inputs/nodes.json",
        "experiments": "review_inputs/probes.json",
        "overview": index["candidates"],
        "original": fingerprint(complete),
        "instructions": "observations 依序指向 A、B 实测详情，请读取对应文件。按需使用 SearchText 查询 nodeid 或 ReadTextFile 小范围逐行读取。$evidence 指向完整内容的工作区相对路径。",
    }
    require(unpack_review(data, files) == complete, "Incomplete evidence handoff")
    return data, files


def unpack_review(data, files):
    def expand(obj, seen):
        if isinstance(obj, dict) and LINK in obj:
            path = obj[LINK]
            require(
                path not in seen
                and len(seen) < 5
                and path == f"review_inputs/data/{obj['sha256']}.json"
                and path in files,
                "Missing or cyclic evidence",
            )
            v = files[path]
            require(fingerprint(v) == obj["sha256"] and len(v) == obj["count"], "Evidence digest mismatch")
            return expand(v, seen | {path})
        if isinstance(obj, dict):
            return {k: expand(v, seen) for k, v in obj.items()}
        if isinstance(obj, list):
            return [expand(v, seen) for v in obj]
        return obj

    source = expand({k: v for k, v in data.items() if k != "review_index"}, set())
    require(fingerprint(source) == data["review_index"]["original"], "Different original evidence")
    return source


def size(data):
    return len(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2).encode())
