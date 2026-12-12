"""Dynamic DUT discovery and real preparation lifecycle boundaries."""
from pathlib import Path
from types import SimpleNamespace
import json
import shutil
import shlex
import subprocess
import sys
import threading
import time

import pytest

from ucagent.core.multi_agent.global_agent.duts import DUTCatalog
from ucagent.core.plugins import load_plugin, PluginWorkflow, PluginError
from ucagent.core.workspace.preparation import WorkspacePreparation, PreparationOptions
from ucagent.runtime.workspace_preparation import PreparationJob
from ucagent.launcher.prepare_workspace import prepare_workflow_workspace
from ucagent.interfaces.cli.arguments import get_args

ROOT = Path(__file__).resolve().parents[1]


def workflow(plugin, name):
    """Load the real registered preparation implementation without instantiating Agents."""
    loaded = load_plugin(str(ROOT / "ucagent/applications" / plugin), check_dependencies=False)
    return next(w for w in loaded.plugin.workflows if w.name == name)


def raw_dut(root, name="Adder"):
    """Create RTL, include files and documentation in an isolated source directory."""
    root.mkdir(parents=True)
    (root / f"{name}.v").write_text(f"module {name}; endmodule")
    (root / "include").mkdir()
    (root / "include/defs.vh").write_text("`define WIDTH 8")
    (root / "Doc").mkdir()
    (root / "Doc/spec.md").write_text("DUT specification")
    return root


def prepared_job(tmp_path, source, *, kind="UnitTest", options=None, cache=None):
    """Exercise real preparation hooks with a deterministic external exporter substitute."""
    selected = workflow(kind, "unittest" if kind == "UnitTest" else "formal")
    job = PreparationJob(selected, source, tmp_path / "workspace", "Adder", options or {}, cache=cache)
    calls = []
    def command(argv, **kwargs):
        """Produce interface files only after asserting the actual export command contract."""
        calls.append([str(x) for x in argv])
        if argv[0] == "picker":
            assert "--sim" in argv and "--sname" in argv
            interface = job.context.workspace / "Adder"
            interface.mkdir()
            (interface / "example.py").write_text("print('validated')")
            (interface / "generated.py").write_text("# interface")
            (interface / "README.md").write_text("Generated simulator documentation")
        else:
            assert argv[0] == sys.executable
            assert Path(argv[1]).is_file()
    job.context.run_command = command
    job.execute()
    assert job.error is None, job.error
    return job, calls


def test_dut_discovery_requires_unambiguous_sources(tmp_path):
    """Find inputs without traversing runtime state or silently choosing duplicate names."""
    first = raw_dut(tmp_path / "examples/Adder")
    second = raw_dut(tmp_path / "examples/Formal/Adder")
    raw_dut(tmp_path / ".ucagent/hidden")
    catalog = DUTCatalog(tmp_path)
    rows = catalog.list("Adder")["duts"]
    assert {r["source_workspace"] for r in rows} == {str(first), str(second)}
    with pytest.raises(ValueError, match="ambiguous"):
        catalog.resolve("Adder", None)
    assert catalog.resolve("Adder", "examples/Adder") == ("Adder", first)
    assert catalog.resolve(None, "examples/Formal/Adder") == ("Adder", second)
    with pytest.raises(ValueError, match="workspace roots"):
        catalog.resolve("Adder", "../")
    with pytest.raises(ValueError, match="runtime state"):
        catalog.resolve("Adder", ".ucagent/hidden")
    with pytest.raises(ValueError, match="module name"):
        catalog.resolve("../Adder", "examples/Adder")


def test_prepared_dut_catalog_and_extra_root(tmp_path):
    """List a prepared workspace once and allow explicitly configured external sources."""
    project = tmp_path / "project"
    raw_dut(project / "workspace/Adder/Adder_RTL")
    external = raw_dut(tmp_path / "external", "ALU")
    catalog = DUTCatalog(project, [str(external)])
    rows = catalog.list()["duts"]
    assert {r["dut_name"] for r in rows} == {"Adder", "ALU"}
    assert catalog.resolve("Adder", None)[1] == project / "workspace/Adder"
    assert catalog.resolve("ALU", None)[1] == external


