"""RCA receipt ownership and read-only import of signed ToffeeUT archives.

New runs always use ToffeeUT's schema 3 validator. Content references in an
RCA record identify bytes. They are not signatures on ToffeeUT publications.
"""

from collections import Counter
import hashlib
import hmac
import json
import os
from pathlib import Path
import re

from toffee_ut.simulation.pytest_runner import (
    archived_run as native_run,
    run_tests as run_tests,
    runtime_info as runtime_info,
)
from toffee_ut.workspace.paths import (
    cached_digest,
    direct_path,
    file_revision,
    local_path,
    source_identity,
    write_once,
)


def content_id(record):
    return hashlib.sha256(
        json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _mac(path, payload):
    data = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hmac.new(direct_path(path).read_bytes(), data, hashlib.sha256).hexdigest()


def _signature(workspace, payload, *, create=False):
    """Seal RCA-owned publications only. Never create or replace a ToffeeUT key."""
    key = local_path(workspace, ".ucagent/rca-evidence.key")
    if create and not key.exists():
        key.parent.mkdir(parents=True, exist_ok=True)
        try:
            write_once(key, os.urandom(32))
        except FileExistsError:
            pass
    return _mac(key, payload)


def verify_junit(path, cases, exit_code):
    """Cross-check the pytest projection against complete native CASE identities."""
    import xml.etree.ElementTree as ET

    expected = {}
    teardown_errors = set()
    for node, case in cases.items():
        file, _, selector = node.partition("::")
        name, bracket, params = selector.partition("[")
        *owners, function = name.split("::")
        key = (".".join([file.removesuffix(".py").replace("/", "."), *owners]), function + bracket + params)
        if key in expected:
            raise ValueError(f"Ambiguous pytest to JUnit projection: {node}")
        status = case["status"]
        if any(case["phases"].get(stage, {}).get("outcome") == "failed" for stage in ("setup", "teardown")):
            status = "ERROR"
            if case["phases"].get("call", {}).get("outcome") == "passed":
                teardown_errors.add(key)
        expected[key] = {
            "PASS": "passed",
            "FAIL": "failure",
            "ERROR": "error",
            "SKIP": "skipped",
            "XFAIL": "skipped",
            "XPASS": "passed",
        }.get(status, "invalid")
    try:
        root = ET.fromstring(path.read_bytes())
    except ET.ParseError as exc:
        raise ValueError("Malformed JUnit evidence") from exc
    actual = {}
    for case in root.iter("testcase"):
        key = (case.get("classname"), case.get("name"))
        outcomes = [c.tag for c in case if c.tag in {"failure", "error", "skipped"}]
        if key in actual or len(outcomes) > 1:
            raise ValueError(f"Duplicate or conflicting JUnit case {key}")
        actual[key] = outcomes[0] if outcomes else "passed"
    for suite in root.iter():
        if suite.tag in {"testsuite", "testsuites"}:
            for field, tag in (
                ("tests", "testcase"),
                ("failures", "failure"),
                ("errors", "error"),
                ("skipped", "skipped"),
            ):
                count = sum(1 for _ in suite.iter(tag))
                # Pytest counts a passed call and a teardown error separately in the suite total.
                if field == "tests":
                    count += sum(
                        (c.get("classname"), c.get("name")) in teardown_errors for c in suite.iter("testcase")
                    )
                if field in suite.attrib and int(suite.attrib[field]) != count:
                    raise ValueError(f"Inconsistent JUnit {field}")
    failed = any(status in {"failure", "error"} for status in actual.values())
    if root.tag not in {"testsuite", "testsuites"} or actual != expected or exit_code != int(failed):
        raise ValueError("RUN_EVIDENCE_MISMATCH: JUnit disagrees with native cases or exit status")


def _historical(workspace, project, record):
    """Verify case results and the manifest. Consumers validate the coverage or waves they use."""
    record = dict(record)
    signature = record.pop("signature", "")
    if not isinstance(signature, str) or not hmac.compare_digest(
        signature, _mac(local_path(workspace, ".ucagent/toffee_ut.key"), record)
    ):
        raise ValueError("Run receipt is missing or changed; call RunToffee again")
    documents = {"cases.json", "manifest.json"}
    if not documents <= record["files"].keys():
        raise ValueError("Run receipt does not sign both cases.json and manifest.json")
    if type(record.get("line_coverage_required")) is not bool or not isinstance(
        record.get("waveforms"), dict
    ):
        raise ValueError(
            "Run receipt needs explicit coverage requirements and waveform identities; call RunToffee again"
        )
    root = local_path(workspace, project, allow_root=True).resolve()
    run = local_path(root, record["run"])
    if not run.is_relative_to(root / "results"):
        raise ValueError("Run must be below results")
    metadata_files = {}
    for relative in documents:
        path = local_path(run, relative)
        if not path.is_file():
            raise FileNotFoundError(f"Run artifact is missing: {relative}")
        revision = file_revision(path)
        if cached_digest(path, revision) != record["files"][relative]:
            raise ValueError(f"Run artifact changed or is missing: {relative}")
        metadata_files[relative] = json.loads(path.read_bytes())
        if file_revision(path) != revision:
            raise ValueError(f"Run artifact changed while reading: {relative}")
    if record.get("source_before", record["source_after"]) != record["source_after"]:
        raise ValueError("Sources changed during the run; rerun after edits finish")
    cases, manifest = metadata_files["cases.json"], metadata_files["manifest.json"]
    if not isinstance(cases, dict) or not isinstance(manifest, dict):
        raise ValueError("Run evidence needs case and manifest objects")
    if cases["errors"] or cases["collect_only"] or not cases["cases"]:
        raise ValueError("Run has collection errors, incomplete evidence or no executed tests")
    if manifest.get("state") != "committed" or not manifest.get("coverage_complete"):
        raise ValueError("Toffee did not commit complete run artifacts")
    from toffee.outcomes import case_status

    counts = dict(Counter(case_status(row["phases"]) for row in cases["cases"].values()))
    if (
        set(cases["collection"]) != set(cases["cases"])
        or len(cases["collection"]) != len(cases["cases"])
        or any(row["status"] != case_status(row["phases"]) for row in cases["cases"].values())
        or counts != cases["counts"]
        or counts != manifest.get("tests")
    ):
        raise ValueError("RUN_EVIDENCE_MISMATCH: case outcomes differ from manifest")
    if record["returncode"] != cases["exitstatus"] or record["returncode"] != manifest.get(
        "pytest_exitstatus"
    ):
        raise ValueError("RUN_EVIDENCE_MISMATCH: process exit status differs")
    xml = direct_path(run / "junit.xml")
    if "junit.xml" in record["files"] or "junit.xml" in record.get("attachments", ()) or xml.exists():
        revision = file_revision(xml)
        if "junit.xml" in record["files"] and cached_digest(xml, revision) != record["files"]["junit.xml"]:
            raise ValueError("Run artifact changed: junit.xml")
        verify_junit(xml, cases["cases"], record["returncode"])
        if revision != file_revision(xml):
            raise ValueError("JUnit changed while reading")
    if "INCOMPLETE" in cases["counts"]:
        raise ValueError("At least one test has incomplete execution phases")
    # In a historical read, interpret paths from the signed case collection as
    # identities, not as authority to access a former checkout. This does not
    # validate the current native package or grant permission to rerun it.
    origin = Path(cases.get("rootdir", str(root)))
    if not origin.is_absolute() or ".." in origin.parts:
        raise ValueError("Run has no valid recorded project root")
    if not isinstance(record["full_selection"], bool) or record["full_selection"] and cases.get("deselected"):
        raise ValueError("Run selection omits collected cases")
    return {"record": {**record, "signature": signature}, "cases": cases, "manifest": manifest}


def has_junit(record):
    return "junit.xml" in record["files"] or (
        record.get("schema_version") == 3 and "junit.xml" in record.get("attachments", ())
    )


def checked_junit(root, record, cases):
    """Correlate a schema 3 attachment with the native run before sealing its own byte digest."""
    if not has_junit(record):
        raise ValueError("No JUnit recorded by ToffeeUT")
    path = direct_path(local_path(root, record["run"] + "/junit.xml"))
    revision = file_revision(path)
    digest = cached_digest(path, revision)
    if record["files"].get("junit.xml", digest) != digest:
        raise ValueError("JUnit differs from the native file inventory")
    verify_junit(path, cases["cases"], record["returncode"])
    if file_revision(path) != revision:
        raise ValueError("JUnit changed during inspection")
    return digest


def archived_run(workspace, project, run, *, current=True, historical=False):
    """Preserve schema 2 HMACs only for archived inputs. Never synthesize native signatures."""
    if not isinstance(run, str) or not re.fullmatch(r"results/[a-zA-Z0-9][a-zA-Z0-9_.-]*", run):
        raise ValueError("Select an explicit results/<run-id>")
    root = local_path(workspace, project, allow_root=True)
    receipt = direct_path(local_path(root, run + "/receipt.json"))
    raw = json.loads(receipt.read_bytes())
    if raw.get("run") != run or (current and historical):
        raise ValueError("Invalid run identity or incompatible archive mode")
    if raw.get("schema_version") == 2:
        checked = _historical(workspace, project, raw)
        if current and raw["source_after"] != source_identity(root, workspace, raw["extra_inputs"]):
            raise ValueError("Stale archived source")
        return checked
    if "signature" in raw:
        raise ValueError("Unexpected signature field on an unsigned native receipt")
    checked = native_run(workspace, project, run, current=current, historical=historical)
    if checked["record"] != raw:
        raise ValueError("Receipt changed during verification")
    if has_junit(raw):
        checked = dict(checked, rca_junit_sha256=checked_junit(root, raw, checked["cases"]))
    return checked


def reference(record):
    """Return the explicit content identity for a current run, or its verified historical reference."""
    if record.get("schema_version") == 3:
        if "signature" in record:
            raise ValueError("Invalid signature on a schema 3 record")
        return content_id(record)
    return record["signature"]


def validation_identity(checked):
    """Use the same XML-bound reference at execution, publication and replay."""
    record = checked["record"]
    if record.get("schema_version") == 3:
        if not checked.get("rca_junit_sha256"):
            raise ValueError("A current validation needs a checked JUnit attachment")
        return content_id([reference(record), checked["rca_junit_sha256"]])
    return reference(record)
