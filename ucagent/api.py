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
    'BlankBackend': ('ucagent.core.backends.blank', 'BlankBackend'),
    'Checker': ('ucagent.core.checkers.base', 'Checker'),
    'CommandRequirement': ('ucagent.core.plugins', 'CommandRequirement'),
    'CommandSpec': ('ucagent.runtime.control.commands', 'CommandSpec'),
    'Config': ('ucagent.util.config', 'Config'),
    'EmptyArgs': ('ucagent.core.tools.uctool', 'EmptyArgs'),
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
    'SandboxBackend': ('ucagent.core.execution.sandbox', 'SandboxBackend'),
    'SandboxExecutor': ('ucagent.core.execution.sandbox', 'SandboxExecutor'),
    'UCTool': ('ucagent.core.tools.uctool', 'UCTool'),
    'VerifyAgent': ('ucagent.core.agent.execution', 'VerifyAgent'),
    'WorkspacePreparation': ('ucagent.core.workspace.preparation', 'WorkspacePreparation'),
    'resolve_agent_config': ('ucagent.core.agent.settings', 'resolve_agent_config'),
    'explain_agent_config': ('ucagent.core.agent.settings', 'explain_agent_config'),
    'load_runtime_config': ('ucagent.util.config', 'load_runtime_config'),
    'get_sandbox_executor': ('ucagent.core.execution.sandbox', 'get_sandbox_executor'),
    'terminate_process': ('ucagent.core.execution.sandbox', 'terminate_process'),
    'register_sandbox_backend': ('ucagent.core.execution.sandbox', 'register_sandbox_backend'),
    'to_mcp_tool': ('ucagent.core.tools.uctool', 'to_mcp_tool'),
}

PUBLIC_API_NAMES = tuple(_EXPORTS)


def resolve(name: str):
    """Resolve a declared export, preserving implementation import failures."""
    module_name, attribute = _EXPORTS[name]
    return getattr(import_module(module_name), attribute)