def test_ut_prepares_reuses_and_invalidates_on_source_or_options(tmp_path):
    """Bind simulator reuse to source content/options and validate reused output again."""
    source = raw_dut(tmp_path / "source")
    (source / "custom.py").write_text("# supplied DUT helper")
    first, calls = prepared_job(tmp_path / "first", source)
    assert calls[0][0] == "picker" and len(calls) == 2
    assert (first.context.workspace / "Adder_Doc/spec.md").is_file()
    reused, calls = prepared_job(tmp_path / "reuse", source, cache=first.context.workspace)
    assert len(calls) == 1 and calls[0][0] == sys.executable
    assert (reused.context.workspace / "Adder/generated.py").is_file()
    _, calls = prepared_job(tmp_path / "prepared-source", first.context.workspace)
    assert len(calls) == 1 and calls[0][0] == sys.executable
    (source / "include/defs.vh").write_text("`define WIDTH 16")
    _, calls = prepared_job(tmp_path / "changed", source, cache=first.context.workspace)
    assert calls[0][0] == "picker"
    _, calls = prepared_job(tmp_path / "options", source, cache=first.context.workspace, options={"simulator": "vcs"})
    assert "vcs" in calls[0]


def test_formal_uses_original_rtl_without_ut_outputs(tmp_path):
    """Run Formal from a prepared UT workspace without importing its simulator/tests."""
    source = raw_dut(tmp_path / "source")
    ut, _ = prepared_job(tmp_path / "ut", source)
    (ut.context.workspace / "unit_test").mkdir()
    (ut.context.workspace / "unit_test/test_old.py").write_text("stale tests")
    formal, calls = prepared_job(tmp_path / "formal", ut.context.workspace, kind="Formal")
    assert not calls
    assert (formal.context.workspace / "Adder/Adder.v").read_text() == (source / "Adder.v").read_text()
    assert (formal.context.workspace / "Adder/Doc/spec.md").is_file()
    assert not list(formal.context.workspace.rglob("*.py"))
    assert not (formal.context.workspace / "unit_test").exists()


@pytest.mark.parametrize("options", [{"simulator": "invalid"}, {"blackbox": "false"}, {"unknown": 1}])
def test_preparation_options_are_strict(tmp_path, options):
    """Reject invalid simulator, boolean and undeclared options before executing commands."""
    with pytest.raises(ValueError):
        PreparationJob(workflow("UnitTest", "unittest"), tmp_path, tmp_path / "workspace", "Adder", options)


@pytest.mark.parametrize("mode", ["cancel", "timeout", "failure"])
def test_managed_commands_cancel_timeout_and_failure(tmp_path, mode):
    """Exercise real child processes, including group termination after cancellation."""
    source = raw_dut(tmp_path / "source")
    started = threading.Event()
    def prepare(ctx):
        """Run a real command with an observable PID and a bounded preparation lifetime."""
        started.set()
        if mode == "failure":
            ctx.run_command([sys.executable, "-c", "raise SystemExit(7)"])
        else:
            ctx.run_command([sys.executable, "-c", "import os,pathlib,time; pathlib.Path('pid').write_text(str(os.getpid())); time.sleep(60)"])
    selected = SimpleNamespace(prepare_workspace=prepare)
    job = PreparationJob(selected, source, tmp_path / "run/workspace", "Adder", {}, timeout=1)
    job.thread.start()
    assert started.wait(3)
    if mode == "cancel":
        job.cancelled.set()
    job.thread.join(4)
    assert job.done.is_set() and job.error
    if mode == "cancel":
        assert "cancelled" in str(job.error)
    elif mode == "timeout":
        assert "exceeded" in str(job.error)
    else:
        assert "exit 7" in str(job.error)
    pid_file = job.context.workspace / "pid"
    if pid_file.exists():
        assert not Path(f"/proc/{pid_file.read_text()}").exists()


