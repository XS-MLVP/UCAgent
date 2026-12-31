"""Capture the contracts and fill contents of a testbench for comparison."""

from hashlib import sha256
from pathlib import Path

from ..component import load_description, load_fill, load_fill_as_include
from .dut import plan_dut
from .env import plan_project_env


_AGENT_CONTRACT = {"interface.declarations", "transaction.definition", "response_transaction.definition"}


def environment_snapshot(
    bench_path: Path, *, allow_empty_sequences: bool = False, testplan: Path | None = None,
) -> dict:
    bench = load_description(bench_path)
    contracts = {str(bench_path): bench}
    fills = {}

    def remember_fill(description, field, filename):
        fill = load_fill(description, field, filename)
        path = str((description.parent / fill.path).resolve())
        digest = sha256(fill.source.encode()).hexdigest()
        if field in _AGENT_CONTRACT:
            contracts[path] = digest
        else:
            if field.startswith("env.coverage."):
                check = "coverage"
            elif field.startswith("env.scoreboards."):
                check = "scoreboard"
            elif field == "tb.top_fill":
                check = "top"
            else:
                check = "agent"
            fills.setdefault(check, {})[path] = digest
        if allow_empty_sequences and field.startswith("sequences.") and not fill.source.strip():
            return load_fill_as_include(description, field, filename)
        return fill

    env = plan_project_env(bench_path, bench, read_fill=remember_fill, testplan=testplan)
    for spec_path in {(bench_path.parent / agent.spec).resolve() for agent in env.agents}:
        spec = load_description(spec_path)
        contracts[str(spec_path)] = {field: value for field, value in spec.items() if field != "sequences"}
    dut = plan_dut(bench_path, bench["tb"], env.agents)
    if dut.top_fill is not None:
        remember_fill(bench_path, "tb.top_fill", dut.top_fill.as_posix())
    return {"contracts": contracts, "fills": fills}
