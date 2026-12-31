"""Declared, lazy root API for framework users and plugin authors.

Framework implementations import their owning modules directly. Specialized
plugin interfaces are documented in the plugin development guide.
"""

from importlib import import_module


_EXPORTS = {
    'AgentBackendBase': ('ucagent.core.backends.base', 'AgentBackendBase'),
    'Argument': ('ucagent.runtime.control.commands', 'Argument'),
    'BaseReadWrite': ('ucagent.core.tools.fileops', 'BaseReadWrite'),
    'BatchTask': ('ucagent.core.checkers.base', 'BatchTask'),
    'Checker': ('ucagent.core.checkers.base', 'Checker'),
    'CommandRequirement': ('ucagent.core.plugins', 'CommandRequirement'),
    'CommandSpec': ('ucagent.runtime.control.commands', 'CommandSpec'),
    'Config': ('ucagent.util.config', 'Config'),
    'EmptyArgs': ('ucagent.core.tools.uctool', 'EmptyArgs'),
    'ExecutionRequest': ('ucagent.core.process', 'ExecutionRequest'),
    'ExecutionResult': ('ucagent.core.process', 'ExecutionResult'),
    'LocalExecutor': ('ucagent.core.process', 'LocalExecutor'),
    'ManagerTool': ('ucagent.core.stage.vmanager', 'ManagerTool'),
    'OperationCancelled': ('ucagent.runtime.operations', 'OperationCancelled'),
    'OperationFailure': ('ucagent.runtime.operations', 'OperationFailure'),
    'PLUGIN_API_VERSION': ('ucagent.core.plugins', 'PLUGIN_API_VERSION'),
    'Plugin': ('ucagent.core.plugins', 'Plugin'),
    'PluginContext': ('ucagent.core.plugins', 'PluginContext'),
    'PluginError': ('ucagent.core.plugins', 'PluginError'),
    'PluginLaunchContext': ('ucagent.core.plugins', 'PluginLaunchContext'),
    'PluginLaunchHooks': ('ucagent.core.plugins', 'PluginLaunchHooks'),
    'PluginWorkflow': ('ucagent.core.plugins', 'PluginWorkflow'),
    'PreparationOptions': ('ucagent.core.workspace.preparation', 'PreparationOptions'),
    'ProcessDispatcher': ('ucagent.core.process', 'ProcessDispatcher'),
    'ProcessExecutor': ('ucagent.core.process', 'ProcessExecutor'),
    'UCTool': ('ucagent.core.tools.uctool', 'UCTool'),
    'VerifyAgent': ('ucagent.core.agent.execution', 'VerifyAgent'),
    'WorkspacePreparation': ('ucagent.core.workspace.preparation', 'WorkspacePreparation'),
    'resolve_agent_config': ('ucagent.core.agent.settings', 'resolve_agent_config'),
    'explain_agent_config': ('ucagent.core.agent.settings', 'explain_agent_config'),
    'prepare_new_task': ('ucagent.runtime.task_workspaces', 'prepare_new_task'),
    'read_workspace_identity': ('ucagent.util.workspace_identity', 'read_workspace_identity'),
    'stop_task_execution': ('ucagent.launcher.management', 'stop_task_execution'),
    'task_directory': ('ucagent.util.workspace_identity', 'task_directory'),
    'runtime_progress_path': ('ucagent.util.progress', 'runtime_progress_path'),
    'load_runtime_config': ('ucagent.util.config', 'load_runtime_config'),
    'to_mcp_tool': ('ucagent.core.tools.uctool', 'to_mcp_tool'),
}

PUBLIC_API_NAMES = tuple(_EXPORTS)


def resolve(name: str):
    """Resolve a declared export, preserving implementation import failures."""
    module_name, attribute = _EXPORTS[name]
    return getattr(import_module(module_name), attribute)