def test_make_preparation_uses_hook_and_preserves_previous_assets(tmp_path):
    """Publish real Formal assets reversibly, leaving unrelated user files untouched."""
    source = raw_dut(tmp_path / "source")
    target = tmp_path / "prepared"
    args = dict(application="formal:formal", source=source, workspace=target, dut="Adder")
    prepare_workflow_workspace(**args)
    (target / "notes.txt").write_text("keep")
    (target / "Adder/Adder.v").write_text("previous user modification")
    prepare_workflow_workspace(**args)
    assert (target / "Adder/Adder.v").read_text() == (source / "Adder.v").read_text()
    assert (target / "notes.txt").read_text() == "keep"
    assert next(target.glob(".ucagent/preparation-backups/*/Adder/Adder.v")).read_text() == "previous user modification"


def test_invalid_preparation_registration(tmp_path):
    """Keep malformed hooks and schemas out of both plugin catalogs and launchers."""
    with pytest.raises(PluginError, match="callable"):
        PluginWorkflow(name="task", config_file=tmp_path / "task.yaml", prepare_workspace="shell string")
    with pytest.raises(PluginError, match="requires a hook"):
        PluginWorkflow(name="task", config_file=tmp_path / "task.yaml", preparation_schema=PreparationOptions)


@pytest.mark.parametrize("options", [{"simulator": "vcs"}, {"blackbox": True}])
def test_prepared_ut_retains_recorded_options_when_unspecified(tmp_path, options):
    """Direct Make tasks preserve their exported simulator and blackbox interface."""
    source = raw_dut(tmp_path / "source")
    first, _ = prepared_job(tmp_path / "first", source, options=options)
    second, calls = prepared_job(tmp_path / "second", first.context.workspace)
    assert len(calls) == 1 and calls[0][0] == sys.executable
    for key, value in options.items():
        assert getattr(second.context.options, key) == value
    if options.get("blackbox"):
        assert not (second.context.workspace / "Adder_RTL/Adder.v").read_text()


def test_dut_listing_is_bounded_and_does_not_guess_from_partial_search(tmp_path):
    """Large projects return bounded candidates and require an exact explicit source."""
    for index in range(205):
        (tmp_path / f"module_{index}.v").write_text("module top; endmodule")
    catalog = DUTCatalog(tmp_path)
    listing = catalog.list()
    assert listing["truncated"] and len(listing["duts"]) == 200
    with pytest.raises(ValueError, match="incomplete"):
        catalog.resolve(None, None)
    assert catalog.resolve("module_204", str(tmp_path)) == ("module_204", tmp_path)


def test_preparation_cli_loads_real_formal_hook(tmp_path):
    """Exercise the public parser, application entry and plugin preparation together."""
    source = raw_dut(tmp_path / "source")
    target = tmp_path / "task"
    command = [sys.executable, "-m", "ucagent", "prepare-workspace", "--application", "formal:formal", "--source", str(source), "--workspace", str(target), "--dut", "Adder"]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (target / "Adder/Adder.v").read_text() == (source / "Adder.v").read_text()


