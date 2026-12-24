"""Build and run the repository's small DUT regressions without a model."""

import argparse
from contextlib import closing, redirect_stdout
from importlib import import_module
import json
from pathlib import Path
import shutil
import sys

import yaml

from ucagent.core.plugins import load_plugin
from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.runtime.task_workspaces import prepare_new_task
from ucagent.util.persistence import DirectoryLease
from ucagent.util.workspace_identity import controller_lock, read_workspace_identity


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
    parser.add_argument("--workspace", type=Path, required=True, help="A new management root, or the numbered task directory with --replay")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", metavar="NODEID", help="Run exactly one previously collected pytest node in place")
    mode.add_argument("--simulator", choices=("verilator", "vcs", "uvs"), default="verilator")
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    if args.replay is not None and not args.replay.strip():
        parser.error("--replay requires an exact pytest node ID")
    if args.workspace.is_symlink() or (not args.replay and workspace.exists()):
        parser.error("Choose a new management root, or pass --replay with its task directory")
    with redirect_stdout(sys.stderr):
        result = run_example(args, workspace, parser)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] and set(result["tests"]) == {"PASS"} else 1


def run_example(args, workspace, parser):
    """Keep diagnostics separate from the JSON result for both builds and replays."""
    application = load_plugin("toffee-ut").plugin
    from toffee_ut.workspace.layout import project_layout
    from toffee_ut.simulation.pytest_runner import current_run, run_tests

    dut = args.dut
    workflow = next(item for item in application.workflows if item.name == "ut")
    if not args.replay:
        workspace = prepare_new_task(workspace_root=workspace, source=EXAMPLES / dut, dut=dut,
                                     workflow_ref="toffee-ut:ut", workflow=workflow)
    identity = read_workspace_identity(workspace)
    if not (identity and identity.get("prepared") and identity["dut"] == dut
            and identity["workflow"] == "toffee-ut:ut" and identity["agent_mode"] == "single"):
        parser.error("Select the prepared Single UT task for this DUT")
    with closing(DirectoryLease(controller_lock(workspace, "single"))):
        if read_workspace_identity(workspace) != identity:
            parser.error("Task identity changed while acquiring the controller lock")
        if args.replay:
            root = project_layout(workspace, dut)["root"]
            current_run(workspace, "ut_project", dut, nodeid=args.replay)
            result = run_tests(workspace, dut, targets=[args.replay])
        else:
            root, built = build_example(workspace, dut, args.simulator)
            result = run_tests(workspace, dut) if built["ok"] else built
        if result["ok"]:
            nodes = json.loads((root / result["run"] / "cases.json").read_text())["collection"]
            if args.replay and nodes != [args.replay]:
                raise ValueError("The replay must select exactly the supplied pytest node ID")
            result["nodes"] = nodes
        result.update(task_id=identity["task_id"], workspace_dir=str(workspace), project_dir=str(root))
        return result


def build_example(workspace, dut, simulator):
    """Inventory and build only inside the final task directory, under its controller lease."""
    from toffee_ut.simulation.dut_build import build_dut
    from toffee_ut.workspace.layout import project_layout
    from toffee_ut.workspace.project_setup import scaffold
    from toffee_ut.tools import UTProject

    cfg = resolve_task_configuration(workspace, dut, applications=["toffee-ut:ut"]).cfg
    inventory = UTProject(workspace=str(workspace), dut=dut, project="ut_project", cfg=cfg).invoke({"action": "inspect"})
    if not inventory["ok"]:
        raise RuntimeError(inventory["error"])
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
    built = build_dut(workspace, dut, "ut_project", rtl, filelist=dependencies, simulator=simulator)
    return root, built


if __name__ == "__main__":
    raise SystemExit(main())
