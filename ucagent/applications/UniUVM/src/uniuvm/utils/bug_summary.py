"""Maintain the project-wide list of suspected DUT defects."""

from collections.abc import Callable
from contextlib import suppress
import fcntl
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .description import load_description
from .waveform_evidence import waveform_stamp


class WaveformSample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    signal: str = Field(min_length=1, description="Exact signal path returned by InspectUvmWaveform.")
    tick: int = Field(strict=True, ge=0, description="Native waveform tick returned by InspectUvmWaveform.")
    value: str = Field(pattern=r"^[01xz]+$", description="Four-state binary value returned by InspectUvmWaveform.")


class FailureEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    seed: int = Field(strict=True)
    detail: str = Field(min_length=1, description="Explain how the log and waveform show the expected/actual mismatch.")
    inspection_id: str = Field(pattern=r"^[0-9a-f]{32}$", description="Evidence ID from InspectUvmWaveform for this run, case and seed.")
    samples: list[WaveformSample] = Field(min_length=1, max_length=30)


class BugFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bug_id: str | None = Field(default=None, description="Existing bug ID when the failure reproduces a recorded defect.")
    title: str | None = None
    expected: str | None = None
    actual: str | None = None
    evidence: list[FailureEvidence] = Field(min_length=1)


def load_bugs(path: Path) -> dict:
    content = load_description(path)
    if not isinstance(content, dict) or not isinstance(content.get("bugs"), list):
        raise ValueError(f"{path} 必须包含 bugs 列表")
    ids = set()
    for entry in content["bugs"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            raise ValueError(f"{path} 每条缺陷必须有字符串 id")
        identifier = entry["id"]
        if not re.fullmatch(r"bug_[0-9]+", identifier) or identifier in ids:
            raise ValueError(f"{path} 包含无效或重复的缺陷 ID：{identifier}")
        if not isinstance(entry.get("occurrences"), list) or not all(
            isinstance(item, dict) for item in entry["occurrences"]
        ):
            raise ValueError(f"{path} 的 {identifier} 必须有 occurrences 列表")
        ids.add(identifier)
    return content


def failure_artifacts(run_dir: Path, row: dict | None, case_id: str, seed: int) -> tuple[Path, Path]:
    label = f"{case_id} seed={seed}"
    if row is None or row["status"] not in {"failed", "timeout"} or not row.get("log"):
        raise ValueError(f"{label} 没有本轮失败日志可用作缺陷证据")
    if not row.get("waveform"):
        raise ValueError(f"{label} 的报告没有关联波形")
    root = run_dir.resolve()
    log = (root / row["log"]).resolve()
    wave = (root / row["waveform"]).resolve()
    if not log.is_relative_to(root) or not log.is_file():
        raise ValueError(f"{label} 的仿真日志无效")
    if wave.parent != log.parent or wave.suffix != ".vcd" or not wave.is_file() or not wave.stat().st_size:
        raise ValueError(f"{label} 需要与失败日志配套的非空 VCD 波形")
    return log, wave


def _observations(
    project: Path, run_dir: Path, report: dict, evidence: list[FailureEvidence], get_inspection: Callable[[str], dict | None],
) -> list[dict]:
    results = {(row["case_id"], row["seed"]): row for row in report["results"]}
    observations = []
    for item in evidence:
        log, wave = failure_artifacts(run_dir, results.get((item.case_id, item.seed)), item.case_id, item.seed)
        label = f"{item.case_id} seed={item.seed}"
        wave_path = wave.relative_to(project.resolve()).as_posix()
        inspection = get_inspection(item.inspection_id)
        identity = (run_dir.name, item.case_id, item.seed, wave_path, waveform_stamp(wave))
        if not inspection or identity != tuple(
            inspection[key] for key in ("run", "case_id", "seed", "waveform", "stamp")
        ):
            raise ValueError(f"{label} 需要本轮对应波形的有效查询证据，请调用 InspectUvmWaveform")
        samples = [sample.model_dump() for sample in item.samples]
        if any(sample not in inspection["samples"] for sample in samples):
            raise ValueError(f"{label} 的信号、tick 或数值与波形查询结果不一致")
        if not item.detail.strip():
            raise ValueError(f"{label} 需要说明波形证据与预期行为的差异")
        observations.append({
            "run": run_dir.name,
            "case_id": item.case_id,
            "seed": item.seed,
            "log": log.relative_to(project.resolve()).as_posix(),
            "waveform": wave_path,
            "waveform_evidence": {
                "inspection_id": item.inspection_id, "timescale": inspection["timescale"],
                **inspection["window"], "samples": samples,
            },
            "detail": item.detail.strip(),
        })
    return observations


def validate_bug_evidence(
    project: Path, run_dir: Path, *, get_inspection: Callable[[str], dict | None],
) -> None:
    bugs = load_bugs(project / "bugs.yaml")
    records = [
        item for entry in bugs["bugs"] for item in entry["occurrences"] if item.get("run") == run_dir.name
    ]
    if not records:
        return
    evidence = [
        FailureEvidence.model_validate({
            "case_id": record["case_id"], "seed": record["seed"], "detail": record["detail"],
            "inspection_id": record["waveform_evidence"]["inspection_id"],
            "samples": record["waveform_evidence"]["samples"],
        })
        for record in records
    ]
    report = load_description(run_dir / "report.json")
    if records != _observations(project, run_dir, report, evidence, get_inspection):
        raise ValueError("缺陷清单与本轮日志及波形证据不一致，请使用 UpdateUvmBugs 提交")


def _write_bugs(path: Path, content: dict) -> None:
    staged = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            staged = Path(stream.name)
            yaml.safe_dump(content, stream, allow_unicode=True, sort_keys=False)
        staged.replace(path)
    finally:
        if staged is not None:
            with suppress(FileNotFoundError):
                staged.unlink()


def update_bugs(
    project: Path, run_dir: Path, findings: list[BugFinding], *, get_inspection: Callable[[str], dict | None],
) -> tuple[int, int]:
    """Append evidence without rewriting unchanged entries or dropping older runs."""
    report = load_description(run_dir / "report.json")
    target = project / "bugs.yaml"
    lock_path = project / "runs" / ".bugs.lock"
    with lock_path.open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        exists = target.exists()
        content = load_bugs(target) if exists else {"bugs": []}
        bugs = content["bugs"]
        by_id = {entry["id"]: entry for entry in bugs}
        number = max((int(key.removeprefix("bug_")) for key in by_id), default=0)
        new_entries = new_observations = 0
        for finding in findings:
            observations = _observations(project, run_dir, report, finding.evidence, get_inspection)
            if finding.bug_id is not None:
                entry = by_id.get(finding.bug_id)
                if entry is None:
                    raise ValueError(f"不存在的缺陷 ID：{finding.bug_id}")
            else:
                details = {
                    "title": (finding.title or "").strip(),
                    "expected": (finding.expected or "").strip(),
                    "actual": (finding.actual or "").strip(),
                }
                if not all(details.values()):
                    raise ValueError("新缺陷需要标题、预期行为和实际行为")
                entry = next(
                    (candidate for candidate in bugs if all(candidate.get(k) == v for k, v in details.items())),
                    None,
                )
                if entry is None:
                    number += 1
                    entry = {"id": f"bug_{number:03d}", "status": "suspected", **details, "occurrences": []}
                    bugs.append(entry)
                    by_id[entry["id"]] = entry
                    new_entries += 1
            keys = {(item.get("run"), item.get("case_id"), item.get("seed")) for item in entry["occurrences"]}
            for item in observations:
                key = (item["run"], item["case_id"], item["seed"])
                if key not in keys:
                    entry["occurrences"].append(item)
                    keys.add(key)
                    new_observations += 1
        if not exists or new_entries or new_observations:
            _write_bugs(target, content)
    return new_entries, new_observations