@pytest.mark.skipif(shutil.which("make") is None, reason="Requires make")
@pytest.mark.parametrize("target, backend", [("api_batch", "langchain"), ("mcp_batch", "blank")])
@pytest.mark.parametrize("failure", ["prepare", "launch", "incomplete"])
def test_batch_example_retains_results_and_stops_on_failure(tmp_path, monkeypatch, target, backend, failure):
    """Run the example with an isolated checkout and a recording CLI substitute."""
    example = tmp_path / "examples/BatchRun"
    example.mkdir(parents=True)
    shutil.copyfile(ROOT / "examples/BatchRun/Makefile", example / "Makefile")
    shutil.copyfile(ROOT / "examples/BatchRun/check_completion.py", example / "check_completion.py")
    existing = tmp_path / "output/preserved.txt"
    existing.parent.mkdir()
    existing.write_text("existing work")
    monkeypatch.setenv("BATCH_TEST_FAILURE", failure)
    (tmp_path / "ucagent.py").write_text("""
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
failure = os.environ["BATCH_TEST_FAILURE"]
if args[0] == "prepare-workspace":
    workspace = Path(args[args.index("--workspace") + 1])
    workspace.mkdir()
    (workspace / "prepared.json").write_text(json.dumps(args))
    if workspace.name == "Mux" and failure == "prepare":
        sys.exit("Preparation failed")
else:
    workspace = Path(args[0])
    (workspace / "launch.json").write_text(json.dumps(args[2:]))
    if workspace.name == "Mux" and failure == "launch":
        sys.exit("Launch failed")
    progress_file = args[args.index("--override") + 1].split("=", 1)[1]
    (workspace / ".ucagent").mkdir()
    (workspace / ".ucagent" / progress_file).write_text(json.dumps({
        "all_completed": True, "is_agent_exit": workspace.name != "Mux"
    }))
""")
    output = tmp_path / "new batches"
    command = ["make", "-C", str(example), target, f"BATCH_OUTPUT={output}",
               f"PYTHON={sys.executable}"]
    dry_run = subprocess.run([*command, "-n"], capture_output=True, text=True, timeout=10)
    assert dry_run.returncode == 0, dry_run.stdout + dry_run.stderr
    assert not output.exists()
    expected_error = {
        "prepare": "Preparation failed", "launch": "Launch failed",
        "incomplete": "Task did not complete and exit",
    }[failure]
    for _ in range(2):
        failed = subprocess.run(command, capture_output=True, text=True, timeout=10)
        assert failed.returncode != 0 and expected_error in failed.stderr, failed.stdout + failed.stderr
    assert existing.read_text() == "existing work"
    batches = list(output.iterdir())
    assert len(batches) == 2
    for batch in batches:
        assert {path.name for path in batch.iterdir()} == {"Adder", "Mux"}
        args = json.loads((batch / "Adder/launch.json").read_text())
        assert args[args.index("--backend") + 1] == backend
        prepared = json.loads((batch / "Adder/prepared.json").read_text())
        assert prepared[prepared.index("--application") + 1] == "toffee-ut:ut"
        assert args[args.index("--application") + 1] == "toffee-ut:ut"
        assert json.loads(prepared[prepared.index("--options") + 1]) == {}
        assert "--exit-on-completion" in args and "--tui" not in args
        assert ("--loop" in args) == (target == "api_batch")
        if target == "mcp_batch":
            assert "--mcp-server" in args and args[args.index("--mcp-server-port") + 1] == "-1"


@pytest.mark.parametrize("change", ["modify", "add", "remove"])
def test_queued_source_manifest_rejects_changed_inputs(tmp_path, change):
    """Preparation must not publish inputs under a fingerprint captured before queueing."""
    from ucagent.core.workspace.preparation import preparation_manifest
    source = raw_dut(tmp_path / "source")
    manifest = preparation_manifest(source)
    path = source / "include/defs.vh"
    if change == "modify":
        path.write_text("`define WIDTH 16")
    elif change == "add":
        (source / ".include").mkdir()
        (source / ".include/new.vh").write_text("new constraint")
    else:
        path.unlink()
    job = PreparationJob(SimpleNamespace(), source, tmp_path / "prepared", "Adder", {}, source_manifest=manifest)
    job.execute()
    assert job.done.is_set() and "changed while queued" in str(job.error)
    assert not list(job.context.workspace.iterdir())


