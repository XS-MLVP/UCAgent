"""Use a real Git checkout and RTL artifacts with only the expensive compiler replaced."""

import os
import platform
import json
import re
import subprocess
import sys
from pathlib import Path

# Mixed invocations that collect this tree together with the repository's own
# tests resolve the pytest config at the repository root, so this project's
# ``pythonpath = ["src"]`` setting does not apply; make the repository root and
# the plugin source importable here as well.
_REPO_ROOT = str(Path(__file__).resolve().parents[4])
_PLUGIN_SRC = str(Path(__file__).resolve().parents[1] / "src")
for _entry in (_REPO_ROOT, _PLUGIN_SRC):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import pytest

from rtl2spec.documents import artifact_paths, generate_port_scaffold
from rtl2spec.evidence import read_json
from rtl2spec.tools import RTL2SpecCommand
from rtl2spec.review import prepare_review

_PROJECT = Path(__file__).resolve().parents[1]
DVSPEC = _PROJECT / 'standards/DVSpec' if (_PROJECT / 'PKG-INFO').is_file() else _PROJECT.parent / 'DVSpec'
DVSPEC_MODEL = DVSPEC / 'src/dvspec/spec/Model/example/GenericBlock_model.yaml'

RTL = """// Test fixture, not XiangShan design evidence.
module Sbuffer (
 input clock,
 input reset,
 input [7:0] io_data,
 output [7:0] io_result
);
assign io_result = io_data;
endmodule
"""
STATE_RTL = RTL.replace('endmodule', """logic ready_q, status_q;
always_ff @(posedge clock or posedge reset)
  if (reset) ready_q <= 1'b0;
  else ready_q <= io_data[0];
always_ff @(posedge clock) status_q <= io_data[1];
wire flag = ready_q | status_q;
endmodule""")


