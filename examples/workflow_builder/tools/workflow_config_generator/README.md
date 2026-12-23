
# Workflow Config Generator

## 作用

该组件把结构化 config spec 转换为 UCAgent 运行配置。主构建的 specs 放在 `.workflow/config_specs/`，阶段引用、输出及 Checker 绑定由 `.workflow/workflow_spec.yaml` 提供。

## 原理

生成器先校验 `workflow`、`mission`、`mode` 和 `stages`，保证阶段名称唯一。`default`、`inc` 和 `eval` 的每个阶段 task 必须至少有 100 个有效中英文或数字字符；随后按阶段名从 workflow_spec 注入 `reference_files`、`output_files` 和 `checker`，拒绝显式冲突。输出使用 `applications: []`，将模式和指导文档路径放入 `template_overwrite.workflow_mode` 和 `template_overwrite.guide_docs`，默认保留同一输出中未被 spec 替换的工具与 GuideDoc 注册。

## Spec 关键字段

- `workflow`：工作流名称、版本和说明。
- `mission`：运行 Agent 的总体任务与 system prompt。
- `mode`：主配置使用 `default`，增量配置使用 `inc`，可选独立评估配置使用 `eval`。独立生成单阶段空配置时才使用 `empty`；Builder 交付只使用前三种。
- `stages`：最终执行阶段；每项可包含 `task`、`reference_files`、`output_files`、`checker`。
- `template_overwrite`：运行时附加变量。生成器固定写入 `INPUT_ROOT: input/{DUT}` 和 `OUTPUT_ROOT: {OUT}/{DUT}`。
- `model`：模型描述元数据；`common.agent.loop_settings`：Agent 循环策略。
- `guide_docs`：运行时提供给 Agent 的文档。
- `write_dirs`：工作区的允许写入目录，必须且只能包含 `{OUT}/{DUT}`。生成的 `un_write_dirs` 固定为 `[]`。

UCAgent 运行配置中的变量必须使用单层花括号，例如 `{DUT}`、`{OUT}`。生成器会拒绝
`{{DUT}}` 这类双层花括号以及未定义的 `{TARGET}`。阶段路径应使用
`input/{DUT}/...` 与 `{OUT}/{DUT}/...`，保证任务描述、文件声明和 checker 参数在运行时一致展开。
每个阶段声明的输出文件也必须位于 `{OUT}/{DUT}/`；工作流输入统一放在
`input/<DUT>/`，生成工作流必须自带 `input/example/`。
`reference_files` 只允许声明能被 `ReadTextFile` 读取的文本、YAML、JSON 或源码文件。
目录应在任务中通过 `PathList` 浏览，图片、PPTX、PDF 等二进制文件应通过业务工具或 checker 检查，
不能放进 `reference_files`。

## CLI

默认工作区的主配置 spec 已存在时，从仓库根目录执行：

```bash
python -m examples.workflow_builder.tools.workflow_config_generator.cli examples/workflow_builder/workspace/workflow \
  --spec .workflow/config_specs/main.yaml \
  --workflow-spec .workflow/workflow_spec.yaml \
  --output config.yaml
```

使用 `--replace-registrations` 可关闭对同一输出文件中既有配置的读取。阶段 Checker 注册仍以 workflow_spec 为准。

## UCAgent 工具

在上层 config 的 `ex_tools` 中加入：

```yaml
- examples.workflow_builder.tools.workflow_config_generator.uc_tools.WorkflowConfigGenerator
```

调用参数：`workflow_root`、`spec_path`、`output_path`、`preserve_registrations`、`workflow_spec_path`。

## 验证

生成后在子工作流根目录执行：

```bash
make check_config
make check_inc_config
make check
```

在 Workflow Builder 的完整流程中，运行验证由独立运行评估负责。
