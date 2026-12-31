"""Resolve simulator paths relative to run.yaml and isolate setup in the child."""

from hashlib import sha256
from pathlib import Path


def resolve_environment(project: Path, options: dict) -> dict:
    if not isinstance(options, dict):
        raise ValueError("environment 应为映射")
    unknown = options.keys() - {"setup", "executable", "coverage_executable"}
    if unknown:
        raise ValueError(f"environment 包含未知字段 {list(unknown)}")
    result = {}
    for key, value in options.items():
        if not isinstance(value, str) or not value.strip() or "\0" in value:
            raise ValueError(f"environment.{key} 应为非空路径或命令名")
        if key == "setup" or "/" in value:
            path = (project / Path(value).expanduser()).absolute()
            if key == "setup":
                if not path.is_file():
                    raise ValueError(f"environment.setup 脚本不存在：{path}")
                result["setup_sha256"] = sha256(path.read_bytes()).hexdigest()
            value = str(path)
        result[key] = value
    return result


def launch_argv(argv: list[str], environment: dict) -> list[str]:
    setup = environment.get("setup")
    if not setup:
        return argv
    # No shell interpolation of user arguments. Keep setup output out of simulation logs.
    script = (
        'load_env() { source "$0"; }; '
        'load_env >/dev/null || { echo "Simulator setup failed: $0" >&2; exit 1; }; '
        'exec "$@"'
    )
    return ["/bin/bash", "-c", script, setup, *argv]
