"""Adopt an existing native build while keeping its original receipt in place."""

from ..runtime import receipt_context
import json
from pathlib import Path
import re
import shutil

from .archive import digest, read, require
from .contract import write
from .signals import hdl
from ..delta import inventory


def assets(package):
    """Include SDK runtime libraries, excluding only transient per-run coverage and Python caches."""
    require(package.resolve(strict=True) == package, "Linked package root")
    result = {}
    for file in package.rglob("*"):
        relative = file.relative_to(package)
        if file.is_symlink():
            require(file.resolve(strict=True).is_relative_to(package) and file.is_file(), "External SDK link")
        if "__pycache__" in relative.parts or file.is_dir() or file.name.endswith("_coverage.dat"):
            continue
        require(file.is_file(), "Unexpected SDK asset")
        result[relative.as_posix()] = digest(file.resolve(strict=True))
    return result


def build_environment(job, result):
    """Confirm the actual CMake C/C++ toolchain and SDK across independent Picker builds."""
    upstream = result["build"].get("upstream")
    if upstream:
        job = Path(upstream["job"])
    (task,) = (job / "work").glob("task-*@*")
    project = task / "ut_project"
    receipt = upstream["receipt"] if upstream else result["build"]
    (item,) = receipt["receipts"]
    record = project / item["path"]
    require(digest(record) == item["sha256"], "Changed build receipt")
    output = record.parent / "stdout.log"
    lines = output.read_text(errors="replace").replace(str(task), "$TASK").splitlines()
    versions = sorted(
        set(line for line in lines if re.match(r"-- The (C|CXX) compiler identification is ", line))
    )
    flags = sorted(
        set(
            " ".join(line.partition(" -MD ")[0].split())
            for line in lines
            if line.startswith("/") and " -c " in line and " -MD " in line
        )
    )
    sdk = {k: v for k, v in assets(project / receipt["package"]).items() if k.startswith("xspcomm/")}
    require(versions and flags and sdk, "Incomplete build environment")
    return dict(compilers=versions, flags=flags, sdk=sdk)


def check_transport(job, task):
    logs = [job / "run.log", *(task / ".ucagent/sessions").glob("*/single/*.log")]
    require(
        not any(
            re.search(r"unexpected status 403|403 forbidden|HTTP\S* 403", f.read_text(errors="replace"), re.I)
            for f in logs
        ),
        "HTTP 403 in task",
    )


def build_call(job, task, record):
    """A successful build is reusable even when a later model turn never returned."""
    (log,) = (job / "codex/sessions").rglob("*.jsonl")
    events = [json.loads(s) for s in log.read_text().splitlines()]
    (meta,) = [e["payload"] for e in events if e["type"] == "session_meta"]
    turns = [e["payload"] for e in events if e["type"] == "turn_context"]
    require(
        turns
        and meta["cwd"] == str(task)
        and meta["id"] in log.name
        and all((t["cwd"], t["model"], t["effort"]) == (str(task), "deepseek-flash", "max") for t in turns),
        "Different producer or workspace",
    )
    from .reporting import verify_model_usage

    verify_model_usage(events, meta)
    check_transport(job, task)
    calls = [
        e["payload"]
        for e in events
        if e["type"] == "response_item" and e["payload"].get("type") == "function_call"
    ]
    builds = [c for c in calls if c["name"] == "BuildToffeeDUT"]
    require(
        len(builds) == 1 and builds[0].get("namespace", "").startswith("mcp__ucagent_"),
        "Missing unique native build",
    )
    replies = [
        e["payload"]["output"]
        for e in events
        if e["type"] == "response_item"
        and e["payload"].get("type") == "function_call_output"
        and e["payload"]["call_id"] == builds[0]["call_id"]
    ]
    require(len(replies) == 1, "Incomplete build call")
    raw = replies[0]
    result = json.loads(raw if isinstance(raw, str) else "\n".join(v["text"] for v in raw[1:]))
    require(
        result["ok"] is True
        and all(
            result[k] == record[k]
            for k in ("workspace_origin", "command", "returncode", "inputs", "options", "package_files")
        ),
        "Unbound native build",
    )
    return dict(
        session=meta["id"],
        log=digest(log),
        start=read(job / "start"),
        end=read(job / "end"),
        exit_code=read(job / "run.exit"),
        credit="build_only",
        model="deepseek-flash",
        effort="max",
    )


def producer(job, inputs, recipe):
    require(
        job.is_absolute() and job.resolve(strict=True) == job and (job / "run.exit").is_file(),
        "Select a finished native job at its original path",
    )
    from toffee_ut.simulation.build_receipts import (
        validate_package_receipts,
    )
    from toffee_ut.workspace.layout import project_layout

    (task,) = (job / "work").glob("task-*@*")
    dut = recipe["top"]
    cfg = receipt_context(task)
    require(
        cfg["launch_context"]["workflow_ref"] in {"rca:trial", "rca-inquiry:trial"}
        and cfg["DUT"] == dut
        and cfg["runtime_options"]["ut_native_build_recipe"] == recipe,
        "Different producer recipe",
    )
    layout = project_layout(task, dut)
    receipt = validate_package_receipts(
        task, layout, expected_options={k: v for k, v in recipe.items() if k != "build_timeout"}
    )
    (path,) = receipt["receipts"]
    built = read(task / "ut_project" / path["path"])
    require(
        recipe.get("build_timeout", built["timeout"]) == built["timeout"], "Producer build budget mismatch"
    )
    require(
        built["inputs"] == hdl(inventory(inputs)),
        "Different RTL or dependencies",
    )
    proof = build_call(job, task, built)
    package = task / "ut_project/dut" / dut
    return package, built, dict(job=str(job), receipt=receipt, proof=proof, assets=assets(package))


def adopt(job, donor, inputs, recipe):
    source, _, proof = producer(donor, inputs, recipe)
    dest = job / "prepared/ut_project/dut" / recipe["top"]
    dest.mkdir(parents=True, exist_ok=False)
    for name in proof["assets"]:
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, target)
    require(assets(source) == assets(dest) == proof["assets"], "Package drift during transfer")
    write(job / "inherited-build.json", proof)


def recheck(job, task, inputs, recipe, layout):
    from toffee_ut.simulation.build_receipts import (
        package_files,
        validate_package_receipts,
    )

    proof = read(job / "inherited-build.json")
    _, built, actual = producer(Path(proof["job"]), inputs, recipe)
    require(actual == proof, "Changed upstream build")
    package = Path("ut_project/dut") / recipe["top"]
    require(
        assets(task / package) == assets(job / "prepared" / package) == proof["assets"]
        and package_files(task, task / package) == built["package_files"],
        "Changed adopted package",
    )
    adoption = validate_package_receipts(task, layout)
    require(
        adoption["credit"] == "receipt-free-adoption" and not adoption["receipts"],
        "Expected a local adoption, not a replacement build",
    )
    return dict(upstream=proof, adoption=adoption), built
