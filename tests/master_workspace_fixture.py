"""Canonical task records for tests of Master presentation and execution."""
from ucagent.core.multi_agent.global_agent.session_contracts import SuperRequest
from ucagent.util.project import declare_project


def reserve_workspace(server, dut="Adder"):
    """Reserve a task identity without constructing an Agent or running a compiler."""
    return server._create_workspace(spec=SuperRequest(workflow="toffee-ut:ut", dut_name=dut,
                                                     instruction="Verify the DUT"))


def ready_workspace(server, dut="Adder"):
    """Register a declared Single for queue and process-transport tests."""
    ws = reserve_workspace(server, dut)
    declare_project(ws["workspace_dir"], "single", dut, task_id=ws["task_id"], workflow="toffee-ut:ut", prepared=True)
    ws.update(project_mode="single", materialized=True)
    return ws
