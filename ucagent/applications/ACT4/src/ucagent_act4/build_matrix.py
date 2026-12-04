"""Read required native builds from the accepted baseline, not a generated report."""

from hashlib import sha256
import json
from pathlib import Path

import yaml

from .checkers.act4_review_checker import digest, evidence_fingerprint
from .xiangshan_bundle import safe_path


SELECTION_FIELDS = {"TESTDIR", "EXTENSIONS", "EXCLUDE_EXTENSIONS", "CERTIFICATE", "ENABLE_EXPERIMENTAL_EXTENSIONS"}


def assignments(tokens):
    """Extract explicit native controls without executing the recorded command."""
    values = {}
    for token in tokens:
        name, separator, value = token.partition("=")
        if separator and name in SELECTION_FIELDS | {"CONFIG_FILES", "WORKDIR"}:
            if name in values:
                raise ValueError(f"Ambiguous repeated selection control: {name}")
            values[name] = value
    return values


def required_builds(workspace: Path, root: Path, review_dir: str, receipt: dict):
    """Verify frozen review evidence and resolve one reproducible selection per required target."""
    evidence = json.loads(safe_path(workspace, review_dir + "/evidence-before.json").read_bytes())
    if digest(evidence) != receipt.get("evidence-before"):
        raise ValueError("Baseline evidence does not match the accepted review")
    builds = {}
    planned_jobs = None
    for job in evidence["jobs"]:
        if job["purpose"] != "build" or job["optional"]:
            continue
        target = job["target"]
        record = evidence["validation_plan"]["targets"][target]
        argv = job.get("argv")
        if "argv" not in job and job["status"] == "blocked":
            if planned_jobs is None:
                try:
                    scope = yaml.safe_load(safe_path(workspace, review_dir + "/scope.yaml").read_bytes())
                except yaml.YAMLError as error:
                    raise ValueError("Cannot read planned builds from the reviewed scope.yaml") from error
                fingerprint = digest({"sources": evidence_fingerprint(safe_path(workspace, review_dir + "/baseline"), scope),
                                      "references": receipt["baseline"]["references"], "environment": receipt["environment"],
                                      "isa_plan": receipt["isa_plan"]})
                if fingerprint != evidence["fingerprint"]:
                    raise ValueError("Planned builds do not match the accepted baseline fingerprint; restore the reviewed scope and inputs")
                planned_jobs = scope["jobs"]
            matches = [plan for plan in planned_jobs if plan["id"] == job["id"]]
            if (len(matches) != 1 or matches[0]["target"] != target or matches[0]["purpose"] != "build"
                    or matches[0]["disposition"] != "run" or "optional_tool" in matches[0]):
                raise ValueError(f"Blocked build {job['id']} for {target} needs one matching required build in the reviewed scope")
            argv = matches[0].get("argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(token, str) for token in argv):
            raise ValueError(f"Required build {job['id']} for {target} has no valid selection command ({job['status']})")
        controls = assignments(argv)
        config = record.get("config")
        if not config or config not in controls.get("CONFIG_FILES", "").split():
            raise ValueError(f"Required build {target} must select its recorded native CONFIG_FILES")
        config_path = safe_path(root, config)
        if sha256(config_path.read_bytes()).hexdigest() != record["sources"].get(config):
            raise ValueError(f"Native config differs from its reviewed contents: {config}")
        selection = {key: value for key, value in controls.items() if key in SELECTION_FIELDS and value}
        if config in builds and builds[config] != selection:
            raise ValueError(f"Conflicting source selections for required config {config}")
        builds[config] = selection
    if not builds:
        raise ValueError("The accepted review contains no required native build job")
    return builds
