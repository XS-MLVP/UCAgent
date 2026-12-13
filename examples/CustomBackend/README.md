
## 自定义 CLI 后端

为已安装的客户端编写一份 YAML，并在启动配置中注册。内置的 Codex、OpenCode、Claude、Copilot、Qwen 和 Kilo 配置位于 [`ucagent/core/backends/assets`](../../ucagent/core/backends/assets)。

```yaml
common:
  agent:
    backend:
      key_name: my_client
      my_client:
        clss: ucagent.core.backends.UCAgentCmdLineBackend
        args:
          client_config: /absolute/path/to/config_my_client.yaml
```

客户端 YAML 声明启动参数、MCP 配置和续接所需的事件映射。以下接口示例中的命令和事件名应替换为客户端实际支持的值。

```yaml
executable: my-client
argv: ["{{ executable }}", --config, "{{ session_dir }}/client.json"]
new_args: [run, --json]
resume_args: [run, --json, --session, "{{ session_id }}"]
files:
  client.json: |-
    {"mcpServers": { {{ server_name | tojson }}: {
      "url": {{ mcp_url | tojson }},
      "headers": {"Authorization": {{ ("Bearer " ~ mcp_token) | tojson }}}
    }}}
output:
  format: jsonl
  events:
    - {match: {type: started}, session: session_id}
    - {match: {type: message}, text: text}
    - {match: {type: finished}, done: true}
```

UCAgent 将文件渲染到私有会话目录，并经标准输入发送提示词。使用会话返回的 ID 构造续接命令。并行运行前，验证客户端按各会话的 MCP 配置启用正确的工具，并关闭会话范围外的原生工具。

把注册配置合并到任务 YAML，再用 `--config <任务配置文件> --backend my_client` 启动。也可以用 `multi.sub.roles.<role>.agent.backend.key_name` 为指定 Sub 角色设置后端。
