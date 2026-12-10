"""Bridge Picker's commercial coverage exports into Toffee's run manifest."""

from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
import shutil
from shlex import join
import sys
from uuid import uuid4

from .build_receipts import package_files
from .paths import cached_digest, direct_path, write_json


def vcs_arguments(dut_class, folder, arguments):
    """Give each VCS instance a private copy of its compile-time coverage database."""
    if getattr(dut_class, "SIMULATOR", None) != "vcs":
        return arguments
    if "-cm_dir" in arguments or "-cm_name" in arguments:
        raise ValueError("Use the managed VCS coverage database; remove -cm_dir and -cm_name from the fixture")
    source = Path(sys.modules[dut_class.__module__].__file__).resolve()
    databases = sorted(source.parent.glob("*.vdb"))
    if not databases:
        return arguments  # A package built without coverage.
    if len(databases) != 1 or not databases[0].is_dir():
        raise ValueError("Use a Picker VCS package with exactly one compile-time coverage database")
    database = databases[0]
    if database.resolve() != database or any(path.is_symlink() for path in database.rglob("*")):
        raise ValueError("Picker's VCS coverage database must contain direct files and directories")
    target = direct_path(folder / f"vcs-{uuid4().hex}" / database.name)

    def ignore(path, names):
        """Keep compile metadata and omit any earlier test snapshots."""
        return {"testdata"} & set(names) if Path(path) == database / "snps/coverage/db" else set()

    shutil.copytree(database, target, ignore=ignore)
    (target / "snps/coverage/db/testdata").mkdir(parents=True, exist_ok=True)
    return [*arguments, "-cm_dir", str(target)]


def vendor_inputs(workspace, destination, cases):
    """Group uniquely registered native instances by their real build bytes."""
    groups, seen = {}, set()
    for case in cases.values():
        for row in case.get("vendor_coverage", ()):
            identity = row["identity"]
            source = Path(identity["source"])
            key = (identity["simulator"], identity["class"], source)
            group = groups.get(key)
            if group is None:
                if not source.is_relative_to(workspace) or source.resolve(strict=True) != source:
                    raise ValueError(f"Native DUT module is outside the workspace: {source}")
                hashes = package_files(workspace, source.parent)
                if not any(name.endswith(".so") for name in hashes):
                    raise ValueError(f"Native DUT package has no compiled library: {source.parent}")
                build = {"name": identity["class"], "simulator": identity["simulator"],
                         "files": {str(source.parent / name): digest for name, digest in hashes.items()}}
                build["build_id"] = sha256(json.dumps(build, sort_keys=True).encode()).hexdigest()
                group = groups[key] = {"build": build, "inputs": []}
            if row.get("error"):
                raise ValueError(row["error"])
            path = row.get("path")
            if path is not None and path not in seen:
                capture = direct_path(destination / "native-inputs")
                for field in ("path", "database"):
                    actual = direct_path(Path(row[field]))
                    boundary = capture if field == "path" or key[0] == "vcs" else source.parent
                    if not actual.is_relative_to(boundary):
                        raise ValueError(f"Invalid {key[0]} coverage {field}: {actual}")
                group["inputs"].append(row)
                seen.add(path)
    return groups.values()


def render_native_coverage_viewers(databases):
    """Offer the run's native databases through UCAgent's authenticated Xpra API."""
    buttons = []
    viewers = {".vdb": ("Verdi", ["verdi", "-cov", "-covdir"]), ".cdb": ("UVS", ["uvd", "-ucdb"])}
    for path in sorted(set(map(Path, databases))):
        viewer, arguments = viewers[path.suffix]
        command = escape(join([*arguments, str(path)]), quote=True)
        label = escape(f"Open {path.parent.name}/{path.name} in {viewer}")
        buttons.append(f'<button type="button" data-viewer="{viewer}" data-command="{command}">{label}</button>')
    return ('<!doctype html><meta charset="utf-8"><title>Native coverage viewers</title>'
            '<h1>Native coverage viewers</h1><div id="native-coverage">' + " ".join(buttons)
            + '<p role="status"></p></div>' + """
<script>
const coverage = document.getElementById('native-coverage');
coverage.addEventListener('click', async event => {
  const button = event.target.closest('button[data-command]');
  if (!button) return;
  const status = coverage.querySelector('[role=status]');
  const current = new URL(location.href);
  const workspace = current.pathname.indexOf('/workspace/');
  if (workspace < 0 || !['http:', 'https:'].includes(current.protocol)) {
    status.textContent = 'Open this report in the UCAgent workspace browser to start the viewer.';
    return;
  }
  const api = new URL(current.pathname.slice(0, workspace) + '/api/xpra/', current);
  const endpoint = new URL('sessions', api);
  for (const key of ['sub_workspace', 'sub_worspace']) {
    if (current.searchParams.has(key)) endpoint.searchParams.set(key, current.searchParams.get(key));
  }
  button.disabled = true;
  status.textContent = 'Starting the coverage viewer…';
  try {
    const response = await fetch(endpoint, {method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({name: button.dataset.viewer, command: button.dataset.command, mode: 'gui', cwd: '.'})});
    const session = await response.json();
    if (!response.ok) throw new Error(session.detail?.message || 'The coverage viewer could not be started.');
    location.replace(new URL(session.viewer_path, api));
  } catch (error) {
    status.textContent = error.message;
    button.disabled = false;
  }
});
</script>""")


