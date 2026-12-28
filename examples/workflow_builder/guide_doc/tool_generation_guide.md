
# 工具生成规范

## 工具 Spec 格式

按需求清单为每个业务工具编写 `.workflow/tool_specs/<tool_name>.yaml`。工具是普通 Python 类，提供 `name`、`description`、`input_schema`、`output_schema`、接收 `root_dir` 的构造函数和 `entry.method` 指定的入口。`entry.file` 位于 `tools/`，文件名与 `name` 一致。`inputs` 的每项写明类型、是否必需和用法；Python 实现应验证类型、必需值和业务约束。路径参数一律相对子工作流根目录，在解析符号链接后仍须位于允许的范围内。

入口返回 `ok: bool`、`data: dict`、`errors: list`、`warnings: list`、`meta: dict`。成功时返回可复核的业务数据，失败时 `ok` 为 `false`，`errors` 给出 `code` 和 `message`，说明具体输入或失败位置。

下例是完整的 `.workflow/tool_specs/json_result_collector.yaml`，按给定顺序汇总两份 JSON 对象；任一源文件读取失败时不写新结果。

```yaml
name: json_result_collector
description: 按输入顺序读取 JSON 对象，写出含来源路径和内容的汇总文件。
entry:
  file: tools/json_result_collector.py
  class_name: JsonResultCollector
  method: run
inputs:
  - name: paths
    type: string
    required: true
    description: 以逗号分隔的 JSON 文件路径，各路径相对于子工作流根目录。
  - name: output_path
    type: path
    required: true
    description: 位于 output/ 下的汇总 JSON 路径，不得与任一输入相同。
outputs:
  type: dict
  required_keys: [ok, data, errors, warnings, meta]
  data_required_keys: [collected_count, output_path]
tests:
  - name: basic_test
    input:
      paths: ".workflow/tool_tests/cases/json_result_collector/a.json,.workflow/tool_tests/cases/json_result_collector/b.json"
      output_path: output/tool_tests/collected_results.json
    expected:
      ok: true
      data_required_keys: [collected_count, output_path]
  - name: missing_input
    input:
      paths: .workflow/tool_tests/cases/json_result_collector/missing.json
      output_path: output/tool_tests/missing_input_result.json
    expected:
      ok: false
```

在 `.workflow/tool_tests/cases/json_result_collector/` 中创建 `a.json`，内容为 `{"id": "a", "count": 3}`；`b.json` 内容为 `{"id": "b", "count": 1}`。`missing.json` 应不存在。正例须返回 `collected_count: 2`，输出文件中应按 `a`、`b` 的顺序保留各自路径和原对象；负例须报出缺失路径且不创建新输出。

## 手写业务工具完整示例

将如下实现保存为 `tools/json_result_collector.py`，与上述 spec 一起交付：

```python
"""Collect JSON object files into one workflow-local report."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory


class JsonResultCollector:
    """Write ordered JSON input records and their source paths to a report."""

    name = "json_result_collector"
    description = "按输入顺序读取 JSON 对象，写出含来源路径和内容的汇总文件。"
    input_schema = {
        "paths": {"type": "string", "required": True, "description": "以逗号分隔的输入路径。"},
        "output_path": {"type": "path", "required": True, "description": "output/ 下的汇总文件。"},
    }
    output_schema = {
        "type": "dict",
        "required_keys": ["ok", "data", "errors", "warnings", "meta"],
        "data_required_keys": ["collected_count", "output_path"],
    }

    def __init__(self, root_dir="."):
        """Resolve paths relative to the generated workflow."""
        self.root = Path(root_dir).resolve()

    def _resolve(self, value):
        """Accept only nonempty paths whose resolved target stays under the root."""
        if not isinstance(value, str) or not value.strip():
            raise ValueError("A nonempty relative file path is required.")
        relative = Path(value)
        resolved = (self.root / relative).resolve()
        if relative.is_absolute() or ".." in relative.parts or not resolved.is_relative_to(self.root):
            raise ValueError(f"Path outside workflow: {value}")
        return resolved

    def run(self, paths, output_path):
        """Read all sources, then replace the report only after successful collection."""
        result = {"ok": False, "data": {}, "errors": [], "warnings": [], "meta": {}}
        current_path = output_path
        try:
            destination = self._resolve(output_path)
            if self.root / "output" not in destination.parents:
                raise ValueError("The report must be under output/.")
            if not isinstance(paths, str) or not paths.strip():
                raise ValueError("Pass a nonempty comma-separated list of input paths.")

            records = []
            for current_path in paths.split(","):
                current_path = current_path.strip()
                source = self._resolve(current_path)
                if source == destination:
                    raise ValueError("An input path also names the report.")
                value = json.loads(source.read_text(encoding="utf-8"))
                if not isinstance(value, dict):
                    raise ValueError("Each source must contain a JSON object.")
                records.append({"source": current_path, "value": value})

            current_path = output_path
            destination.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=destination.parent) as temporary:
                staged = Path(temporary) / "report.json"
                staged.write_text(json.dumps({"items": records}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                staged.replace(destination)
        except (OSError, RuntimeError, ValueError) as exc:
            result["errors"].append({"code": "COLLECT-FAILED", "message": f"{current_path}: {exc}"})
            return result

        result["ok"] = True
        result["data"] = {"collected_count": len(records), "output_path": destination.relative_to(self.root).as_posix()}
        return result
```

