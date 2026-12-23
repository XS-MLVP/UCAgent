
# Workflow GuideDoc Generator

## 作用

该组件把 `.workflow/guidedoc_specs/*.yaml` 转换为 Agent 使用的 `guide_doc/*.md`
或用户使用的 `docs/*.md`。开启注册时，先在 `config.yaml` 中确认 `template_overwrite.guide_docs`
是路径列表（初始可为 `[]`），每项为非空字符串。生成器只追加尚未登记的 `guide_doc` 路径，
不注册 `user_doc`。若报 `GUIDEDOC-GEN-CONFIG-001`，修正列表后再生成。

## 原理

每份 spec 声明 `document_type`、文档标题、输出路径和有序章节。未声明
`document_type` 时默认为 `guide_doc`。技术类 GuideDoc 可以设置
`operation_contract: false`；面向用户的 `user_doc` 输出到 `docs/`。

## Spec 示例

```yaml
document_type: guide_doc
operation_contract: true
title: "文档处理操作指南"
output: "guide_doc/operation.md"
sections:
  - id: purpose
    heading: "目的"
    content: "统计输入文档的段落，生成结果报告。"
  - id: inputs
    heading: "输入"
    content: "输入文件为 input/<TARGET>/document.txt，示例见 input/example/。"
  - id: outputs
    heading: "输出"
    content: "结果写入 output/<TARGET>/report.md。"
  - id: usage
    heading: "使用方法"
    content: |
      TARGET 对应 input/<TARGET>/ 下的目标目录。使用 input/example/ 中的示例：
      先执行 `make check_example`，再执行 `make run TARGET=example`，结果写入 `output/example/`。
  - id: execution
    heading: "执行步骤"
    content: "读取目标的 document.txt，统计段落并生成报告。"
  - id: checks
    heading: "检查"
    content: "确认报告中的段落数与输入文档一致。"
  - id: failure_recovery
    heading: "失败恢复"
    content: "若输入校验失败，检查目标名与 document.txt 路径，再重试。"
```

## CLI

将上例保存为候选工作流的 `.workflow/guidedoc_specs/operation.yaml` 后，从仓库根目录执行：

```bash
python -m examples.workflow_builder.tools.workflow_guidedoc_generator.cli examples/workflow_builder/workspace/workflow \
  --from-spec .workflow/guidedoc_specs/operation.yaml
```

可重复传入 `--from-spec` 生成多份文档。使用 `--no-update-config` 可只生成文件而不注册。

## UCAgent 工具

在上层 config 的 `ex_tools` 中加入：

```yaml
- examples.workflow_builder.tools.workflow_guidedoc_generator.uc_tools.WorkflowGuideDocGenerator
```

## 内容设计建议

每份 GuideDoc 必须完整包含语义 ID `purpose`、`inputs`、`outputs`、`usage`、`execution`、
`checks` 和 `failure_recovery`，且每节内容非空；在 `id` 中显式填写语义 ID，在 `heading`
中填写展示标题。操作类 GuideDoc 的 `usage` 必须给出可直接执行
的命令、目标选择方式、输入位置和输出位置。不要只复述功能名称；应让首次接触该
工作流的人和下层 Agent 都能据此完成任务、验证结果并定位失败。

操作契约启用时，`inputs` 必须说明 `input/<TARGET>/` 和
`input/example/`，`Outputs` 必须说明 `output/`，`Usage` 必须同时说明 `TARGET`、
上述目录、`make check_example` 和 `make run`。

## 验证

生成后运行 `make check_docs`，检查产物和章节；如果开启注册，确认 GuideDoc 路径出现在 `config.yaml` 的 `template_overwrite.guide_docs` 中。

固定用户文档还必须满足格式契约：README 提供文档地图和快速入口，快速启动提供
`make configure`、`make check`、`make run`，输入输出文档覆盖
`input/<TARGET>/`、`output/<TARGET>/` 和 `runtime_contract.required_input` 声明的每项输入，步骤文档覆盖阶段、工具和
Checker，工具与 Checker 开发文档包含真实源码、关键代码分析和测试说明。生成器检查固定关键词和正文长度，
生成后 `make check_docs` 核对实际 Markdown、必需输入和 Makefile 的文件与目录检查。只有契约声明的路径才是必需项。
