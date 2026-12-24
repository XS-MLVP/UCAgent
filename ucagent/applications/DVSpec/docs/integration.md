
# DVSpec · UCAgent 插件与 Python API

[DVSpec 规范总览](../README.md)介绍五个分册、标签和示例。本文面向需要在 UCAgent 中查阅规范或在其他工具中复用参考实现的开发者。

## 职责边界

DVSpec 定义文档和模型的含义，并提供一套可复用的 Python 实现。它不读取项目源码，也不判断某段 RTL 是否实现了某条规格。

| 维护位置 | 职责 |
| --- | --- |
| DVSpec | [设计模板](../src/dvspec/spec/Design/design_document_zh.md)、[验证计划模板](../src/dvspec/spec/Verification/verification_plan_zh.md)、YAML 读写、模型与引用校验、追溯查询、文档渲染、[通用知识库](../src/dvspec/spec/Extensions/README.md#catalog) |
| RTL2Spec | 从本次 RTL 和规格中提取事实，把通用候选落实到真实端口和操作，核对证据，撰写图文设计并发布评审包 |
| ToffeeUT | 使用交付的文档和 DUT 包开展单元验证，按自身规则验收执行结果 |

例如，`BEH-CLEAR.zero` 是否存在、对应场景是否已评审，由 DVSpec 检查。当前模块的复位是否真的优先于写入，需要 RTL2Spec 回查源码。二者都不代表复位测试已经通过。

## 在 UCAgent 中使用

`dvspec` 是随 UCAgent 安装的普通插件，应用任务默认启用。它不提供工作流，不替换默认应用，不向工作区复制文件，也不生成或签核测试结果。

```bash
ucagent --plugin-help dvspec
ucagent --validate-plugin dvspec
```

在开放 `ReadDVSpec` 的任务中，默认读取[规范总览](../README.md)（`document: handbook`）。`document` 也可指定五个分册名、`schema`、`design_template`、`plan_template`、`example_rtl`、`example_model`、`example_design`、`example_plan` 或 `example_trace`。返回的 `path` 相对于 DVSpec 根目录。`start` 从 1 开始，`count` 默认为 40、最多 100。用返回的 `next_start` 继续，值为 `null` 时已读完。

显式插件列表会替换默认列表。设置 `plugin.selectors: []` 可关闭查阅工具，纯框架模式也不会自动启用它。这不影响应用调用随框架安装的公共库，不会跳过模型校验。

## 在其他应用中复用

已安装 UCAgent 时，先通过插件加载器定位 `dvspec` 包。单独使用源码时，将 `DVSpec/src` 加入 `PYTHONPATH`，安装 PyYAML 和 Pydantic 2，即可省略示例中的前两条语句。

```python
from ucagent.core.plugins import load_plugin
load_plugin("dvspec", check_dependencies=False)

from dvspec import SPEC
from dvspec.verification_model import parse_model
from dvspec.model_views import render_views

raw = (SPEC / "Model/example/GenericBlock_model.yaml").read_text(encoding="utf-8")
model = parse_model(raw)
print(model.targets_by_ref()["BEH-CLEAR.zero"])
views = render_views(model, raw, preview=False)
print(views["GenericBlock_verification_plan_zh.md"])
```

`draft_model()` 用模块身份和端口生成待补全的记录，`dvspec.model_yaml.dump_model()` 将其序列化。草稿不能通过 `parse_model()` 的完整性检查。`model.obligations()` 逐项返回目标和关联；`targets_by_ref()` 反查哪些目标涉及给定行为、检查、场景或分档，不能据此统计实际命中次数。

`render_views()` 返回文件名到 Markdown 的映射，不写磁盘。默认还生成简版设计预览；若另行撰写设计正文，传 `preview=False`，仅生成计划和索引，并在正文保留对应的行为锚点。原始 YAML 决定行号链接与模型摘要，必须和解析出的模型一致。

`dvspec.model_views.design_scaffold(module, config)` 生成可编辑的图文设计骨架，自动链接同目录的验证计划。`dvspec.knowledge.lookup(None)` 列出知识库目录；将 `None` 换成 `"back_to_back"` 可查询连续操作的候选行为和适用条件。

## 离线分发规范

只需阅读规范时，保留 `DVSpec/README.md`、`DVSpec/docs/integration.md` 和 `DVSpec/src/dvspec/spec/` 的相对位置一起分发。文档、模板和示例可以离线查阅，无需安装 UCAgent。这个文档包不含 Python 实现。
