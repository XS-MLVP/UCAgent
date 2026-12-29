"""Shared operator settings for task executors and the Master listener."""
from typing import Annotated, Any, Literal, get_args

from pydantic import Field, StringConstraints, field_validator
from typing_extensions import TypedDict

from ucagent.core.task.contracts import StrictContract

DEFAULT_MASTER_PORT = 8800
DEFAULT_DISPLAY_SNAPSHOT_INTERVAL = 30
DEFAULT_CMD_PORT = 8765
DEFAULT_MCP_PORT = 5000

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
        raise ValueError("deployment.launch_mode must contain at least one executor")
    return list(dict.fromkeys(normalize_launch_mode(item) for item in items))


class SingleLaunchOptions(TypedDict, total=False):
    """Interaction options for direct Single execution only."""
    interaction_mode: Literal["standard", "enhanced", "advanced"]
    force_todo: bool | None
    use_todo_tools: bool | None


class ExecutionOptions(TypedDict, total=False):
    """Role-specific execution preferences shared by Single and Super."""
    loop: bool
    loop_msg: str | None
    embed_tools: Literal["auto", "on", "off"]
    exit_on_completion: bool


class InterfaceOptions(TypedDict, total=False):
    """Task interface, service and log requests."""
    stream_output: bool
    human: bool
    tui: bool
    web_console: bool | str
    web_terminal: bool | str
    mcp_server: bool
    mcp_server_no_file_tools: bool
    mcp_server_host: str
    mcp_server_port: Port
    log: bool
    log_file: str
    msg_file: str


def mcp_mode(options):
    """Resolve the service switch before applying the optional file-tool restriction."""
    if options.get("mcp_server") is False:
        return "off"
    if options.get("mcp_server_no_file_tools"):
        return "restricted"
    return "full" if options.get("mcp_server") else "off"


class TaskLaunchOptions(SingleLaunchOptions, ExecutionOptions, InterfaceOptions, total=False):
    """Explicitly selectable task options, including the advanced launch form."""
    template_cfg_override: list[str]
    use_skill: bool | None
    extra_skill_path: str
    seed: int
    sys_tips: str
    ex_tools: list[str]
    no_write: list[str]
    gen_instruct_file: str
    append_py_path: list[str]
    ref: list[str]
    skip: list[int]
    unskip: list[int]
    enable_context_manage_tools: bool
    extra_args: list[str]


class ManagedLaunchOptions(TaskLaunchOptions, total=False):
    """Dispatch also carries resolved inputs, operator policy and process metadata."""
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
    force_stage_index: Annotated[int, Field(ge=0)] | None
    icmd: list[str]
    meta: dict[str, Any] | list[str]
    export_cmd_api: str
    web_console_capture_path: str


class SyncWorkspace(TypedDict, total=False):
    """Worker archive synchronization rules."""
    on_stage_complete: bool
    on_exit: bool
    ignore_patterns: str | list[str]


class MasterApiSettings(StrictContract):
    """Network settings shared by management and worker startup."""
    host: NonEmpty = "127.0.0.1"
    port: int = Field(default=DEFAULT_MASTER_PORT, ge=0, le=65535)
    display_snapshot_interval: int = Field(default=DEFAULT_DISPLAY_SNAPSHOT_INTERVAL, gt=0)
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
    launch_mode: LaunchMode | Annotated[list[LaunchMode], Field(min_length=1)] = "process"
    workspace_base: str | dict[LaunchMode | Literal["*"], str] = ""
    use_zip_workspace: bool = False
    cluster: ClusterSettings = Field(default_factory=dict)
    default_env: list[EnvironmentName | dict[EnvironmentName, EnvironmentValue]] = Field(default_factory=list, repr=False)

    @field_validator("default_env")
    @classmethod
    def validate_environment(cls, values):
        """Each mapping assigns a single variable, allowing ordered references."""
        if any(isinstance(item, dict) and len(item) != 1 for item in values):
            raise ValueError("Each deployment.default_env entry must be a name or a single variable mapping")
        return values