def test_preparation_detects_transient_input_change_during_copy(tmp_path):
    """Per-copy byte checks catch a hook that restores the source before the final scan."""
    from ucagent.core.workspace.preparation import preparation_manifest
    source = raw_dut(tmp_path / "source")
    manifest = preparation_manifest(source)
    path = source / "include/defs.vh"
    original = path.read_text()
    def prepare(ctx):
        """Mutate only while the copying operation observes the source bytes."""
        path.write_text("`define WIDTH 16")
        try:
            ctx.copy(path, ctx.workspace / "defs.vh")
        finally:
            path.write_text(original)
    job = PreparationJob(SimpleNamespace(prepare_workspace=prepare), source, tmp_path / "prepared", "Adder", {}, source_manifest=manifest)
    job.execute()
    assert "changed after submission" in str(job.error)
    assert preparation_manifest(source) == manifest


def test_manifest_and_copy_include_dotfiles_but_exclude_runtime_state(tmp_path):
    """The shared generic policy hashes exactly the files copied into the workspace."""
    from ucagent.core.workspace.preparation import preparation_manifest
    source = raw_dut(tmp_path / "source")
    for relative in [".include/defs.vh", ".constraints", ".ucagent/info.json", ".git/HEAD", "export_cache/blob"]:
        path = source / relative
        path.parent.mkdir(exist_ok=True)
        path.write_text(relative)
    manifest = preparation_manifest(source)
    job = PreparationJob(SimpleNamespace(), source, tmp_path / "prepared", "Adder", {}, source_manifest=manifest)
    job.execute()
    assert job.error is None
    assert set(manifest) == {p.relative_to(job.context.workspace).as_posix() for p in job.context.workspace.rglob("*") if p.is_file()}
    assert {".include/defs.vh", ".constraints"} <= set(manifest)
    assert not any(key.startswith((".ucagent", ".git", "export_cache")) for key in manifest)


@pytest.mark.parametrize("kind", ["directory", "escape"])
def test_source_manifest_rejects_unsafe_links(tmp_path, kind):
    """Fingerprinting cannot admit source links that copying would reject."""
    from ucagent.core.workspace.preparation import preparation_manifest
    source = raw_dut(tmp_path / "source")
    if kind == "directory":
        (source / "cycle").symlink_to(source, target_is_directory=True)
    else:
        other = tmp_path / "outside.v"
        other.write_text("outside")
        (source / "escape.v").symlink_to(other)
    with pytest.raises(ValueError, match="symlink"):
        preparation_manifest(source)



def test_manifest_checks_cancellation_even_for_empty_inputs(tmp_path):
    """Traversing an empty directory tree still honors the preparation deadline/cancellation."""
    from ucagent.core.workspace.preparation import preparation_manifest
    from ucagent.runtime.workspace_preparation import PreparationCancelled
    (tmp_path / "empty").mkdir()
    def cancel():
        """Represent a cancellation already requested before scanning begins."""
        raise PreparationCancelled("stop scanning")
    with pytest.raises(PreparationCancelled, match="stop scanning"):
        preparation_manifest(tmp_path, check=cancel)


def test_preparation_hook_error_has_log_without_subprocess(tmp_path):
    """An early Python failure has operator diagnostics even before any exporter runs."""
    def prepare(ctx):
        ctx.progress("Checking source files")
        raise ValueError("Missing DUT specification")
    job = PreparationJob(SimpleNamespace(prepare_workspace=prepare), raw_dut(tmp_path / "source"),
                         tmp_path / "run/workspace", "Adder", {})
    job.execute()
    assert job.done.is_set() and isinstance(job.error, ValueError)
    assert job.phase == "Checking source files" and job.exit_code is None
    assert "Checking source files" in job.log_path.read_text()
    assert "Missing DUT specification" in job.log_path.read_text()


