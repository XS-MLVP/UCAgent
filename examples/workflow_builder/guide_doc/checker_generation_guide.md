
# Checker 生成规范

## 主构建：在中心规范定义 Checker

Stage 01 在 `{BUILD_CONFIG}` 的 `workflow_spec.checkers` 中为每个业务 Checker 声明 `name`、`description`、`entry`、`source`、`fixtures` 和 `tests`；在 `workflow_spec.stages[].checker` 中按名称绑定并传入阶段参数。完整中心定义和绑定见 `guide_doc/workflow_build_yaml_guide.md` 的「workflow_spec 完整规划」。Stage 02 用 `WorkflowBuilder` 生成源码、spec 和夹具。

- 源码从 `ucagent` 导入 `Checker`；构造函数先调用 `super().__init__()`。UCAgent 从阶段配置构造 Checker 时会传入已解析的 `cfg`，无需在 `args` 中声明。构造函数应接收 `cfg`（也可通过 `**kwargs` 接收）；若检查不依赖配置，可用 `cfg=None`，使直接测试仍可只传业务参数。`do_check()` 的第一条语句必须是非空 docstring，说明实际检查对象和目标。
- `do_check()` 用当前工作区和本次结果判定，返回 `(passed, result)`。失败时指出具体文件或字段，并返回 `error_code`、`error` 和 `next_action`。业务 Checker 应核对需求语义和来源，且必须有独立的通过与失败夹具。
- 每个测试写 `name`、构造参数 `args` 和布尔值 `expected_pass`。夹具放在 `.workflow/checker_tests/cases/<CheckerName>/`；如果要验证缺文件，失败用例引用的路径应保持不存在。

## 独立维护：完整 Checker Spec 示例

在已生成工作流里新增或修复某个 Checker 时，规格放在 `.workflow/checker_specs/<CheckerName>.yaml`。下面是 `.workflow/checker_specs/CoverageResultChecker.yaml` 的完整内容；前提是主配置中已经有 `verify_coverage` 阶段，该阶段由实际生产者生成 `{OUT}/{DUT}/coverage.json`。阶段注册参数指向运行产物，测试参数指向各自的夹具。

```yaml
name: CoverageResultChecker
description: 验证需求覆盖报告中的总数和已覆盖数，拒绝未覆盖齐全的报告。
entry:
  file: checkers/coverage_result_checker.py
  class_name: CoverageResultChecker
  method: do_check
source: |
  """Check the counts in a generated requirement coverage report."""

  import json
  from pathlib import Path

  from ucagent import Checker


  class CoverageResultChecker(Checker):
      """Require a nonempty coverage report with all requirements covered."""

      def __init__(self, path: str, cfg=None):
          """Store the report path and accept the configuration supplied by the stage."""
          super().__init__()
          self.path = path

      def do_check(self, is_complete=False, **kwargs):
          """Confirm the reported covered count equals the positive total."""
          root = Path(self.workspace or ".").resolve()
          relative = Path(self.path)
          target = (root / relative).resolve()
          diagnostic = {"path": self.path}
          if relative.is_absolute() or ".." in relative.parts or not target.is_relative_to(root):
              return False, {
                  **diagnostic,
                  "error_code": "COVERAGE-PATH",
                  "error": "The report path leaves the workspace.",
                  "next_action": "Bind the Checker to the workspace-relative coverage report.",
              }
          try:
              report = json.loads(target.read_text(encoding="utf-8"))
          except (OSError, ValueError):
              return False, {
                  **diagnostic,
                  "error_code": "COVERAGE-READ",
                  "error": "The coverage report cannot be read as JSON.",
                  "next_action": "Regenerate coverage.json from the current requirements and run Check.",
              }
          total = report.get("total") if isinstance(report, dict) else None
          covered = report.get("covered") if isinstance(report, dict) else None
          if type(total) is int and total > 0 and type(covered) is int and covered == total:
              return True, {"path": self.path, "covered": covered, "total": total}
          return False, {
              **diagnostic,
              "error_code": "COVERAGE-INCOMPLETE",
              "error": "The covered count must equal the positive requirement total.",
              "next_action": "Resolve uncovered requirements and regenerate coverage.json.",
          }
fixtures:
  - path: .workflow/checker_tests/cases/CoverageResultChecker/complete.json
    content: '{"total": 2, "covered": 2}'
  - path: .workflow/checker_tests/cases/CoverageResultChecker/incomplete.json
    content: '{"total": 2, "covered": 1}'
tests:
  - name: complete_coverage
    args: {path: .workflow/checker_tests/cases/CoverageResultChecker/complete.json}
    expected_pass: true
  - name: incomplete_coverage
    args: {path: .workflow/checker_tests/cases/CoverageResultChecker/incomplete.json}
    expected_pass: false
register:
  stage: verify_coverage
  args:
    path: "{OUT}/{DUT}/coverage.json"
```

外层 `inc.yaml` 有 `WorkflowCheckerGenerator`。只有批准范围包含源码、夹具和注册时才更新相应文件；增量候选及部署遵循 `guide_doc/incremental_execution.md`。`register.args` 是运行阶段实例的参数，`tests[].args` 是各测试实例的参数。生成器默认保留现有源码，也可用 `update_config=false` 只生成源码与夹具。

## 独立维护：声明式规则

对于不需自写源码的独立维护，可以用 `rules` 替代 `source`。仍须提供 `entry`、阶段绑定和正反测试。使用 `auto_tests: true` 会生成文件夹具（适用时），并把带 `name`、`args` 和 `expected_pass` 的测试写回 `tests`；不会改动 `register.args`。

| `rules.type` | 规则参数 | 自动测试 |
|---|---|---|
| `json_required_keys` | `required_keys` 非空列表 | 字段齐全；缺少最后一项 |
| `json_numeric_range` | `field`、`minimum`、`maximum` | 取最小值；取最大值加一 |
| `file_exists` | 无 | 存在的 `present.txt`；不存在的 `missing.txt` |
| `command_exit_code` | `allowed_commands` 非空；预期退出码默认为 `0` | 自动用例以首个命令作为 Python 解释器，分别返回 `0` 和 `1`。其他命令应写显式测试，不接受来自业务输入的命令 |

## 运行验证

1. `make check_checker_specs`：核对 spec 和声明的测试结构。
2. `make check_checkers`：核对源码可导入、能用绑定参数构造、方法有 docstring。
3. `make test_checkers`：用 `tests[].args` 运行正反测试。检查负例因预期业务条件失败；不能用导入异常、无关字段或不匹配的夹具制造通过。
4. 用生产者本次生成的实际文件走对应业务阶段的 `Check`；用 `make check` 复核生成工作流的整组直接检查。骨架的 `make smoke` 只走启动和文档读取阶段。

在主构建阶段，用 `WorkflowCommandRunner` 逐个运行允许的 Make 目标并记录结果，再追加规划和调用 `Check`。若提示 `No description provided for this checker`，为报错类的 `do_check()` 第一条语句补充实际检查的 docstring，再运行静态和直接测试。
