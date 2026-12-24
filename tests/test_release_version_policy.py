"""Exercise the CI version selector against disposable Git histories."""

import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml


SCRIPT = Path(__file__).resolve().parents[1] / ".github/scripts/version_policy.py"


def git(root, *args):
    """Run Git inside a test repository and return its stdout."""
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def policy(root, *args):
    """Invoke the same read-only entry point used by the version workflow."""
    return subprocess.run([sys.executable, str(SCRIPT), "--base", "main", *map(str, args)],
                          cwd=root, capture_output=True, text=True, check=False)


def pr(commit, *labels, branch="main", merged=True):
    """Represent one associated pull request from the GitHub API."""
    return {"base": {"ref": branch}, "merge_commit_sha": commit, "merged_at": "2026-12-02" if merged else None,
            "labels": [{"name": label} for label in labels]}


@pytest.fixture
def repo(tmp_path):
    """Provide a main checkout without installed release tools or remote access."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Version policy test")
    git(root, "config", "user.email", "version-test@example.invalid")
    git(root, "config", "core.hooksPath", str(tmp_path / "no-hooks"))
    git(root, "config", "commit.gpgsign", "false")
    git(root, "config", "tag.gpgsign", "false")
    git(root, "commit", "-q", "--allow-empty", "-m", "Build baseline")
    return root


@pytest.mark.parametrize("labels, expected", [
    (["documentation", "release:minor"], "release:minor"),
    ([], None),
    (["release:patch", "release:major"], None),
])
def test_pr_label_check(tmp_path, labels, expected):
    """Only one of the three release labels is eligible on a PR."""
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": pr("0" * 40, *labels)}))
    result = policy(tmp_path, "label", event)
    if expected:
        assert result.returncode == 0 and result.stdout.strip() == expected
    else:
        assert result.returncode == 1 and "Expected exactly one" in result.stderr


def test_initial_release_requires_major_label(repo, tmp_path):
    """The first SemVer PR is checked as a major release before it can merge."""
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": pr("0" * 40, "release:patch")}))
    result = policy(repo, "label", "--require-major-bootstrap", "--release-base", "main", event)
    assert result.returncode == 1 and "first SemVer release" in result.stderr

    event.write_text(json.dumps({"pull_request": pr("0" * 40, "release:major")}))
    result = policy(repo, "label", "--require-major-bootstrap", "--release-base", "main", event)
    assert result.returncode == 0 and result.stdout.strip() == "release:major"

    git(repo, "tag", "v2.0.0")
    event.write_text(json.dumps({"pull_request": pr("0" * 40, "release:patch")}))
    result = policy(repo, "label", "--require-major-bootstrap", "--release-base", "main", event)
    assert result.returncode == 0 and result.stdout.strip() == "release:patch"


@pytest.mark.parametrize("label, expected", [
    ("release:patch", "v2.0.1"), ("release:minor", "v2.1.0"), ("release:major", "v3.0.0"),
])
def test_semver_series_ignores_date_tags_and_retries(repo, tmp_path, label, expected):
    """SemVer starts at v2.0.0 regardless of larger historical CalVer tags."""
    git(repo, "tag", "v26.09.01")
    git(repo, "commit", "-q", "--allow-empty", "-m", "Last calendar release")
    git(repo, "tag", "v26.11.24")
    git(repo, "switch", "-q", "-c", "other")
    git(repo, "commit", "-q", "--allow-empty", "-m", "Unrelated branch")
    git(repo, "tag", "v99.0.0")
    git(repo, "switch", "-q", "main")
    response = tmp_path / "associated-prs.json"
    git(repo, "commit", "-q", "--allow-empty", "-m", "Start SemVer releases")
    initial = git(repo, "rev-parse", "HEAD")
    response.write_text(json.dumps([pr(initial, "release:major")]))

    bootstrap = policy(repo, "next", initial, response)
    assert bootstrap.returncode == 0 and bootstrap.stdout.strip() == "v2.0.0"
    assert policy(repo, "latest").stdout.strip() == "v26.11.24"
    git(repo, "tag", "-a", "v2.0.0", "-m", "UCAgent 2.0.0")

    git(repo, "commit", "-q", "--allow-empty", "-m", "Merge a PR")
    merged = git(repo, "rev-parse", "HEAD")
    response.write_text(json.dumps([pr(merged, label), pr(merged, "release:major", branch="other")]))
    plan = policy(repo, "next", merged, response)
    assert plan.returncode == 0 and plan.stdout.strip() == expected
    assert expected not in git(repo, "tag", "--list").splitlines()

    git(repo, "tag", "-a", expected, "-m", "Release")
    git(repo, "commit", "-q", "--allow-empty", "-m", "Next unreleased change")
    retry = policy(repo, "next", merged, response, "--require-pr")
    assert retry.returncode == 0 and retry.stdout.strip() == expected
    assert policy(repo, "latest").stdout.strip() == expected
    assert policy(repo, "latest", "--before", expected).stdout.strip() == "v2.0.0"
    assert policy(repo, "latest", "--before", "v2.0.0").stdout.strip() == "v26.11.24"
    assert policy(repo, "resolve", expected).stdout.strip() == merged
    assert policy(repo, "resolve", "--require-semver", expected).stdout.strip() == merged
    assert policy(repo, "resolve", "v26.11.24").returncode == 0
    assert policy(repo, "resolve", "v99.0.0").returncode == 1


def test_pypi_tag_resolution_requires_the_canonical_semver_series(repo):
    """Historical tags still resolve for PDFs but cannot create PyPI releases."""
    git(repo, "tag", "v26.11.24")
    historical = policy(repo, "resolve", "--require-semver", "v26.11.24")
    assert historical.returncode == 1 and "canonical SemVer" in historical.stderr

    git(repo, "commit", "-q", "--allow-empty", "-m", "Start SemVer releases")
    initial = git(repo, "rev-parse", "HEAD")
    git(repo, "tag", "v2.0.0")
    assert policy(repo, "resolve", "--require-semver", "v2.0.0").stdout.strip() == initial
    assert policy(repo, "resolve", "--require-semver", "v26.11.24").returncode == 1
    assert policy(repo, "resolve", "v26.11.24").returncode == 0

    git(repo, "commit", "-q", "--allow-empty", "-m", "Another release")
    git(repo, "tag", "v02.0.1")
    assert policy(repo, "resolve", "--require-semver", "v02.0.1").returncode == 1


def test_direct_push_and_ambiguous_pr(repo, tmp_path):
    """A direct push skips; manual retries and ambiguous associations fail closed."""
    target = git(repo, "rev-parse", "HEAD")
    response = tmp_path / "associated-prs.json"
    response.write_text(json.dumps([pr(target, "release:patch", merged=False)]))
    result = policy(repo, "next", target, response)
    assert result.returncode == 0 and result.stdout == ""
    assert policy(repo, "next", target, response, "--require-pr").returncode == 1
    response.write_text(json.dumps([pr(target, "release:patch"), pr(target, "release:minor")]))
    result = policy(repo, "next", target, response)
    assert result.returncode == 1 and "found 2" in result.stderr
    response.write_text(json.dumps([pr(target, "release:patch")]))
    result = policy(repo, "next", target, response)
    assert result.returncode == 1 and "first SemVer release" in result.stderr


def test_stale_or_off_first_parent_commit_cannot_get_new_version(repo, tmp_path):
    """A newer SemVer tag blocks retroactive numbering; side commits cannot be tagged."""
    git(repo, "tag", "v26.11.24")
    git(repo, "commit", "-q", "--allow-empty", "-m", "First SemVer release")
    git(repo, "tag", "v2.0.0")
    git(repo, "commit", "-q", "--allow-empty", "-m", "Older untagged PR")
    old = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "-c", "side")
    git(repo, "commit", "-q", "--allow-empty", "-m", "Side commit")
    side = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-edit", "side")
    git(repo, "tag", "v2.0.1")
    response = tmp_path / "associated-prs.json"
    response.write_text(json.dumps([pr(old, "release:patch"), pr(side, "release:patch")]))
    delayed = policy(repo, "next", old, response)
    assert delayed.returncode == 1 and "before the current release v2.0.1" in delayed.stderr
    non_main = policy(repo, "next", side, response)
    assert non_main.returncode == 1 and "first-parent history" in non_main.stderr


def test_first_semver_tag_collision_is_rejected(repo, tmp_path):
    """The v2.0.0 bootstrap cannot reuse an identically named tag off main."""
    target = git(repo, "rev-parse", "HEAD")
    response = tmp_path / "associated-prs.json"
    response.write_text(json.dumps([pr(target, "release:major")]))
    git(repo, "switch", "-q", "-c", "other")
    git(repo, "commit", "-q", "--allow-empty", "-m", "Unrelated version")
    git(repo, "tag", "v02.0.0")
    git(repo, "switch", "-q", "main")
    result = policy(repo, "next", target, response)
    assert result.returncode == 1 and "already exists outside" in result.stderr


def test_each_tagged_release_builds_both_handbooks_before_one_release_writer():
    """Package releases, docs-only refreshes and release uploads share the tagged PDFs."""
    workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
    release = yaml.load((workflows / "release.yml").read_text(), Loader=yaml.BaseLoader)
    pdf = yaml.load((workflows / "build-pandoc.yml").read_text(), Loader=yaml.BaseLoader)
    jobs = release["jobs"]

    build = jobs["build-pandoc"]
    assert build["uses"] == "./.github/workflows/build-pandoc.yml"
    assert "if" not in build
    assert build["with"]["ref"] == "${{ needs.resolve-release-tag.outputs.commit }}"

    docs = jobs["build-docs"]
    acceptance = jobs["acceptance"]
    assert acceptance["uses"] == "./.github/workflows/unit-test.yml"
    assert acceptance["with"]["ref"] == build["with"]["ref"]
    assert docs["needs"] == ["resolve-release-tag", "acceptance"]
    assert docs["with"]["ref"] == build["with"]["ref"]
    assert "acceptance" in jobs["pypi"]["needs"]
    assert docs["if"] == "needs.resolve-release-tag.outputs.publish_pypi == 'false'"

    publish = jobs["publish-release"]
    assert publish["needs"] == ["resolve-release-tag", "build-pandoc", "pypi", "build-docs", "acceptance"]
    assert "needs.acceptance.result == 'success'" in publish["if"]
    assert "needs.build-pandoc.result == 'success'" in publish["if"]
    assert "needs.pypi.result == 'success'" in publish["if"]
    assert "needs.build-docs.result == 'success'" in publish["if"]
    assert "build-pandoc" in jobs["pypi"]["needs"]
    script = next(step["run"] for step in publish["steps"] if step.get("name") == "Publish the tagged release")
    assert "pdfs=(pdfs/ucagent-user-guide.pdf pdfs/ucagent-developer-guide.pdf)" in script
    assert 'gh release upload "$TAG" "${assets[@]}" --clobber' in script
    assert 'gh release create "$TAG" "${assets[@]}" --verify-tag' in script
    assert "--generate-notes" in script and "**UCAgent 中文手册 PDF**" in script

    artifact = next(step["with"] for step in pdf["jobs"]["build"]["steps"]
                    if step.get("uses", "").startswith("actions/upload-artifact@"))
    assert artifact["name"] == "ucagent-doc"
    assert "ucagent-user-guide.pdf" in artifact["path"]
    assert "ucagent-developer-guide.pdf" in artifact["path"]
    assert artifact["if-no-files-found"] == "error"