## 两种生成模式

### `base`：生成已实现的基础工具

Stage 03 生成固定基础设施 `run_command_tool`；它不计入清单的业务 `required_tools`。其他现成工具 `read_text_file_tool`、`write_text_file_tool` 仅在业务确实需要时才加入子工作流。`base` 模式必须显式传入工具列表：

```text
WorkflowToolGenerator(workflow_root='{TEST_WORKFLOW_ROOT}', mode='base', tools=['run_command_tool'], existing_policy='create_only', update_config=true)
```

`run_command_tool` 只接受批准的检查命令和根级 `tmp/` 中单个 `.py` 或 `.sh` 脚本。`cwd` 相对该子工作流，`timeout` 默认 30 秒、上限 120 秒。内联解释器、额外解释器参数、Shell 拼接和越界路径会被拒绝；批处理仅用于已审查的独立验证。外层 Builder 执行生成工作流的检查，应调用 `WorkflowCommandRunner`，其目标列表和超时与子工具分开。

### `from_spec`：生成业务工具的骨架

```text
WorkflowToolGenerator(workflow_root='{TEST_WORKFLOW_ROOT}', mode='from_spec', spec_paths=['.workflow/tool_specs/json_result_collector.yaml'], existing_policy='create_only', update_config=true)
```

生成的源码只提供 I/O 和默认字段，不能当作业务实现。核对生成结果并完成真实计算与失败处理。追加测试时仍用 `create_only`：它保留已有源码和既有测试，允许追加新用例。只有未修改的生成骨架可以用 `refresh_scaffold` 更新。若本轮有多份工具规格要注册，串行更新共享的 `config.yaml`。

## 配置注册

与上述规格对应的根配置条目如下，由生成器更新。保持 `tools` 为 mapping：

```yaml
tools:
  GeneratedTools:
    - name: json_result_collector
      spec: .workflow/tool_specs/json_result_collector.yaml
      file: tools/json_result_collector.py
      enabled: true
```

保留通用 `tools/mcp_adapters.py` 和 Makefile 的动态注册入口；不为各工具手写 transport 包装。`make test_mcp` 根据 `.workflow/tool_specs/*.yaml` 发现和调用工具，阶段集成 Checker 至少要求每个已启用 `GeneratedTools` 有证据。保持交付 spec、实际实现和注册相符。

## 验证和日志

| 命令 | 验证 | 证据位置（相对子工作流） |
|---|---|---|
| `make check_tool_specs` | YAML、入口和返回契约，保留已冻结测试 | `.workflow/logs/tool_spec_check.log` |
| `make check_tools` | 实现可导入，入口和 schema 可用 | `.workflow/logs/tool_static_check.log` |
| `make test_tools` | 直接执行规格中的正反测试 | `.workflow/logs/tool_direct_run.log` |
| `make test_mcp` | 无 TUI 的本地 MCP 测试，发现工具并为每个 spec 运行一个正例 | `output/mcp_test_result.log`、`.workflow/logs/tool_mcp_run.log` |
| `make check` | 配置、布局、文档、工具、Checker 和安装检查 | 各检查目标的实际回执 |

在外层 Builder 中，每条 Make 命令通过 `WorkflowCommandRunner` 指定 `{TEST_WORKFLOW_ROOT}`。直接测试确认预期 `ok`、返回结构和已声明的 `data_required_keys`；须另从真实结果核对计算值和落盘内容。正例的输入用持久夹具，生成的测试结果用 `output/tool_tests/`。单独复核不支持的参数、缺件、目录形状和关键边界；在 smoke 阶段追加 `edge_case_test` 时保留原测试不变。

使用外层 `ReadTextFile`、`PathList` 或 `GetFileInfo` 时，路径前缀为 `{TEST_WORKFLOW_ROOT}/`。目录输入的 fixture 可在 `smoke_tool_selection.yaml` 中声明为含真实文件的目录；具体工具参数仍按其 spec 填写。
