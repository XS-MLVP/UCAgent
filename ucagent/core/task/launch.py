"""Shared operator settings for task executors and the Master listener."""
from typing import Annotated, Any, Literal, get_args

from pydantic import Field, StringConstraints, field_validator
from typing_extensions import TypedDict

from ucagent.core.task.contracts import StrictContract

LaunchMode = Literal["process", "docker", "docker_swarm", "k8s"]
NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Port = Annotated[int, Field(ge=-1, le=65535)]
EnvironmentName = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]
EnvironmentValue = Annotated[str, Field(pattern=r"^[^\x00]*$")] | bool | int | float


class TaskEnvironment(StrictContract):
    """Task overrides must be representable as process environment entries."""
    env: dict[EnvironmentName, EnvironmentValue] = Field(repr=False)


def normalize_launch_mode(value: Any) -> str:
    """Only one executor may be selected for a task."""
    if not isinstance(value, str) or value not in get_args(LaunchMode):
        raise ValueError(f"Unsupported launch_mode. Supported values: {', '.join(get_args(LaunchMode))}")
    return value


def launch_modes(value) -> list[str]:
    """Preserve operator preference order for both scalar and list declarations."""
    items = value if isinstance(value, list) else [value]
    if not items:
        raise ValueError("launch.default_args.launch_mode must contain at least one executor")
    return list(dict.fromkeys(normalize_launch_mode(item) for item in items))


class LaunchArguments(TypedDict, total=False):
    """Sparse child command defaults. Omission leaves the selected workflow in control."""
    applications: list[str]
    plugin: list[str]
    config: str
    override: dict[str, Any]
    output: str
    backend: str | None
    launch_mode: LaunchMode | Annotated[list[LaunchMode], Field(min_length=1)]
    master: str
    use_zip_workspace: bool
    workspace_base: str | dict[LaunchMode | Literal["*"], str]
    template_dir: str
    template_overwrite: bool
    template_cfg_override: list[str]
    stream_output: bool
    human: bool
    interaction_mode: Literal["standard", "enhanced", "advanced"]
    force_todo: bool | None
    use_todo_tools: bool | None
    emulate_config: bool
    use_skill: bool | None
    extra_skill_path: str
    seed: int
    tui: bool
    web_console: bool | str
    web_terminal: bool | str
    sys_tips: str
    ex_tools: list[str]
    no_embed_tools: bool | None
    loop: bool
    loop_msg: str | None
    log: bool
    log_file: str
    msg_file: str
    mcp_server: bool
    mcp_server_no_file_tools: bool
    mcp_server_host: str
    mcp_server_port: Port
    force_stage_index: Annotated[int, Field(ge=0)] | None
    no_write: list[str]
    gen_instruct_file: str
    append_py_path: list[str]
    ref: list[str]
    skip: list[int]
    unskip: list[int]
    icmd: list[str]
    no_history: bool
    enable_context_manage_tools: bool
    exit_on_completion: bool
    meta: dict[str, Any] | list[str]
    export_cmd_api: str
    web_console_capture_path: str
    extra_args: list[str]


class SyncWorkspace(TypedDict, total=False):
    """Worker archive synchronization rules."""
    on_stage_complete: bool
    on_exit: bool
    ignore_patterns: str | list[str]


class MasterApiSettings(StrictContract):
    """Network settings shared by management and worker startup."""
    host: NonEmpty = "0.0.0.0"
    port: Port = 8800
    sync_workspace: SyncWorkspace = Field(default_factory=dict)


class BrowseRoot(StrictContract):
    """A directory displayed in the DUT source browser."""
    path: NonEmpty
    name: str = ""


class Mount(StrictContract):
    """Explicit mapping between host and container paths."""
    source: NonEmpty
    target: NonEmpty


class ClusterSettings(TypedDict, total=False):
    """Deployment options consumed by the executor adapters."""
    image: NonEmpty
    container_command: NonEmpty | list[NonEmpty]
    master_ip: NonEmpty | dict[LaunchMode, NonEmpty] | list[dict[LaunchMode, NonEmpty]]
    docker_network: str
    docker_extra_args: list[str]
    swarm_extra_args: list[str]
    k8s_namespace: NonEmpty
    k8s_image_pull_policy: str
    k8s_service_account: str
    k8s_node_selector: dict[str, str]
    k8s_tolerations: list[dict[str, Any]]
    k8s_resources: dict[str, Any]
    extra_mounts: list[Mount | Annotated[str, Field(pattern=r"^[^:]+:.+$")]]


class LaunchConfiguration(StrictContract):
    """Validate deployment data independently of workflow catalog and profile resolution."""
    default_args: LaunchArguments = Field(default_factory=dict, repr=False)
    cluster: ClusterSettings = Field(default_factory=dict)
    file_browser_roots: list[NonEmpty | BrowseRoot] = Field(default_factory=list)
    default_env: list[EnvironmentName | dict[EnvironmentName, EnvironmentValue]] = Field(default_factory=list, repr=False)
    catalog: dict[str, Any] = Field(default_factory=dict)
    profiles: dict[str, Any] = Field(default_factory=dict)
    target_configs: dict[str, str] = Field(default_factory=dict)

    @field_validator("default_env")
    @classmethod
    def validate_environment(cls, values):
        """Each mapping assigns a single variable, allowing ordered references."""
        if any(isinstance(item, dict) and len(item) != 1 for item in values):
            raise ValueError("Each launch.default_env entry must be a name or a single variable mapping")
        return values


class DeploymentSettings(StrictContract):
    """Keep full dotted paths in validation errors for operator-owned sections."""
    master_api: MasterApiSettings
    launch: LaunchConfiguration