def executable(path: Path, text: str) -> None:
    """Install an executable external-tool fixture under the temporary workspace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


@pytest.fixture(autouse=True)
def forbid_real_workflow_processes(monkeypatch):
    """Require explicit mocks for agent execution, including subprocess launch paths."""
    original_popen = subprocess.Popen

    def guarded_popen(command, *args, **kwargs):
        """Allow local tools and CLI help, never an actual model-backed mission."""
        arguments = command if isinstance(command, (list, tuple)) else [str(command)]
        agent_command = any(Path(str(argument)).name in {"codex", "opencode", "ucagent", "rtl2spec"} for argument in arguments)
        if agent_command and "--help" not in arguments:
            pytest.fail(f"Real agent process forbidden in tests: {arguments[:5]}")
        return original_popen(command, *args, **kwargs)

    def forbidden_exec(*args, **kwargs):
        """Process replacement must always be captured by the individual test."""
        pytest.fail("Real execv forbidden in tests")

    monkeypatch.setattr(subprocess, "Popen", guarded_popen)
    monkeypatch.setattr(os, "execv", forbidden_exec)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """Create source plus local fake Java/Mill/Espresso; production scripts remain intact."""
    root = tmp_path / "workspace with spaces"
    source = root / "third_party/XiangShan"
    (source / "src/main/scala/top").mkdir(parents=True)
    (source / "src/main/scala/top/Configs.scala").write_text(
        "class DefaultConfig\nclass TestConfig\n"
    )
    (source / "src/main/scala/Sbuffer.scala").write_text("class Sbuffer\n")
    (source / ".mill-version").write_text("fixture\n")
    executable(source / "src/main/resources/espresso", "#!/bin/sh\nexit 0\n")
    for args in (
        ["init", "-q"],
        ["add", "."],
        [
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            "Test fixture",
        ],
    ):
        subprocess.run(
            ["git", "-C", str(source), *args], check=True, capture_output=True
        )
    with (source / ".git/info/exclude").open("a") as exclude:
        exclude.write("\n/fm_agent/\n/.codegraph/\n")
    java = root / ".cache/fake-jdk/bin/java"
    executable(java, "#!/bin/sh\necho 'openjdk version \"17-fixture\"' >&2\n")
    monkeypatch.setenv("JAVA_HOME", str(java.parent.parent))
    espresso_key = f"{platform.system()}-{platform.machine()}".lower()
    executable(
        root
        / f".cache/tools/espresso/{espresso_key}/85265139e9598852f9388d293658a1977a829a01/espresso",
        "#!/bin/sh\nexit 0\n",
    )
    executable(
        root / ".cache/tools/mill/fixture/mill",
        f'''#!{sys.executable}
"""Simulate only TopMain's external compilation, writing actual parseable RTL."""
import os, sys, time
from pathlib import Path
args = sys.argv[1:]
target = Path(args[args.index('--target-dir') + 1])
count = Path(os.environ['RTL2SPEC_WORKSPACE']) / '.cache/compiler-calls'
count.write_text(str(int(count.read_text()) + 1) if count.exists() else '1')
time.sleep(float(os.environ.get('RTL2SPEC_TEST_DELAY', '0')))
if not os.environ.get('RTL2SPEC_TEST_NO_RTL'):
    rtl = {RTL!r}
    if os.environ.get('RTL2SPEC_TEST_HIERARCHY'):
        rtl = rtl.replace('endmodule', 'Child a();\\nChild b();\\nendmodule')
        (target / 'Child.sv').write_text(os.environ.get('RTL2SPEC_TEST_CHILD_RTL',
                                                     'module Child; Leaf grandchild(); endmodule\\n'))
        (target / 'Leaf.sv').write_text('module Leaf; endmodule\\n')
        (target / 'source-files.f').write_text('Sbuffer.sv Child.sv Leaf.sv\\n')
    if os.environ.get('RTL2SPEC_TEST_STATE_RTL'):
        rtl = os.environ['RTL2SPEC_TEST_STATE_RTL']
        if rtl == '1':
            rtl = {STATE_RTL!r}
    macro = os.environ.get('RTL2SPEC_TEST_FUNCTION_MACRO')
    if macro:
        definition = '`define PASS(x) x\\n'
        if macro != '1':
            header = target / 'defs.svh'
            if macro == 'header':
                header.write_text(definition)
                with header.open('a') as stream:
                    stream.write('`define PORT_MSB 7\\n')
                rtl = rtl.replace('[7:0]', '[`PORT_MSB:0]')
            elif macro in ('external', 'linked'):
                (target.parent / 'defs.svh').write_text(definition)
                if macro == 'linked':
                    header.symlink_to('../defs.svh')
            include = '../defs.svh' if macro == 'external' else 'defs.svh'
            definition = '`include "' + include + '"\\n'
        rtl = definition + rtl.replace('assign io_result = io_data;', 'assign io_result = `PASS(io_data);')
    zero_ports = os.environ.get('RTL2SPEC_TEST_ZERO_PORTS')
    if zero_ports:
        empty = 'module Sbuffer; endmodule\\n'
        rtl = '`ifdef UNUSED\\n' + rtl + '`else\\n' + empty + '`endif\\n' if zero_ports == 'conditional' else empty
    if os.environ.get('RTL2SPEC_TEST_INVALID_RTL_BODY'):
        rtl = rtl.replace('assign io_result = io_data;', 'assign io_result = ;')
    (target / 'Sbuffer.sv').write_text(rtl)
    if os.environ.get('RTL2SPEC_TEST_FILELIST'):
        (target / 'filelist.f').write_text('Sbuffer.sv\\n')
