"""Validate CLI option dependencies and service startup ordering."""

from ucagent.launcher.plan import LaunchRequest
import os
import sys
from unittest import mock

import pytest

current_dir = os.path.dirname(os.path.abspath(__file__))
repo_root = os.path.abspath(os.path.join(current_dir, ".."))
repo_package_root = os.path.join(repo_root, "ucagent")
sys.path.insert(0, repo_root)

loaded_ucagent = sys.modules.get("ucagent")
loaded_ucagent_path = os.path.abspath(getattr(loaded_ucagent, "__file__", "") or "")
if loaded_ucagent is not None and not loaded_ucagent_path.startswith(repo_package_root + os.sep):
    for module_name in list(sys.modules):
        if module_name == "ucagent" or module_name.startswith("ucagent."):
            del sys.modules[module_name]

from ucagent.interfaces.cli.arguments import get_args
from ucagent.launcher.entry import run

pytestmark = pytest.mark.usefixtures("cli_runtime")


@pytest.fixture(autouse=True)
def _create_named_dut_sources(tmp_path):
    """Provide a minimal RTL input under each conventional DUT directory."""
    for dut_name in ("dut", "DUT"):
        source = tmp_path / dut_name
        source.mkdir(exist_ok=True)
        (source / f"{dut_name}.v").write_text(
            f"module {dut_name}; endmodule\n", encoding="utf-8"
        )


def _parse_args(*arguments):
    with mock.patch("sys.argv", ["ucagent", *arguments]):
        return get_args()


def test_skill_support_uses_config_default_and_accepts_explicit_overrides():
    default_args = _parse_args("workspace", "dut")
    enabled_args = _parse_args("workspace", "dut", "--use-skill")
    disabled_args = _parse_args("workspace", "dut", "--no-use-skill")

    assert default_args.use_skill is True
    assert default_args._use_skill_explicit is False
    assert enabled_args.use_skill is True
    assert enabled_args._use_skill_explicit is True
    assert disabled_args.use_skill is False
    assert disabled_args._use_skill_explicit is True


@pytest.mark.parametrize(
    ("arguments", "expected_overrides"),
    [
        ([], []),
        (["--use-skill"], [{"skill.use_skill": True}]),
        (["--no-use-skill"], [{"skill.use_skill": False}]),
    ],
)
def test_skill_cli_only_overrides_config_when_explicit(
    tmp_path, arguments, expected_overrides
):
    with mock.patch("sys.argv", ["ucagent", str(tmp_path), "dut", *arguments]), \
            mock.patch("ucagent.core.agent.execution.VerifyAgent") as verify_agent:
        run()

    assert verify_agent.call_args.kwargs["cfg_override"] == expected_overrides


def test_extra_skill_path_enables_skill_support(tmp_path):
    skill_path = tmp_path / "extra-skills"
    skill_path.mkdir()

    with mock.patch(
        "sys.argv",
        [
            "ucagent",
            str(tmp_path),
            "dut",
            "--extra-skill-path",
            str(skill_path),
        ],
    ), mock.patch("ucagent.core.agent.execution.VerifyAgent") as verify_agent:
        run()

    assert verify_agent.call_args.kwargs["cfg_override"] == [
        {"skill.use_skill": True},
        {"skill.extra_skill_path": str(skill_path)},
    ]


def test_extra_skill_path_rejects_explicitly_disabled_skills(tmp_path):
    with mock.patch(
        "sys.argv",
        [
            "ucagent",
            str(tmp_path),
            "dut",
            "--no-use-skill",
            "--extra-skill-path",
            str(tmp_path / "extra-skills"),
        ],
    ), pytest.raises(
        ValueError, match="--extra-skill-path cannot be used with --no-use-skill"
    ):
        run()


def test_langchain_backend_does_not_require_mcp_server():
    args = _parse_args("workspace", "dut", "--backend", "langchain")

    assert args.backend == "langchain"


def test_blank_backend_does_not_require_mcp_server():
    """BlankBackend is a local no-model backend and has no MCP dependency."""
    args = _parse_args("workspace", "dut", "--backend", "blank")

    assert args.backend == "blank"


def test_command_backend_uses_private_mcp_after_final_config(tmp_path):
    """Managed CLI execution can start with only its own private MCP listener."""
    from ucagent.launcher.preparation import prepare_launch
    from ucagent.interfaces.cli.options import parse_launch_options
    config = tmp_path / "launch.yaml"
    config.write_text('applications: []\ncommon:\n  agent:\n    backend:\n      key_name: claude\n')
    args = _parse_args(str(tmp_path), "DUT", "--config", str(config))
    _, plan, _ = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    assert plan.backend == "claude" and plan.model_requested and "mcp" not in plan.services


@pytest.mark.parametrize("mcp_option", ["--mcp-server", "--mcp-server-no-file-tools"])
def test_non_langchain_backend_accepts_either_mcp_server_option(mcp_option):
    args = _parse_args(
        "workspace",
        "dut",
        "--backend",
        "claude",
        mcp_option,
    )

    assert args.mcp_server is True or args.mcp_server_no_file_tools is True


def test_non_langchain_backend_allows_embed_tools_when_mcp_is_enabled():
    args = _parse_args(
        "workspace",
        "dut",
        "--backend",
        "codex",
        "--mcp-server",
        "--no-embed-tools",
        "false",
    )

    assert args.mcp_server is True
    assert args.no_embed_tools is False


def test_cli_starts_mcp_before_headless_backend_run(tmp_path, cli_runtime):
    """Headless command-line backends must receive a ready MCP endpoint."""

    with mock.patch(
        "sys.argv",
        [
            "ucagent",
            str(tmp_path),
            "dut",
            "--backend",
            "opencode",
            "--mcp-server-no-file-tools",
            "--mcp-server-port",
            "-1",
        ],
    ), mock.patch("ucagent.core.agent.execution.VerifyAgent") as verify_agent:
        agent = verify_agent.return_value
        agent.cfg.mcp_server.host = "127.0.0.1"
        lifecycle = []

        def start_mcp(**kwargs):
            lifecycle.append(("start_mcp", kwargs))
            return {"ok": True, "message": "MCP server started"}

        def run_agent():
            lifecycle.append(("run", {}))

        cli_runtime.services.start_mcp.side_effect = start_mcp
        cli_runtime.startup.start.side_effect = lambda *args, **kwargs: run_agent()

        run()

    assert lifecycle[0][0] == "start_mcp"
    assert lifecycle[0][1]["host"] is None
    assert isinstance(lifecycle[0][1]["port"], int)
    assert lifecycle[0][1]["no_file_ops"] is True
    assert lifecycle[1] == ("run", {})


def test_cli_aborts_before_backend_run_when_mcp_start_fails(tmp_path, cli_runtime):
    """An unavailable MCP endpoint must stop command-line model execution."""

    with mock.patch(
        "sys.argv",
        [
            "ucagent",
            str(tmp_path),
            "dut",
            "--backend",
            "opencode",
            "--mcp-server-no-file-tools",
        ],
    ), mock.patch("ucagent.core.agent.execution.VerifyAgent") as verify_agent:
        agent = verify_agent.return_value
        cli_runtime.services.start_mcp.return_value = {"ok": False, "message": "MCP server failed to start"}

        with pytest.raises(RuntimeError, match="MCP server failed to start"):
            run()

    cli_runtime.registry.execute.assert_not_called()
