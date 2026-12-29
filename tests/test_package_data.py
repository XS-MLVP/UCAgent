"""Guard the installed-wheel runtime resource contract."""

from pathlib import Path
import tomllib


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def test_package_data_declares_every_runtime_resource_type() -> None:
    """The wheel must retain files consumed after Python package installation."""

    pyproject = tomllib.loads(
        (REPOSITORY_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    patterns = pyproject["tool"]["setuptools"]["package-data"]
    root = REPOSITORY_ROOT / "ucagent"
    included = {path.relative_to(root).as_posix() for pattern in patterns["ucagent"]
                for path in root.glob(pattern) if path.is_file()}
    assert not any(path.startswith(("applications/", "plugins/")) for path in included)
    assert {
        "setting.yaml", "SKILL.md", "core/locales/zh.yaml", "core/multi_agent/global_agent/workflow.yaml",
        "interfaces/terminal/tui/styles/default.tcss",
        "interfaces/server/static/surfer/surfer_bg.wasm", "interfaces/server/templates/master.html",
    } <= included
    file_clients = ("claude", "copilot", "kilo", "opencode", "qwen")
    expected_backend_assets = {f"config_{name}.yaml" for name in (*file_clients, "codex")}
    expected_backend_assets.update(f"templates/{name}.json.j2" for name in file_clients)
    expected_backend_assets.add("templates/opencode_v2.json.j2")
    asset_prefix = "core/backends/assets/"
    assert {path.removeprefix(asset_prefix) for path in included if path.startswith(asset_prefix)} == expected_backend_assets
    assert set(patterns["ucagent.applications"]) == {
        "DVSpec/ucagent-plugin.toml", "DVSpec/README.md", "DVSpec/docs/integration.md", "DVSpec/docs/api.md",
        "DVSpec/src/**/*",
        "ToffeeUT/ucagent-plugin.toml", "ToffeeUT/src/**/*",
    }
    assert set(patterns["ucagent.plugins"]) == {
        "Lemmas/ucagent-plugin.toml", "Lemmas/src/**/*",
    }
