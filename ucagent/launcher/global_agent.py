"""Wire persistent Global conversations to the same-root Master service and public API."""
from pathlib import Path
import json
import secrets

from ucagent.interfaces.server.api_master.server import MasterApiServer
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
from ucagent.runtime.agent_sessions import AgentSessions


def configure_agent_sessions(agent, prepared):
    """Inject management capabilities without adding launch or transport policy to core."""
    host = agent.runtime_host
    result_path = agent.cfg.get_value("agent_run.result_path", None)
    if result_path:
        path = Path(result_path).resolve()
        if path.is_relative_to(Path(agent.workspace).resolve()):
            raise ValueError("Runtime receipts must be outside the business workspace")
        host.events.identity = {"task_id": agent.cfg.get_value("agent_run.task_id"),
                                "client_id": agent.cfg.get_value("agent_run.client_id")}
        multi = getattr(agent, "multi_agent", None)
        owner = multi if multi is not None else host.operations
        gate_lock = __import__("threading").RLock()
        def execution_gate():
            """Fence pause heartbeats and reserve capacity before each resumed execution."""
            with gate_lock:
                if multi is not None and getattr(owner, "execution_reservation", None) and multi.issue is None:
                    return
                import requests
                clients = host.services.connections()
                if not clients:
                    raise RuntimeError("Master execution admission is not connected")
                client = next(iter(clients.values()))
                reservation = secrets.token_hex(16)
                response = requests.post(client.master_url + "/api/execution/reserve", headers=client._headers(),
                    json={"task_id": agent.cfg.get_value("agent_run.task_id"), "agent_id": client.agent_id,
                          "reservation": reservation}, timeout=10)
                if not response.ok:
                    raise RuntimeError(f"Master denied execution admission: {response.text[:1000]}")
                owner.execution_reservation = reservation
        owner.execution_gate = execution_gate
    service = getattr(agent, "global_service", None)
    if service is None:
        return None
    project = Path(prepared.project_root or agent.workspace).resolve()
    session = Path(agent.workspace).parent
    client = MasterTaskClient.discover(project)
    owned = client is None
    if owned:
        manifest = project / ".ucagent/master_db/connection.json"
        previous = json.loads(manifest.read_text()) if manifest.exists() else {}
        status = host.services.start("master", lambda: MasterApiServer(
            workspace=str(project), cfg=agent.cfg, host="127.0.0.1", port=previous.get("port", 0), sock="",
            password=previous.get("password") or secrets.token_urlsafe(24),
            access_key=previous.get("access_key") or secrets.token_urlsafe(24)))
        if not status["ok"]:
            raise RuntimeError(status["message"])
        server = host.services.get("master")
        client = MasterTaskClient(f"http://127.0.0.1:{server.port}", server.password)
    host.events.identity = {"session_id": session.name, "agent_role": "global"}
    # Agent metadata uses an empty string for an omitted config; the loader expects None.
    runtime = AgentSessions(service, project, client=client, host=host, session_dir=session,
                            config_file=getattr(agent, "config_file", None) or None)
    runtime.owns_master = owned
    service.attach_runtime(runtime)
    host.agent_sessions = runtime
    runtime.start()
    return runtime
