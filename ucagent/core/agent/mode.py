"""Separate the public execution mode from the role of an internal child."""


GLOBAL_DUT_NAME = "mission"


def agent_role(cfg):
    """Resolve the controller role independently of workflow mode."""
    runtime = cfg.get_value("runtime_options", {})
    runtime = runtime.as_dict() if hasattr(runtime, "as_dict") else runtime
    run = cfg.get_value("agent_run", {})
    run = run.as_dict() if hasattr(run, "as_dict") else run
    if not isinstance(runtime, dict) or not isinstance(run, dict):
        raise ValueError("runtime_options and agent_run must be mappings")
    mode = runtime.get("agent_mode", "single")
    if mode not in ("single", "multi"):
        raise ValueError("runtime_options.agent_mode must be single or multi")
    role = run.get("agent_role")
    if role == "global":
        return role
    if role is not None and (role != "super" or mode != "multi"):
        raise ValueError("agent_run.agent_role requires a Global session or an internal Super in multi mode")
    return role or ("super" if mode == "multi" else "single")
