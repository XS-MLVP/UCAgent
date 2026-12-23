"""Build and run the repository's small DUT regressions without a model."""

import argparse
from importlib import import_module
import json
from pathlib import Path
import shutil

import yaml

from ucagent.core.plugins import load_plugin
from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.runtime.workspace_preparation import PreparationJob


EXAMPLES = Path(__file__).resolve().parent.parent
REQUIREMENTS = {
    "Adder": "The 64-bit sum and separate carry represent a + b + cin.",
    "Mux": "The output equals the selected input bit for all four selectors.",
    "FSM": "An active-low press emits one pulse; reset clears the pulse.",
    "ALU754": "Arithmetic operations produce the specified IEEE-754 single-precision result and comparison flags.",
    "uart_tx": "An enabled transfer emits a start bit, eight LSB-first data bits, the configured parity, and stop bits. A full 16-byte FIFO rejects further writes without changing queued bytes.",
}


def main():
    """Prepare a fresh source copy, build it with Picker, and run Toffee's managed tests."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dut", choices=REQUIREMENTS)
    parser.add_argument("--workspace", type=Path, required=True, help="A new workspace path")
    parser.add_argument("--simulator", choices=("verilator", "vcs", "uvs"), default="verilator")
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    if args.workspace.is_symlink() or workspace.exists():
        parser.error("Choose a new workspace path")
    application = load_plugin("toffee-ut").plugin
    from toffee_ut.simulation.dut_build import build_dut
    from toffee_ut.workspace.layout import project_layout
    from toffee_ut.workspace.project_setup import scaffold
    from toffee_ut.simulation.pytest_runner import run_tests
    from toffee_ut.tools import UTProject

    dut = args.dut
    workflow = next(item for item in application.workflows if item.name == "ut")
    job = PreparationJob(workflow, EXAMPLES / dut, workspace, dut, {},
                         log_path=workspace / ".ucagent/preparation.log")
    job.execute()
    if job.error:
        raise RuntimeError(f"Could not prepare {dut}: {job.error}") from job.error
    cfg = resolve_task_configuration(workspace, dut, applications=["toffee-ut:ut"]).cfg
    inventory = UTProject(workspace=str(workspace), dut=dut, project="ut_project", cfg=cfg).invoke({"action": "inspect"})
    if not inventory["ok"]:
        parser.exit(1, f"{inventory['error']}\n")
    scaffold(workspace, dut)
    layout = project_layout(workspace, dut)
    root = layout["root"]
    shutil.copyfile(Path(__file__).with_name("fixtures.py"), root / "conftest.py")
    # The directed examples keep the entire environment in the root fixtures.
    metadata = root / 'workspace.json'
    registration = json.loads(metadata.read_text())
    registration['duts'][dut]['environment'] = 'conftest.py'
    metadata.write_text(json.dumps(registration, indent=2) + '\n')
    bench = f"{dut.lower()}_cases.py"
    test_folder = root / layout["tests"][0]
    test_folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(__file__).with_name(bench), test_folder / f"test_{dut.lower()}.py")
    categories = import_module(f'.{dut.lower()}_cases', __package__).CATEGORIES
    contracts = {
        "design": {"kind": "design", "dut": dut,
            "behavior_groups": [{"id": "FG-OUTPUT", "behavior": REQUIREMENTS[dut], "source": f"{dut}/README.md",
                                 "responsibility": dut, "requirements": ["FC-RESULT"]}],
            "checkpoints": [{"id": "CK-RESULT", "requirement": "FC-RESULT", "stimulus": "Directed inputs",
                             "observation": "Public outputs", "comparison": REQUIREMENTS[dut]}],
            "requirements": [{"id": "FC-RESULT", "statement": REQUIREMENTS[dut],
            "precondition": "Legal inputs and reset as required by the DUT specification.", "observation": "Public DUT outputs",
            "timing": "At combinational stabilization or at the specified clock edge", "source": f"{dut}/README.md", "basis": "confirmed"}]},
        "verification": {"kind": "verification", "dut": dut,
            "behavior_matrix": [{"id": f"M-{name}", "scenario": "S1", "checkpoint": "CK-RESULT",
                                 "outcome": name, "status": "planned"} for name in categories],
            "scenarios": [{"id": "S1", "requirement": "FC-RESULT",
            "stimulus": "Apply the directed input vectors in the example test file", "expected": REQUIREMENTS[dut],
            "oracle": "Calculate expected outputs from the specification and input vectors",
            "completion": "Check the public outputs at each specified observation point", "status": "active"}]},
    }
    for kind, content in contracts.items():
        (root / layout[f"{kind}_spec"]).write_text(
            f"\n# {dut} {kind}\n\n```yaml\n{yaml.safe_dump(content, sort_keys=False)}```\n", encoding="utf-8")
    rtl = f"{dut}/{dut}.v"
    listing = workspace / dut / "filelist.txt"
    dependencies = [f"{dut}/{entry}" for entry in listing.read_text().split() if entry != f"{dut}.v"] if listing.is_file() else []
    built = build_dut(workspace, dut, "ut_project", rtl, filelist=dependencies, simulator=args.simulator)
    result = run_tests(workspace, dut) if built["ok"] else built
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] and set(result["tests"]) == {"PASS"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
