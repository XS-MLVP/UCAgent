"""Parse the workspace preparation command used by Make and operators."""
from argparse import ArgumentTypeError
import json


def _json_object(value):
    """Parse a JSON object for the workflow's preparation options."""
    try:
        options = json.loads(value)
    except ValueError as exc:
        raise ArgumentTypeError("must be a JSON object") from exc
    if not isinstance(options, dict):
        raise ArgumentTypeError("must be a JSON object")
    return options


def _positive_int(value):
    """Require a positive integer timeout in seconds."""
    try:
        result = int(value)
    except ValueError as exc:
        raise ArgumentTypeError("must be a positive integer") from exc
    if result < 1:
        raise ArgumentTypeError("must be a positive integer")
    return result


def add_preparation_arguments(parser):
    """Configure validation for the workspace preparation subcommand."""
    parser.add_argument("--app", dest="application", required=True, help="Application ID or local project path")
    parser.add_argument("--workflow", help="Workflow name or app-ID:workflow-name (defaults to the application's default)")
    parser.add_argument("--source", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--dut", required=True)
    parser.add_argument("--options", type=_json_object, default={})
    parser.add_argument("--timeout", type=_positive_int, default=900)
