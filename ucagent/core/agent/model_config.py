"""Resolve a model connection before constructing an Agent's backend."""

import os

from pydantic import BaseModel, ConfigDict, Field

from ucagent.util.config import Config


class ModelConnection(BaseModel):
    """Optional connection fields shared by Agent layers and Sub roles."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    model_name: str | None = None
    api_base: str | None = None
    api_key: str | None = Field(default=None, repr=False)


def _openai_fields(settings):
    """Resolve accepted LangChain field names before applying connection precedence."""
    settings = dict(settings)
    for alias, canonical in (("base_url", "openai_api_base"), ("api_key", "openai_api_key")):
        if alias in settings:
            settings[canonical] = settings.pop(alias)
    return settings


def resolve_agent_model_config(cfg, layer, *, connection=None, model_overrides=None):
    """Apply layer and role settings to a private copy of the common configuration."""
    layers = cfg.get_value("agent_models", Config())
    if not isinstance(layers, Config):
        raise ValueError("agent_models must map Agent layers to model connections")
    raw = layers.get_value(layer, Config())
    scoped = ModelConnection.model_validate(raw.as_dict() if isinstance(raw, Config) else raw)
    values = {name: value for name, value in scoped.model_dump().items() if value}
    if connection is not None:
        values.update({name: value for name, value in connection.model_dump().items() if value})

    data = cfg.as_dict()
    if isinstance(data.get("openai"), dict):
        data["openai"] = _openai_fields(data["openai"])
    resolved = Config(data)
    overrides = model_overrides or {}
    if isinstance(overrides.get("openai"), dict):
        overrides = {**overrides, "openai": _openai_fields(overrides["openai"])}
    provider = overrides.get("model_type", cfg.get_value("model_type", "openai"))
    if values:
        # External command clients use OpenAI-compatible field names for this contract.
        fields = {"api_base": "openai_api_base", "api_key": "openai_api_key"}
        resolved.merge_from_dict({"openai": {fields.get(name, name): value for name, value in values.items()}})
        if provider in ("anthropic", "google_genai"):
            native_fields = {"api_base": "base_url"}
            resolved.merge_from_dict({provider: {native_fields.get(name, name): value
                                                 for name, value in values.items()}})
    return resolved.merge_from_dict(overrides)


def model_subprocess_environment():
    """Keep layer defaults in UCAgent and give clients only their resolved settings."""
    env = os.environ.copy()
    for layer in ("GLOBAL", "SUPER", "SUB"):
        for field in ("MODEL_NAME", "API_BASE", "API_KEY"):
            env.pop(f"{layer}_{field}", None)
    return env