def publish_vendor_coverage(workspace, destination, manifest, cases, process):
    """Finalize vendor datasets while keeping Toffee's case/functional output intact."""
    from toffee.coverage.rtl import from_uvs_json, from_vcs_json
    from toffee.coverage_report import build_unified_coverage_model, render_unified_coverage_html

    native_builds, reports = [], []
    viewers, native_reports = {}, {}
    for group in vendor_inputs(workspace, destination, cases):
        build, inputs = group["build"], group["inputs"]
        native_builds.append(build)
        if not inputs:
            continue
        name, simulator = build["name"], build["simulator"]
        folder = direct_path(destination / "native" / build["build_id"])
        folder.mkdir(parents=True, exist_ok=False)
        if simulator == "vcs":
            helper = Path(inputs[0]["identity"]["source"]).parent / "coverage/coverage"
            if not helper.is_file() or not os.access(helper, os.X_OK):
                raise ValueError("The VCS package is missing its Picker coverage processor")
            # Picker's UCAPI performs a cumulative query on one VDB. URG merges
            # isolated instance VDBs first; the query still selects only this run.
            databases = sorted({row["database"] for row in inputs})
            if len(databases) > 1:
                urg = shutil.which("urg")
                if urg is None:
                    raise ValueError("VCS coverage across multiple DUT instances requires URG")
                merged = folder / "merged.vdb"
                process([urg, "-dir", *databases, "-dbname", str(merged), "-noreport"], folder / "merge.log")
                database = str(merged)
            else:
                database, = databases
            viewer_databases = [database]
            tests = sorted(Path(row["path"]).stem for row in inputs)
            if len(tests) != len(set(tests)):
                raise ValueError("Duplicate VCS coverage test identity")
            command = [str(helper), "--database", database]
            for metric, bit in (("line", 0), ("branch", 4), ("toggle", 3)):
                if inputs[0]["metrics"] & (1 << bit):
                    command.extend(["--kind", metric])
            for test in tests:
                command.extend(["--test", test])
            output = folder / "vcs.json"
            process(command, output)
            evidence = json.loads(output.read_bytes())
            if evidence["errors"] or sorted(evidence["query"]["tests"]) != tests:
                raise ValueError("Picker did not query exactly the VCS tests registered in this run")
            reports.append(from_vcs_json(output, name=name))
        else:
            uvcov = shutil.which("uvcov")
            if uvcov is None and os.environ.get("UVS_HOME"):
                uvcov = shutil.which(str(Path(os.environ["UVS_HOME"]) / "bin/uvcov"))
            if uvcov is None:
                raise ValueError("UVS coverage requires uvcov; ask the operator to configure the native toolchain")
            databases = {row["database"] for row in inputs}
            if len(databases) != 1:
                raise ValueError("Each UVS build needs one compile-time coverage database")
            database, = databases
            runs = sorted(row["path"] for row in inputs)
            if any(not any(Path(path).glob("data/*/design.info")) for path in runs):
                raise ValueError("A UVS run produced no native coverage. Call Finish on each DUT and rebuild at the current "
                                 "workspace path if the package was moved.")
            dashboard = folder / "uvcov"
            process([uvcov, "-db", database, *runs, "-detail", "-reportdir", str(dashboard)], folder / "uvcov.log")
            output = direct_path(dashboard / "data/code_coverage.json")
            reports.append(from_uvs_json(output, name=name))
            viewer_databases = runs
            if (dashboard / "index.html").is_file():
                native_reports[simulator] = (dashboard / "index.html").relative_to(destination).as_posix()
        viewers.setdefault(simulator, []).extend(viewer_databases)
        manifest["artifacts"].append({"kind": "native" if simulator == "vcs" else "native_summary",
            "path": str(output), "size": output.stat().st_size, "sha256": cached_digest(output),
            "build": build, "input_files": len(inputs), "metrics": reports[-1]["metrics"]})

    if reports:
        functional = next((json.loads(Path(row["path"]).read_bytes()) for row in manifest["artifacts"]
                           if row["kind"] == "functional"), None)
        viewer = direct_path(destination / "native-viewers.html")
        viewer.write_text(render_native_coverage_viewers(path for databases in viewers.values() for path in databases), encoding="utf-8")
        manifest["artifacts"].append({"kind": "native_viewers", "path": str(viewer),
                                      "size": viewer.stat().st_size, "sha256": cached_digest(viewer)})
        output = direct_path(destination / "vendor-coverage.html")
        model = build_unified_coverage_model(functional=functional, line_coverage=(), rtl_coverage=reports,
                                             native_reports=native_reports, native_viewers=dict.fromkeys(viewers, viewer.name),
                                             title="Toffee native simulator coverage")
        render_unified_coverage_html(model, output)
        manifest["artifacts"].append({"kind": "vendor_html", "path": str(output),
                                      "size": output.stat().st_size, "sha256": cached_digest(output)})
    if native_builds:
        manifest["native_builds"] = native_builds
        write_json(destination / "manifest.json", manifest)
