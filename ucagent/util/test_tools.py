#coding=utf-8
"""Framework self-location helpers for the running ucagent installation."""

from pathlib import Path


def ucagent_lib_path():
    """Return the exact import root of the loaded package, regardless of ancestor names."""
    return str(Path(__file__).resolve().parents[2])
