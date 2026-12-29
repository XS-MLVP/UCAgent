"""Shared operator settings and launch schemas for the command service."""

from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StrictStr, TypeAdapter, field_validator


class ApplicationSession(BaseModel):
    """Launch one application, with explicit working directory and environment."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    command: StrictStr = Field(min_length=1, max_length=16384, description="Program and quoted arguments; use an explicit shell for shell syntax.")
    mode: Literal["gui", "console"] = "gui"
    name: StrictStr = Field(default="", max_length=200)
    cwd: StrictStr = Field(default=".", max_length=4096)
    env: dict[StrictStr, StrictStr] = Field(default_factory=dict)
    idle_timeout: int = Field(default=-1, strict=True, ge=-1, le=4_294_967,
                              description="Seconds without a connected client before exiting; -1 disables the timeout.")

    @field_validator("idle_timeout")
    @classmethod
    def validate_idle_timeout(cls, value):
        """Require a disabled timeout or a positive whole number of seconds."""
        if value == 0:
            raise ValueError("Use -1 or a positive number of seconds.")
        return value


class SessionPreset(ApplicationSession):
    """An explicitly published form preset using the normal session fields."""

    label: StrictStr = Field(min_length=1, max_length=80, pattern=r"\S")


class WebViewer(BaseModel):
    """A same-origin viewer page that consumes the canonical meta query argument."""
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    kind: Literal["web"]
    url: StrictStr


class XpraViewer(BaseModel):
    """Trusted operator configuration for an application launcher and its argv."""
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    kind: Literal["xpra"]
    script: StrictStr = Field(min_length=1)
    args: list[StrictStr] = Field(default_factory=lambda: ["--meta", "{wave_meta}"])
    env: dict[StrictStr, StrictStr] = Field(default_factory=dict)
    idle_timeout: int = Field(default=-1, strict=True, ge=-1, le=4_294_967)


def validate_viewers(value):
    """Validate viewer paths, launcher arguments and extension keys without starting a service."""
    if not isinstance(value, dict) or any(not isinstance(key, str) or not key.isascii()
            or not key or not key[0].isalpha() or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_" for c in key) for key in value):
        raise ValueError("format names must be lowercase extensions without dots")
    result = TypeAdapter(dict[str, WebViewer | XpraViewer]).validate_python(value)
    for viewer in result.values():
        if isinstance(viewer, WebViewer):
            url = urlsplit(viewer.url)
            if (not viewer.url.startswith("/") or viewer.url.startswith("//") or url.netloc
                    or url.query or url.fragment or url.scheme or "\\" in viewer.url
                    or any(part in (".", "..") for part in url.path.split("/"))
                    or any(ord(char) < 33 for char in viewer.url)
                    or "%" in viewer.url or not viewer.url.endswith("/")
                    or url.path.rstrip("/") == "/wave"):
                raise ValueError("web url must be a same-origin viewer path without a query")
        elif viewer.idle_timeout == 0:
            raise ValueError("idle_timeout must be -1 or positive")
        elif any("\0" in item for item in [viewer.script, *viewer.args,
                                           *viewer.env.keys(), *viewer.env.values()]):
            raise ValueError("launch configuration must not contain NUL characters")
    return result


class XpraSettings(BaseModel):
    """Operator-owned Xpra defaults and optional user-facing launcher presets."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    executable: str = Field(default="xpra", min_length=1)
    max_sessions: int = Field(default=5, gt=0)
    terminal_command: list[str] = Field(default_factory=lambda: ["xterm", "-e"], min_length=1)
    html_dir: str | None = Field(default=None, min_length=1)
    startup_timeout: float = Field(default=20, gt=0, allow_inf_nan=False)
    shutdown_timeout: float = Field(default=5, gt=0, allow_inf_nan=False)
    presets: list[SessionPreset] = Field(default_factory=list)

    @field_validator("terminal_command", "executable", "html_dir")
    @classmethod
    def validate_command(cls, value):
        """Keep nulls and empty command arguments out of process invocations."""
        if value is not None and any(not item or "\0" in item for item in (value if isinstance(value, list) else [value])):
            raise ValueError("Provide a nonempty command argument without NUL characters")
        return value
