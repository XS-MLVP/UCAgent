"""Create an editable Agent description, fill files and SystemVerilog scaffold."""

from collections.abc import Sequence
from pathlib import Path
import re

import yaml

from ..component import SV_IDENTIFIER
from ..output import publish_scaffold
from ._preview import plan_agent_preview
from .agent import write_agent_plan
from .sequence import sequence_fill_path


def _write_agent(root: Path, name: str, response: bool, operations: Sequence[str]) -> None:
    interface = f"fills/{name}_if_declarations.svh"
    transaction = f"fills/{name}_txn_definition.svh"
    driver = f"fills/{name}_drive_trans.svh"
    monitor = f"fills/{name}_collect_trans.svh"
    sequences = {operation: sequence_fill_path(name, operation).as_posix() for operation in operations}
    fills = [interface, transaction, driver, monitor, *sequences.values()]
    description = {
        "name": name,
        "interface": {"declarations": interface, "drives": []},
        "transaction": {"definition": transaction},
        "sequences": sequences,
        "agent": {
            "driver": {"drive_trans": driver},
            "monitor": {"collect_trans": monitor},
        },
    }
    if response:
        response_definition = f"fills/{name}_rsp_definition.svh"
        description["response_transaction"] = {"definition": response_definition}
        fills.append(response_definition)

    for filename in fills:
        path = root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    spec = root / "agent.yaml"
    spec.write_text(yaml.safe_dump(description, allow_unicode=True, sort_keys=False), encoding="utf-8")

    plan = plan_agent_preview(spec)
    write_agent_plan(plan, root / "preview")

    readme = f"""# {name} Agent

[agent.yaml](agent.yaml) declares the interface, transactions, Driver, Monitor, and reusable
sequences. Add your implementation to the files listed under `fills/`.
Register the transaction and its fields in the transaction fill. Implement
`drive_trans()` to drive the interface and `collect_trans()` to sample it and
publish transactions. In `interface.drives`, list the mapped interface signals
driven by the active Agent. Clocks, resets and other received signals are supplied
by their owning component.

## Reference the scaffold

Open `preview/` to see where each SV fill goes. Edit the files under `fills/`.

## Implement the Flat Sequences

Each registered Flat Sequence sends items for this Agent and exposes the
parameters that tests can set when starting it. Add or remove operations from
the Agent directory.

```bash
ucuvmgen agent sequence -a agent.yaml transfer
ucuvmgen agent sequence -d agent.yaml transfer
```

Implement `body()` in the fill created under `fills/sequences/`. Removing an
operation unregisters it and keeps its fill. Both commands update the
scaffold in `preview/`.

## Generate sources with fills expanded

Run this command from the Agent directory after completing the fills.

```bash
ucuvmgen agent check agent.yaml
ucuvmgen agent generate agent.yaml
```

Compile the sources under `generated/`. Add the Agent root and `generated/` to
the simulator's include paths. Compile Accellera UVM 1.2 and `uc_agent_base_pkg`
first, followed by the interface and transaction packages. Compile the response
package if the Agent declares a separate response type, and compile
`generated/sequence/{name}_seq_pkg.sv` if the Agent declares any sequences.
Then compile `{name}_agent_pkg.sv`.

A testbench can also reference `agent.yaml` directly to generate and instantiate
this agent.
"""
    (root / "README.md").write_text(readme, encoding="utf-8")


def init_agent(
    name: str, output: Path | None = None, *, response: bool = False, sequences: Sequence[str] | None = None
) -> list[Path]:
    """Generate a new Agent directory without replacing any existing content."""
    if re.fullmatch(SV_IDENTIFIER, name) is None:
        raise ValueError(f"Agent name must be a valid SystemVerilog identifier: {name}")
    operations = tuple(sequences or ())
    if len(set(operations)) != len(operations):
        raise ValueError("Sequence operation names must be unique")
    destination = (output if output is not None else Path(f"{name}_agent")).absolute()
    return publish_scaffold(destination, lambda root: _write_agent(root, name, response, operations))
