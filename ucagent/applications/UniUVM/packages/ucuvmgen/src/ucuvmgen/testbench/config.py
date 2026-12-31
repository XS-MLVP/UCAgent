"""Edit testbench configuration and prepare its editable fill files."""

from collections.abc import Callable
from functools import partial
from pathlib import Path
import re
from string import Template
from textwrap import indent
from typing import Literal

import yaml

from ..component import SV_IDENTIFIER, load_description, relative_input_path
from .._config_edit import ConfigUpdate, remove_yaml_field, update_yaml_field, write_config
from ..output import write_components
from ._preview import include_agent_previews
from .coverage import coverage_fill_paths, load_covergroups
from ._layout import default_scoreboards, work_dir
from .env import validate_env_description
from .tb import plan_tb_preview
from .test import sync_test_paths, validate_test_paths


AgentAction = Literal["add", "update", "remove"]


def plan_testbench_init(description: Path, name: str, *, directory: Path = Path(".")) -> ConfigUpdate:
    if re.fullmatch(SV_IDENTIFIER, name) is None:
        raise ValueError(f"Verification project name must be a valid SystemVerilog identifier: {name}")
    description = description.absolute()
    header = {"name": name}
    if directory != Path("."):
        header["work_dir"] = directory.as_posix()
    directory = work_dir(description, header)
    scoreboards = default_scoreboards(directory)
    template = Path(__file__).resolve().parents[1] / "templates" / "testbench.yaml.tmpl"
    text = Template(template.read_text(encoding="utf-8")).substitute(
        prefix="" if directory == Path(".") else directory.as_posix() + "/",
        project_header=yaml.safe_dump(header, sort_keys=False).rstrip("\n"),
        scoreboards=indent(yaml.safe_dump({"scoreboards": scoreboards}), "  ").rstrip("\n"),
    )
    return ConfigUpdate(description, None, text, (description.parent / scoreboards["scoreboard"]["checks"],))


def apply_testbench_update(
    update: ConfigUpdate, *, testplan: Path | None = None, check_path: Callable[[Path], None] | None = None,
) -> list[Path]:
    """Publish the configuration and its generated reference sources together."""
    try:
        document = yaml.safe_load(update.updated)
    except yaml.YAMLError as error:
        raise ValueError(f"{update.path}: {error}") from error
    description = update.path.resolve()
    bench = plan_tb_preview(description, document, testplan=testplan)
    plan = include_agent_previews(description, document, bench)
    output = description.parent
    sources = {output / path: source for path, source in plan.sources.items()}
    obsolete = tuple(output / path for path in plan.obsolete)
    if check_path is not None:
        paths = [path for path in update.fills if not path.is_file()]
        if update.changes_description:
            paths.append(update.path)
        for path in (*paths, *sources, *obsolete):
            check_path(path)
    return write_config(
        update, refresh=partial(write_components, sources, input_files=plan.input_files, obsolete=obsolete),
    )


def init_testbench(name: str, output: Path | None = None) -> list[Path]:
    directory = output or Path(f"{name}_dv")
    return apply_testbench_update(plan_testbench_init(directory / "testbench.yaml", name))


def _read_config(description: Path) -> tuple[Path, str, dict]:
    description = description.resolve()
    original = description.read_text(encoding="utf-8")
    document = load_description(description)
    validate_env_description(description, document)
    validate_test_paths(description, document.get("tests", {}))
    return description, original, document


def _fill_targets(
    description: Path, document: dict, selected: list[str], testplan: Path,
) -> tuple[Path, ...]:
    env = document["env"]
    tests = document.get("tests", {})
    registered = [
        *(value["checks"] for value in env["scoreboards"].values()),
        *env.get("coverage", {}).get("groups", {}).values(),
        *tests.get("cases", {}).values(),
    ]
    for value in (document["tb"].get("top_fill"), tests.get("hierarchical_sequences")):
        if value is not None:
            registered.append(value)
    paths = [(description.parent / value).resolve() for value in registered]
    model_paths = {
        (description.parent / config["reference_model"]).resolve()
        for config in env["scoreboards"].values()
        if "reference_model" in config
    }
    if len(set(paths)) != len(paths) or model_paths.intersection(paths):
        raise ValueError(f"{description}: Multiple testbench fills refer to the same file")
    protected = {description, testplan.resolve(), (description.parent / "testplan.yaml").resolve()}
    protected.update((description.parent / agent["spec"]).resolve() for agent in env["agents"].values())
    targets = tuple((description.parent / value).resolve() for value in selected)
    if overlap := protected.intersection(targets):
        raise ValueError(f"{description}: Fill paths overlap input descriptions: {', '.join(map(str, sorted(overlap)))}")
    return targets


