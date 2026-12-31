"""Build a matched set of local development wheels without modifying the checkout."""

import argparse
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version
from setuptools_scm import get_version
import tomlkit


ROOT = Path(__file__).resolve().parents[1]


def snapshot(destination: Path, public_version: str) -> str:
    """Copy the current Git worktree inputs, including edits and new non-ignored sources."""
    files = subprocess.check_output([
        "git", "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--",
        "ucagent", "pyproject.toml", "MANIFEST.in", "LICENSE", "NOTICE.md", "README.en.md",
    ], cwd=ROOT)
    # Include the public version so tagging the same files also changes the application pins.
    digest = sha256(public_version.encode() + b"\0" + Path(__file__).read_bytes())
    for name in sorted(set(files.split(b"\0")) - {b""}):
        relative = Path(os.fsdecode(name))
        source = ROOT / relative
        if not source.exists() and not source.is_symlink():
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_symlink() and (source.readlink().is_absolute()
                                    or not source.resolve(strict=True).is_relative_to(ROOT / "ucagent")):
            raise ValueError(f"Link outside package sources: {relative}")
        shutil.copy2(source, target, follow_symlinks=False)
        content = os.readlink(target).encode() if target.is_symlink() else target.read_bytes()
        digest.update(name + b"\0" + str(target.lstat().st_mode).encode() + b"\0" + sha256(content).digest())
    return digest.hexdigest()[:16]


def build_identity(public_version: str, source_id: str) -> tuple[str, str]:
    """Keep generated runtime pins identical to wheel metadata even for an all-digit source ID."""
    host = str(Version(f"{public_version}+src.{source_id}"))
    return host, host.partition("+")[2]


def pin_libraries(projects: list[Path], build_id: str) -> dict[str, str]:
    """Version standalone libraries under applications/*/packages without adding a host dependency."""
    versions = {}
    for project in projects:
        path = project / "pyproject.toml"
        data = tomlkit.parse(path.read_text(encoding="utf-8"))
        metadata = data["project"]
        name = canonicalize_name(metadata["name"])
        if name in versions:
            raise ValueError(f"Duplicate local library: {name}")
        versions[name] = f"{Version(metadata['version']).public}+{build_id}"
        metadata["version"] = versions[name]
        path.write_text(tomlkit.dumps(data), encoding="utf-8")
    return versions


def pin_application(project: Path, host: str, build_id: str, libraries: dict[str, str]) -> None:
    """Pin both installer and runtime declarations in the temporary application tree."""
    path = project / "pyproject.toml"
    data = tomlkit.parse(path.read_text(encoding="utf-8"))
    metadata = data["project"]
    entry, = metadata["entry-points"]["ucagent.plugins"].values()
    package = project / "src" / entry.split(".")[0]
    requirements = metadata["dependencies"]
    index, = [i for i, item in enumerate(requirements) if Requirement(item).name.lower() == "ucagent"]
    requirements[index] = f"UCAgent=={host}"
    for i, raw in enumerate(requirements):
        requirement = Requirement(raw)
        version = libraries.get(canonicalize_name(requirement.name))
        if version is not None:
            if requirement.url or version not in requirement.specifier:
                raise ValueError(f"{project.name} requires {raw}, incompatible with local {version}")
            requirement.specifier = SpecifierSet(f"=={version}")
            requirements[i] = str(requirement)
    version = f"{Version(metadata['version']).public}+{build_id}"
    metadata["version"] = version
    path.write_text(tomlkit.dumps(data), encoding="utf-8")
    (package / "_distribution.py").write_text(
        '"""Version and host pin for this local application build."""\n\n'
        f'__version__ = "{version}"\nREQUIRES_UCAGENT = "=={host}"\n', encoding="utf-8",
    )


def main():
    """Publish wheels to a fresh directory only after all projects build successfully."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for the local wheels")
    output = parser.parse_args().output.resolve()
    if output.exists():
        parser.error(f"Choose a new output directory: {output}")
    with TemporaryDirectory(prefix="ucagent-build-") as temp:
        tree = Path(temp)
        base = Version(get_version(root=str(ROOT)))
        host, build_id = build_identity(base.public, snapshot(tree, base.public))
        projects = sorted(path.parent for path in (tree / "ucagent/applications").glob("*/pyproject.toml"))
        if not projects:
            raise ValueError("No application projects found")
        libraries = sorted(path.parent for app in projects for path in app.glob("packages/*/pyproject.toml"))
        versions = pin_libraries(libraries, build_id)
        for project in projects:
            pin_application(project, host, build_id, versions)
        env = dict(os.environ, SETUPTOOLS_SCM_PRETEND_VERSION_FOR_UCAGENT=host)
        wheels = tree / "dist"
        for project in (tree, *libraries, *projects):
            subprocess.run([sys.executable, "-m", "build", "--wheel", "--no-isolation",
                            "--outdir", str(wheels)], cwd=project, env=env, check=True)
        shutil.copytree(wheels, output)
        print(f"Built UCAgent {host} in {output} (applications: {len(projects)}, libraries: {len(libraries)})")


if __name__ == "__main__":
    main()
