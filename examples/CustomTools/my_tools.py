#coding=utf-8
"""Custom tools for UCAgent."""

from pydantic import BaseModel
from ucagent import EmptyArgs, UCTool


class MyCustomTool(UCTool):
    """A custom tool that performs a specific task."""
    name: str = "MyCustomTool"
    description: str = "This tool performs a custom operation defined by the user."
    args_schema: type[BaseModel] = EmptyArgs

    def _run(self, run_manager=None) -> str:
        """Return a sample result for a call with no arguments."""
        return "MyCustomTool has been executed successfully."