def _remove_agent_mappings(description: Path, document: dict, text: str, instance: str) -> str:
    dut = document["tb"].get("dut", {})
    if not isinstance(dut, dict):
        raise ValueError(f"{description}: tb.dut must be a mapping")
    prefix = f"{instance}."
    for field in ("ports", "unconnected"):
        if field not in dut:
            continue
        current = dut[field]
        if not isinstance(current, dict):
            raise ValueError(f"{description}: tb.dut.{field} must be a mapping")
        if not all(isinstance(endpoint, str) for endpoint in current):
            raise ValueError(f"{description}: tb.dut.{field} keys must be endpoint names")
        remaining = {endpoint: value for endpoint, value in current.items() if not endpoint.startswith(prefix)}
        if remaining != current:
            dut[field] = remaining
            text = update_yaml_field(text, document, field, section=("tb", "dut"))
    return text


def plan_agent_update(
    description: Path, action: AgentAction, instance: str, *, spec: str | None = None, mode: str | None = None
) -> ConfigUpdate:
    description, original, document = _read_config(description)
    agents = document["env"]["agents"]
    previous = agents.get(instance)
    if action == "add":
        if previous is not None:
            raise ValueError(f"{description}: Agent instance already exists: {instance}")
        if spec is None:
            raise ValueError(f"{description}: Adding an agent requires an Agent spec: {instance}")
    elif action in ("update", "remove"):
        if previous is None:
            raise ValueError(f"{description}: Unknown agent instance: {instance}")
    else:
        raise ValueError(f"Unknown agent action: {action}")

    if action == "remove":
        if spec is not None or mode is not None:
            raise ValueError("Removing an agent only takes its instance name")
        del agents[instance]
        text = update_yaml_field(original, document, "agents", section=("env",))
        text = _remove_agent_mappings(description, document, text, instance)
        return ConfigUpdate(description, original, text)

    if spec is None and mode is None:
        raise ValueError("Updating an agent requires --spec, --mode, or both")
    config = dict(previous) if previous is not None else {"mode": "active"}
    if spec is not None:
        config["spec"] = spec
    field = f"env.agents.{instance}.spec"
    agent_spec = relative_input_path(description, field, config["spec"])
    if not (description.parent / agent_spec).is_file():
        raise ValueError(
            f"{description}: {field} must reference an existing Agent description: {agent_spec}. "
            "Create it with ucuvmgen agent init first."
        )
    if mode is not None:
        config["mode"] = mode
    agents[instance] = config
    validate_env_description(description, document)
    text = original if config == previous else update_yaml_field(original, document, "agents", section=("env",))
    return ConfigUpdate(description, original, text)


def configure_agent(
    description: Path, action: AgentAction, instance: str, *,
    spec: str | None = None, mode: str | None = None, testplan: Path | None = None,
) -> list[Path]:
    update = plan_agent_update(description, action, instance, spec=spec, mode=mode)
    return apply_testbench_update(update, testplan=testplan)


def plan_coverage_update(
    description: Path, *, testplan: Path | None = None, delete: bool = False,
) -> ConfigUpdate:
    description, original, document = _read_config(description)
    if delete:
        return ConfigUpdate(description, original, remove_yaml_field(original, "coverage", section=("env",)))
    env = document["env"]
    existing = env.get("coverage", {})
    plan_file = testplan if testplan is not None else description.with_name("testplan.yaml")
    groups = coverage_fill_paths(
        load_covergroups(plan_file), existing.get("groups", {}), work_dir(description, document)
    )
    coverage = {"groups": groups}
    env["coverage"] = coverage
    fills = _fill_targets(description, document, list(groups.values()), plan_file)
    text = original if existing == coverage else update_yaml_field(original, document, "coverage", section=("env",))
    return ConfigUpdate(description, original, text, fills)


def configure_coverage(
    description: Path, *, testplan: Path | None = None, delete: bool = False,
) -> list[Path]:
    if testplan is None and not delete:
        raise ValueError("Syncing coverage requires --testplan <path>.")
    update = plan_coverage_update(description, testplan=testplan, delete=delete)
    return apply_testbench_update(update, testplan=testplan)


def plan_tests_update(
    description: Path, *, testplan: Path | None = None, delete: bool = False,
) -> ConfigUpdate:
    description, original, document = _read_config(description)
    if delete:
        return ConfigUpdate(description, original, remove_yaml_field(original, "tests"))
    existing = document.get("tests", {})
    plan_file = testplan if testplan is not None else description.with_name("testplan.yaml")
    tests = sync_test_paths(description, plan_file, existing, work_dir(description, document))
    document["tests"] = tests
    fills = _fill_targets(
        description, document, [tests["hierarchical_sequences"], *tests["cases"].values()], plan_file,
    )
    text = original if tests == existing else update_yaml_field(original, document, "tests")
    return ConfigUpdate(description, original, text, fills)


def configure_tests(
    description: Path, *, testplan: Path | None = None, delete: bool = False,
) -> list[Path]:
    if testplan is None and not delete:
        raise ValueError("Syncing tests requires --testplan <path>.")
    update = plan_tests_update(description, testplan=testplan, delete=delete)
    return apply_testbench_update(update, testplan=testplan)
