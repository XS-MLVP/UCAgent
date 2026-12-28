
# Workflow Checker Generator

## 作用

该组件从 Checker spec 生成 UCAgent `Checker` 子类和测试 fixture，也可在独立维护场景更新 config 注册。WorkflowBuilder 初次构建时使用 `workflow_spec.checkers` 的中心定义调用本组件，直接交付全部业务 Checker。

## 内联源码

spec 可包含完整受信任 Python `source`。生成器会执行 AST 校验：入口类名必须匹配
`entry.class_name` 并继承从 `ucagent` 导入的 `Checker`，`entry.method` 使用带有方法级 docstring 的 `do_check`。
内联源码模式必须提供非空 `fixtures`，路径位于
`.workflow/checker_tests/cases/<CheckerName>/`，并在 `tests` 中至少声明一个 PASS
与一个 FAIL。每个测试包含 `name`、构造参数 `args` 和布尔值 `expected_pass`。

## 支持的规则

独立维护时也可以用 `rules.type` 选择以下声明式规则：

- `json_required_keys`：JSON 包含必需字段。
- `json_numeric_range`：JSON 数值字段位于闭区间。
- `file_exists`：工作流相对路径文件存在。
- `command_exit_code`：allowlist 命令返回预期退出码。

## 自动测试

设置：

```yaml
auto_tests: true
```

声明式规格可用 `auto_tests: true` 生成正反用例；需要文件的规则会在
`.workflow/checker_tests/cases/<checker_name>/` 写入 fixture。测试参数写回 `tests[].args`，阶段绑定仍使用 `register.args`。内联源码使用显式 fixture 和测试。

## CLI

将[完整 Checker spec 示例](../../guide_doc/checker_generation_guide.md)保存到默认工作区的候选后，从仓库根目录执行：

```bash
python -m examples.workflow_builder.tools.workflow_checker_generator.cli examples/workflow_builder/workspace/workflow \
  --from-spec .workflow/checker_specs/CoverageResultChecker.yaml
```

## UCAgent 工具

```yaml
ex_tools:
  - examples.workflow_builder.tools.workflow_checker_generator.uc_tools.WorkflowCheckerGenerator
```

本例的 `inc.yaml` 注册了这个工具。主构建通过 `WorkflowBuilder` 生成中心规范中的 Checker。

## 验证闭环

在生成工作流根目录运行：

```bash
make check_checker_specs
make check_checkers
make test_checkers
make check
```

前三项验证 spec、代码和正反行为。Checker 的实际阶段绑定由 `.workflow/workflow_spec.yaml` 和相应运行配置核对；骨架的 `make smoke` 只验证文档读取阶段，不会执行业务 Checker。
