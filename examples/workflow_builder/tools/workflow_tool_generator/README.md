
# Workflow Tool Generator

## 作用

该组件从结构化 tool spec 生成普通 Python 工具，并将工具记录注册到工作流 `config.yaml`。工具采用统一返回结构，便于直接测试和 MCP adapter 包装。

## 两种模式

- `base`：生成选定的内置工具。Builder 固定生成 `run_command_tool`，读写文本工具按需求选择。
- `from_spec`：根据 `.workflow/tool_specs/*.yaml` 生成业务工具骨架和注册，随后补齐实际业务逻辑。

## Tool Spec

spec 声明工具名称、入口文件、类名、方法、输入、输出以及测试。输出必须包含：

```text
ok, data, errors, warnings, meta
```

测试声明 `name`、`input` 和 `expected`。Direct runner 检查返回结构和 `expected.ok`，可用
`expected.data_required_keys` 检查成功返回包含的字段；业务字段值和落盘内容还需用实际产物或专项测试核对。

## CLI

下面以默认工作区为例，从仓库根目录执行；`--from-spec` 的文件取自[工具规格示例](../../guide_doc/tool_generation_guide.md)：

```bash
python -m examples.workflow_builder.tools.workflow_tool_generator.cli examples/workflow_builder/workspace/workflow --tool run_command_tool
python -m examples.workflow_builder.tools.workflow_tool_generator.cli examples/workflow_builder/workspace/workflow \
  --from-spec .workflow/tool_specs/json_result_collector.yaml \
  --existing-policy create_only
```

`create_only` 是默认策略，保留全部已有源码。`refresh_scaffold` 仅更新生成状态中摘要
匹配的未修改骨架；`force_replace` 会显式覆盖已有文件，只能在确认无需保留人工实现时
使用。

生成状态保存在 `.workflow/tool_generation_state.yaml`。它同时冻结已经登记的测试用例；
后续允许追加新测试，但删除或改写既有测试会被拒绝。

## UCAgent 工具

```yaml
ex_tools:
  - examples.workflow_builder.tools.workflow_tool_generator.uc_tools.WorkflowToolGenerator
```

## 验证闭环

在生成工作流根目录运行：

```bash
make check_tool_specs
make check_tools
make test_tools
make test_mcp
make check
```

`test_tools` 直接调用 Python 类；`test_mcp` 启动子 UCAgent 并通过 MCP 调用工具。两者都必须通过。