sys.exit(int(os.environ.get('RTL2SPEC_TEST_RC', '0')))
''',
    )
    return root


@pytest.fixture
def hierarchy_workspace(workspace, monkeypatch):
    """Capture a repeated child and a depth-two grandchild through the compiler stub."""
    monkeypatch.setenv("RTL2SPEC_TEST_HIERARCHY", "1")
    return workspace


@pytest.fixture
def capture_evidence(hierarchy_workspace):
    """Run the public evidence action with a selectable output and capture settings."""
    def capture(output="outputs", settings=None):
        """Return the manifest produced by the packaged command."""
        root = hierarchy_workspace
        tool = RTL2SpecCommand(workspace=str(root), output_dir=output,
                               write_dirs=[output, ".cache", "third_party/XiangShan"], analysis=settings)
        result = tool._run("evidence", "Sbuffer")
        assert result["ok"], json.dumps(result, ensure_ascii=False, indent=2)
        return read_json(root / output / "evidence/manifest.json")

    return capture


@pytest.fixture
def command(workspace):
    """Use the real plugin tool and packaged subprocess with its normal write policy."""
    return RTL2SpecCommand(
        workspace=str(workspace),
        write_dirs=[
            "outputs",
            ".cache",
            "third_party/XiangShan",
        ],
        un_write_dirs=[".ucagent"],
    )


def fixture_model(root, module, output_dir='outputs', *, document=None):
    """Bind the synthetic document fixtures to the real capture and render their plans."""
    from rtl2spec.documents import signal_port_rows
    from rtl2spec.model_workflow import run_model
    from rtl2spec.review import behavior_ids
    from dvspec.model_yaml import dump_model, load_yaml_record

    folder = root / output_dir
    manifest = read_json(folder / 'evidence/manifest.json')
    design = document or (folder / f'{module}_design_document_zh.md').read_text()
    options = dict(generic='source_baseline' in manifest, analysis=manifest['schema_version'] == 4, preview=False)
    config = manifest['config']
    result = run_model(root, module, config, output_dir, action='init', **options)
    assert result['ok'], result
    path = folder / f'{module}_model.yaml'
    data = load_yaml_record(path.read_text())
    data.update(behaviors={}, scenario_reviews=[], connections={}, overview='测试用模块', clock_reset='按本次采集的接口定义接入')
    for row in signal_port_rows(design):
        name, group, description, _, _, _, domain = [value.strip('` ') for value in row['cells']]
        if name in data['ports']:
            data['ports'][name].update(group=group, domain=domain, description=description)
            data['connections'][group] = description
    lines = (folder / f'evidence/{module}.sv').read_text().splitlines()
    data['sources']['SRC-RTL'].update(ranges=[[1, len(lines)]], basis='本测试顶层连续赋值及接口')
    if not options['generic']:
        view = result['scope']['rtl']
        assert view == f'{output_dir}/evidence/{module}.preprocessed.sv'
        active = (manifest['modules'][0] if options['analysis'] else manifest)['preprocessed_sha256']
        if active != data['rtl_sha256']:
            data['sources']['SRC-ACTIVE'] = dict(kind='implementation', path=view, sha256=active,
                ranges=[[1, len((root / view).read_text().splitlines())]], basis='当前编译条件下的活动赋值及连接')
    names = behavior_ids(design)
    data['features']['FEAT-DATA'] = dict(title='数据通路', summary='检查端口关系', flow='输入驱动到输出', highlights=names)
    data['scenarios']['SCN-STABLE'] = dict(title='稳定输入', given='复位无效', steps=['驱动有效输入，等待组合稳定'])
    for name in names:
        data['behaviors'][name] = dict(feature='FEAT-DATA', flow='从输入到输出', when='输入稳定',
            expect='输出与参考值一致', timing='组合稳定后', ports=list(data['ports']), sources=list(data['sources']),
            checks={'compare': dict(sample='输出稳定后', observe='输出', compare='与输入计算出的参考值相同',
                                    checked_ports=['io_result'] if module == 'ExampleBlock' else [])})
        data['scenario_reviews'].append(dict(behavior=name, scenario='SCN-STABLE', decision='required', basis='确认稳定输出值'))
    data['coverpoints']['CP-DATA'] = dict(sample='输入稳定', expression=next(iter(data['ports'])),
        behaviors=names, rationale='覆盖低电平', bins={'low': dict(label='低', match=dict(kind='value', value=0), at_least=1)})
    data['testpoints']['TP-DATA'] = dict(goal='确认结果', priority='P0', method='simulation', bindings=[
        dict(scenario='SCN-STABLE', check=name + '.compare', bins=['CP-DATA.low']) for name in names])
    for item in data['reviews']:
        item.update(decision='excluded', sources=list(data['sources']), basis='本测试仅检查文档结构，未验证时序')
    path.write_text(dump_model(data))
    result = run_model(root, module, config, output_dir, action='render', **options)
    assert result['ok'], result


def draft(root: Path, output_dir: str = "outputs") -> None:
    """Write the maintained complete fixture following the template structure."""
    design, plan, report = artifact_paths(root, "Sbuffer", output_dir)
    for path in (design, report):
        path.parent.mkdir(parents=True, exist_ok=True)
    design.write_text(
        (Path(__file__).parent / "fixtures/Sbuffer_design_document_zh.md").read_text(
            encoding="utf-8"
        ).replace("outputs/evidence/", f"{output_dir}/evidence/"),
        encoding="utf-8",
    )
    report.write_text(
        """\n# RTL2Spec 质量复核报告

## 输入基线

Synthetic fixture for Sbuffer/DefaultConfig; captured RTL is the only input.

## 源码复核发现

BEH-FORWARD was compared with the captured assignment and its E-RTL-01 range.

## 结构化事实统计

| 统计项 | 数量 | 说明 |
| --- | ---: | --- |
| BEH-* 总数 | 1 | 当前行为数 |
| asserted | 1 | assignment fact |
| no_deterministic_fact | 0 | 无 |
| 关联 OPEN-* | 0 | 无 |

## OPEN 与限制

OPEN-FORMAL-01 保持 Open；本 fixture 不声称已经完成 formal。

## 未执行验证

仿真、综合、回归、断言编译、formal 和 coverage 均为 Unrun。

## 验收范围

仅覆盖文档、源码证据、端口映射和复核记录的一致性。
"""
    )
    manifest = root / output_dir / "evidence/manifest.json"
    if manifest.is_file() and 'generation_status' in read_json(manifest):
        fixture_model(root, 'Sbuffer', output_dir)
        try:
            manifest_value = json.loads(manifest.read_text(encoding="utf-8"))
            schema = manifest_value.get("schema_version")
            generate_port_scaffold(
                root,
                "Sbuffer",
                manifest_value.get("config", "DefaultConfig"),
                generic=schema == 3,
                output_dir=output_dir,
            )
        except (OSError, ValueError, KeyError, TypeError):
            # Some negative tests intentionally create an incomplete manifest.
            pass


def complete_review(root: Path, module: str = "Sbuffer", config: str = "DefaultConfig", *,
                    generic: bool = False, output_dir: str = "outputs", analysis=None) -> None:
    """Fill explicit synthetic review records for the fixture's combinational assignment."""
    prepare_review(root, module, config, generic=generic, output_dir=output_dir, analysis=analysis)
    path = root / output_dir / "semantic_review.json"
    value = json.loads(path.read_text())
    rtl = (root / output_dir / "evidence" / f"{module}.sv").read_text()
    assignment = re.search(r"\bassign\s+([A-Za-z_][A-Za-z0-9_$]*)\s*=\s*([A-Za-z_][A-Za-z0-9_$]*)\s*;", rtl)
    assert assignment is not None
    lhs, rhs = assignment.groups()
    assignment_line = rtl.count("\n", 0, assignment.start()) + 1
    for behavior in value["behaviors"]:
        behavior.update(
            fact_status="asserted",
            facts=[
                {
                    "kind": "assignment", "supports": ["data"],
                    "lhs": lhs,
                    "rhs": rhs,
                    "operator": "=",
                    "process": "continuous",
                    "event": None,
                    "guards": [],
                    "evidence": [
                        {
                            "path": f"{output_dir}/evidence/{module}.sv",
                            "start_line": assignment_line,
                            "end_line": assignment_line,
                        }
                    ],
                }
            ],
        )
        for aspect, check in behavior["checks"].items():
            check.update(status="not_applicable", conclusion="Synthetic fixture: continuous assignment has no storage, bypass, configuration control or recovery state.",
                         evidence=[{"path": f"{output_dir}/evidence/{module}.sv", "start_line": 2, "end_line": 8}])
            if aspect == "verification_plan":
                check.update(status="reviewed", conclusion="Synthetic forwarding check compares the current input and output.")
    path.write_text(json.dumps(value, indent=2) + "\n")


@pytest.fixture
def artifacts(command, workspace):
    """Generate fixture evidence and synchronize document metadata."""
    result = command._run("evidence", "Sbuffer")
    assert result["ok"], result
    draft(workspace)
    assert command._run("metadata", "Sbuffer")["ok"]
    complete_review(workspace)
    result = command._run("finalize", "Sbuffer")
    assert result["ok"], result
    return workspace
