"""Wire persistent Global conversations to the same-root Master service and public API."""
from pathlib import Path

from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
from ucagent.runtime.global_session.sessions import GlobalSession


def configure_agent_sessions(agent, prepared, *, settings=None):
    """Inject management capabilities without adding launch or transport policy to core."""
    host = agent.runtime_host
    service = getattr(agent, "global_service", None)
    if service is None:
        return None
    root = Path(prepared.launch_root or agent.workspace).resolve()
    client = MasterTaskClient.discover(root)
    if client is None:
        from ucagent.launcher.master import ensure_master
        client = ensure_master(root, settings=settings)
    elif settings:
        # Global may narrow the running owner's source policy, but cannot revise it.
        from ucagent.util.workspace_identity import source_roots
        if client.workspace_roots:
            allowed = source_roots(root, client.workspace_roots)
            requested = source_roots(root, prepared.cfg.get_value("management.workspace_roots", []))
            if any(not any(path.is_relative_to(base) for base in allowed) for path in requested):
                raise ValueError("Global source roots are outside the running Master's policy")
            settings = {key: value for key, value in settings.items() if key != "management.workspace_roots"}
        if settings:
            client.local("check-settings", settings)
    # Agent metadata uses an empty string for an omitted config; the loader expects None.
    runtime = GlobalSession(root, settings=service.settings, catalog=service.catalog, cfg=agent.cfg,
                            client=client, host=host,
                            config_file=prepared.cfg.__dict__.get("_user_config_file") or getattr(agent, "config_file", None) or None)
    service.execute = runtime.dispatch
    service.context_tasks = runtime.context_tasks
    host.agent_sessions = runtime
    runtime.start()
    return runtime