def test_preparation_uses_configured_application_search_paths(tmp_path, monkeypatch):
    """Preparing a local application uses the same configured discovery roots as task launch."""
    source = raw_dut(tmp_path / "source")
    home = tmp_path / "home"
    (home / ".ucagent").mkdir(parents=True)
    project = tmp_path / "applications"
    project.mkdir()
    (home / ".ucagent/setting.yaml").write_text(f'plugin:\n  search_paths: ["{project}"]\n')
    monkeypatch.setenv("HOME", str(home))
    selected = workflow("Formal", "formal")
    def resolve(selectors, *, search_paths):
        """Check the configured boundary while retaining the real preparation implementation."""
        assert selectors == ["formal:formal"]
        assert list(search_paths) == [project]
        return [], (SimpleNamespace(plugin=SimpleNamespace(name="formal")), selected)
    monkeypatch.setattr("ucagent.launcher.prepare_workspace.resolve_application_selection", resolve)
    target = prepare_workflow_workspace(application="formal:formal", source=source, workspace=tmp_path / "prepared", dut="Adder")
    assert (target / "Adder/Adder.v").read_text() == (source / "Adder.v").read_text()


def make_preview(*arguments):
    """Expand real recipes without executing preparation, cleanup, or model commands."""
    result = subprocess.run(["make", "--no-print-directory", "-n", *arguments], cwd=ROOT,
                            text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


@pytest.mark.parametrize("target", ["test_Adder", "test_multi_Adder", "test_with_master_Adder"])
@pytest.mark.parametrize("application,options", [("toffee-ut:ut", {}),
    ("unittest:unittest", {"simulator": "vcs", "blackbox": True})])
def test_prepare_and_launch_select_same_application(target, application, options):
    """Application overrides affect preparation and execution together, including multi mode."""
    preview = make_preview(target, "CMD=ucagent", f"APPLICATION={application}",
                           f"PREPARE_OPTIONS={json.dumps(options)}", "CWD=/tmp/a workspace")
    lines = [shlex.split(line) for line in preview.splitlines()]
    prepare = next(line for line in lines if "prepare-workspace" in line)
    launch = next(line for line in lines if line[0] == "ucagent")
    assert prepare[prepare.index("--application") + 1] == application
    assert json.loads(prepare[prepare.index("--options") + 1]) == options
    args = get_args(launch[1:])
    assert args.applications == [application] and args.dut == "Adder"
    assert args.workspace == "/tmp/a workspace/"


@pytest.mark.parametrize("target,variable,default", [
    ("test_Adder", "CWD", "workspace/Adder"),
    ("test_multi_Adder", "CWD", "workspace/Adder"),
    ("test_with_master_Adder", "CWD", "workspace/Adder"),
    ("formal_Adder", "FORMAL_CWD", "workspace/formal_Adder"),
    ("formal_mcp_Adder", "FORMAL_CWD", "workspace/formal_Adder"),
])
@pytest.mark.parametrize("custom", [None, "/tmp/custom-workspace"])
def test_make_preparation_and_launch_share_workspace(target, variable, default, custom):
    """Preparation and launch share the default workspace or the caller's explicit path."""
    overrides = [f"{variable}={custom}"] if custom else []
    lines = [shlex.split(line) for line in make_preview(target, "CMD=ucagent", *overrides).splitlines()]
    prepare = next(line for line in lines if "prepare-workspace" in line)
    launch = next(line for line in lines if line[0] == "ucagent")
    expected = Path(custom or default)
    assert Path(prepare[prepare.index("--workspace") + 1]) == expected
    assert Path(get_args(launch[1:]).workspace) == expected


def test_continue_preserves_launch_settings_without_preparation():
    """Resume forwards custom configuration, output and backend without copying source inputs."""
    preview = make_preview("continue_Adder", "PYTHON=/tmp/selected-python", "CFG=/tmp/custom config.yaml",
                           "BACKEND=blank", "OUTPUT=verification", "LOOP=")
    assert "prepare-workspace" not in preview
    command = shlex.split(preview.strip())
    assert command[:2] == ["/tmp/selected-python", "ucagent.py"]
    args = get_args(command[2:])
    assert args.dut == "Adder" and args.config == "/tmp/custom config.yaml"
    assert Path(args.workspace) == Path("workspace/Adder")
    assert args.output == "verification" and args.backend == "blank"
    assert args.applications == ["toffee-ut:ut"] and not args.loop


def test_python_selection_applies_to_preparation_and_execution():
    """The configured interpreter is used on both sides of workspace preparation."""
    preview = make_preview("test_Adder", "PYTHON=/tmp/selected-python")
    commands = [shlex.split(line) for line in preview.splitlines() if "ucagent" in line]
    assert len(commands) == 2 and all(line[0] == "/tmp/selected-python" for line in commands)


def test_global_without_initial_task_and_formal_remain_distinct():
    """Changing ordinary Make defaults does not submit a task on bare Global or replace Formal."""
    preview = make_preview("multi")
    command = next(shlex.split(line) for line in preview.splitlines() if "--agent-mode" in line)
    args = get_args(command[2:])
    assert args.applications is None and args.dut is None
    assert Path(args.workspace) == ROOT / "workspace"
    formal = make_preview("formal_Adder", "CMD=ucagent")
    assert formal.count("--application formal:formal") == 2


def test_make_init_stages_toffee_inputs_without_picker(tmp_path):
    """The actual Make preparation command succeeds for raw RTL without compiling it."""
    source = tmp_path / "source/Adder"
    source.mkdir(parents=True)
    (source / "Adder.v").write_text("module Adder; endmodule\n")
    (source / "README.md").write_text("Independent specification\n")
    workspace = tmp_path / "workspace"
    result = subprocess.run(["make", "init_Adder", f"PYTHON={sys.executable}",
                             f"SRC={source.parent}", f"CWD={workspace}"], cwd=ROOT,
                            text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (workspace / "Adder/Adder.v").read_text() == (source / "Adder.v").read_text()
    assert (workspace / "Adder/README.md").is_file()
    assert not (workspace / "ut_project/dut").exists()


def test_incremental_and_multirun_use_current_entrypoints():
    """Maintained examples select their intended workflow and expose required MCP file tools."""
    for target in ('init', 'init_test'):
        result = subprocess.run(['make', '-n', '-C', 'examples/IncrementTest', target, 'CMD=ucagent'],
                                cwd=ROOT, text=True, capture_output=True, timeout=20)
        assert result.returncode == 0, result.stderr
        command = next(shlex.split(line) for line in result.stdout.splitlines() if line.startswith('ucagent '))
        args = get_args(command[1:])
        assert args.applications == ['unittest:incremental'] and args.config is None
        assert args.mcp_server and not args.mcp_server_no_file_tools
    multirun = (ROOT / 'examples/MultiRun/Makefile').read_text()
    import re
    guide = re.search(r"while \[ ! -f '(guide_doc/[^']+)'", multirun)[1]
    assert (ROOT / 'ucagent/applications/ToffeeUT/src/toffee_ut' / guide).is_file()


def test_relative_sources_search_roots_and_reject_ambiguity(tmp_path):
    """A user-named source resolves outside project storage while keeping path boundaries."""
    from ucagent.util.project import declare_project
    project = tmp_path / 'workspace'
    project.mkdir()
    source = raw_dut(tmp_path / 'examples/Adder')
    catalog = DUTCatalog(project, [str(tmp_path)])
    assert catalog.resolve('Adder', 'examples/Adder') == ('Adder', source)
    with pytest.raises(ValueError, match='workspace roots'):
        catalog.source('../../')
    duplicate = raw_dut(project / 'examples/Adder')
    with pytest.raises(ValueError, match='Ambiguous source_workspace'):
        catalog.source('examples/Adder')
    assert catalog.source(str(source)) == source
    assert catalog.source(str(duplicate)) == duplicate
    other = tmp_path / 'workspace_B'
    declare_project(other, 'multi')
    raw_dut(other / 'output/task-000001/workspace')
    assert all(not Path(row['source_workspace']).is_relative_to(other) for row in catalog.list()['duts'])
