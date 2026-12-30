"""Exercise the workspace layout through the same tools used by Sync."""

from pathlib import Path
from shutil import copyfile, copytree
from types import SimpleNamespace

import yaml

from uniuvm.tools.sync_env import GenerateUvmTestbench, GenerateUvmTestbenchDraft
from uniuvm.tools.testbench_config import (
    InitUvmTestbench, SetUvmTestbenchAgent, SyncUvmCoverage, SyncUvmTests,
)
from uniuvm.utils.run_repair import _source_state
from uniuvm.utils.verification_report import _platform
from ucuvmgen.testbench import check_testbench, list_testbench_sources


def test_project_layout(tmp_path):
    example = Path(__file__).resolve().parents[1] / "packages/ucuvmgen/examples/adder"
    project = tmp_path / "uvm_project"
    project.mkdir()
    manager = SimpleNamespace(
        workspace=str(tmp_path),
        agent=SimpleNamespace(output_dir=project.name),
        cfg=SimpleNamespace(write_dirs=[project.name], un_write_dirs=[]),
    )
    bench = project / "testbench.yaml"
    plan = project / "testplan.yaml"
    copytree(example / "rtl", project / "rtl")
    copyfile(example / "testplan.yaml", plan)
    assert "testbench.yaml" in InitUvmTestbench().bind(manager)._run("adder")
    document = yaml.safe_load(bench.read_text())
    assert document["work_dir"] == ".uniuvm"
    assert document["env"]["scoreboards"]["scoreboard"]["checks"] == ".uniuvm/fills/scoreboard_checks.svh"
    document["tb"] = yaml.safe_load((example / "testbench.yaml").read_text())["tb"]
    bench.write_text(yaml.safe_dump(document, sort_keys=False))
    copytree(example / "agents", project / ".uniuvm/agents")
    result = SetUvmTestbenchAgent().bind(manager)._run("add", "agent", ".uniuvm/agents/adder_agent/agent.yaml")
    assert result.startswith("Updated:"), result
    for tool in (SyncUvmCoverage, SyncUvmTests):
        result = tool().bind(manager)._run()
        assert result.startswith("Updated:"), result
    for fill in (example / "fills").rglob("*.svh"):
        dest = project / ".uniuvm" / fill.relative_to(example)
        assert dest.is_file()
        copyfile(fill, dest)
    original = _source_state(project)
    assert ".uniuvm/agents/adder_agent/agent.yaml" in original
    assert ".uniuvm/fills/scoreboard_checks.svh" in original

    draft = GenerateUvmTestbenchDraft().bind(manager)._run()
    assert ".uniuvm/preview/tb_top.sv" in draft, draft
    assert not (project / "tb").exists()
    result = GenerateUvmTestbench().bind(manager)._run()
    assert "uvm_project/tb/tb_top.sv" in result, result
    assert (project / "tb/filelist.f").is_file()
    assert not (project / "tb/source_index.json").exists()
    assert not {"agents", "fills", "preview", "generated", "sync-builds"} & {p.name for p in project.iterdir()}
    report = check_testbench(bench, testplan=plan)
    report.raise_for_errors()
    report.tests.raise_for_errors()
    index = list_testbench_sources(bench, testplan=plan)
    assert index["covergroups"]["addition_cg"]["fill"] == ".uniuvm/fills/coverage/addition_cg.svh"
    assert all((project / "tb" / name).is_file() for name in index["files"])
    platform = _platform(project, yaml.safe_load(bench.read_text()))
    assert "](tb/)" in platform and "](.uniuvm/fills/)" in platform
    build = project / ".uniuvm/sync-builds/compile-1/build/tb"
    build.mkdir(parents=True)
    (build / "tb_top.sv").touch()
    assert _source_state(project) == original


def test_runner_compiles_filelist_and_tracks_inputs(tmp_path):
    from uniuvm.utils.compile_inputs import _compile_input_files, fingerprint_compile_inputs
    from uniuvm.utils.runner import _prepare_compile, _settings

    project = copytree(Path(__file__).resolve().parents[1] / "packages/ucuvmgen/examples/mcdf", tmp_path / "project")
    config = _settings({"simulator": "vcs"}, project)

    def prepare(build):
        argv = _prepare_compile(project, build, config)
        filelist = build / "tb/filelist.f"
        assert argv[argv.index("-f") + 1] == str(filelist)
        assert not any(arg.endswith(".sv") or arg.startswith("+incdir+") for arg in argv)
        inputs = _compile_input_files(argv, build)
        assert filelist in inputs
        assert build / "tb/tb_top.sv" in inputs
        assert project / "fills/coverage/arbitration_cg.svh" in inputs
        assert any(p.is_relative_to(project / "rtl") and p.suffix == ".v" for p in inputs)
        return fingerprint_compile_inputs(argv, build, config)

    initial = prepare(tmp_path / "first")
    assert prepare(tmp_path / "other") == initial
    fill = project / "fills/coverage/arbitration_cg.svh"
    fill.write_text(fill.read_text() + "\n// changed\n")
    assert prepare(tmp_path / "other") != initial
