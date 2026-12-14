
# 配置文件生成规范

## 概述

`WorkflowConfigGenerator` 将 `.workflow/config_specs/` 下的规格转换为 UCAgent 运行配置。业务阶段的 `reference_files`、`output_files` 和 Checker 绑定由 `.workflow/workflow_spec.yaml` 提供；config spec 描述详细 task 和运行参数。

## Config Spec 格式

每份 config spec 必须声明 `workflow`、`mode`、`mission` 和 `stages`。最小结构如下，可提交的实例见 `guide_doc/config_generation_guide.md` 的「完整 Config Spec 示例」：

```yaml
workflow:              # 工作流基本信息
  name: my_workflow
  version: "0.1.0"
  description: "工作流描述"
mode: default          # 主配置用 default；增量配置用 inc

mission:               # Agent 任务定义
  name: "任务名称"
  prompt:
    system: "system prompt 内容"
    tips:
      allways: []
      random: []

stages:                # 阶段列表
  - name: stage_name
    desc: "阶段描述"
    task:
      - "在这里描述输入、工具、产物和失败处理，至少 100 个有效字符。"
```

生成 `default`、`inc` 和可选 `eval` 配置时，生成器按阶段名从 `.workflow/workflow_spec.yaml` 注入
`reference_files`、`output_files` 和 `checker`。config spec 可以省略这三个字段；
若显式写出，则必须与权威规划完全一致，否则返回 `CONFIG-GEN-SPEC-018`。

## 关键约束

### 变量占位符

UCAgent 运行时变量必须使用**单层花括号**：

```yaml
INPUT_ROOT: input/{DUT}
```

双层花括号（如 `input/{{DUT}}`）会被生成器拒绝。

### write_dirs 必须为 ["{OUT}/{DUT}"]

所有阶段产出的文件必须收敛到当前运行目标目录下：

```yaml
write_dirs:
  - '{OUT}/{DUT}'
```

生成器会拒绝任何其他值。

### 使用子工作流自己的运行时路径

config spec 的路径相对于生成的工作流。下面示范需要修复的外层目标名和固定输出路径：

```yaml
task:
  - "读取 input/workflow_build/resource.json"
  - "将一次性中间结果记录到根级 tmp/result.json"
template_overwrite:
  OUTPUT_ROOT: output/{DUT}
```

使用子工作流的运行时变量：

```yaml
task:
  - "读取 input/{DUT}/resource.json"
  - "将业务结果与运行中的临时产物写入 {OUT}/{DUT}/"
template_overwrite:
  INPUT_ROOT: input/{DUT}
  OUTPUT_ROOT: '{OUT}/{DUT}'
```

### 子工作流根目录边界

Builder Agent 读取构建候选时使用 `{TEST_WORKFLOW_ROOT}/`，即外层工作区的 `workflow/`。
子工作流运行时以自身目录作为 workspace；生成的 config spec 中，
内部静态文件必须直接相对子工作流根目录引用：

```yaml
# 正确
reference_files:
  - .workflow/workflow_spec.yaml
  - guide_doc/overview.md

# 错误：把父工作流访问路径复制进了子工作流
reference_files:
  - .//workflow/.workflow/workflow_spec.yaml
  - ./workflow/guide_doc/overview.md
```

`.//workflow/`、`./workflow/` 和 `workflow/` 都会在子工作流运行时被再次拼接到
workspace 后面，解析成 `<child-root>/workflow/...`，从而指向不存在的嵌套目录。
必须在 `.workflow/config_specs/*.yaml` 中消除该前缀，再调用
`WorkflowConfigGenerator` 重新生成；不得只修最终 `config.yaml`。

模板值先展开内建变量，再展开自定义变量。例如 `INPUT_ROOT: input/{DUT}` 可供任务使用
`{INPUT_ROOT}/request.md`，不要再拼接 `{DUT}`，也不要让一个自定义变量依赖另一个自定义变量。

### 运行模式与文件

| 模式 | 说明 | 约束 |
|------|------|------|
| `default` | 根级 `config.yaml` 主工作流 | 包含所有业务阶段，不生成 `config/default.yaml` |
| `inc` | `config/inc.yaml` | 包含增量验证阶段 |
| `eval` | 可选独立评估配置 | 输出路径与 manifest 中该阶段的 `config` 完全一致 |

只有当前业务确实需要独立评估时才生成并登记 `eval` 配置；本例的生成阶段使用根级 `eval.yaml`。

### 阶段约束

- 阶段名称必须唯一
- 每个阶段必须有 `task` 列表（非空）
- 生成 `config.yaml`、`config/inc.yaml` 和可选 `eval.yaml` 时，每个阶段的
  `task` 合计至少写出 100 个有效正文字符，具体说明输入、操作、工具、产物、Checker
  和失败处理。Config Generator 会统计 CJK 字符、英文字母和数字，忽略标点、空白、
  Markdown、YAML 和路径符号；不足 100 时以 `CONFIG-GEN-SPEC-019` 拒绝。
- `reference_files` 与 `output_files` 每项都必须是具体文件路径，禁止目录、通配符和目录形状路径。reference 还必须能证明来自固定交付文件、runtime_contract 明确要求的 type=file 用户输入或前序阶段的具体输出；无法确认一定存在的文件不得填写。目录型成果用 manifest、summary 或 report 文件表示。
- `output_files` 必须位于 `{OUT}/{DUT}/` 下

### 生成前后的引用自审

设计 config spec 前以及生成最终 YAML 后，必须对每个
`reference_files` 做逐项来源审查，至少记录配置、阶段、原始路径、来源类别、声明位置或生产阶段和
审查结论。允许的来源只有三类：

1. 固定交付文件：路径与 manifest 的 `required_guidedocs`、`required_user_docs`、
   `required_templates`、`required_configs` 或 `required_deliverables` 中的具体文件一致，或者在
   审查时该静态文件已经真实存在。
2. 用户运行时输入文件：路径与 `runtime_contract.required_input` 中 `type=file` 的条目精确对应。
   `type=directory` 只能证明目录存在，不能推导目录内任意文件必然存在；目录内容必须在 task 中用
   `PathList` 枚举。
3. 派生文件：路径与 `.workflow/workflow_spec.yaml` 中严格早于当前阶段的某个
   `output_files` 完全一致。当前阶段或后续阶段才生成的文件属于前向引用。

只在 task、示例、工具描述或自然语言计划中出现的路径没有生产者证据。拼写相近、扩展名不同、
占位符展开后重复目录、父工作流前缀和“预计运行时会生成”也都必须判定失败。发现问题时应先修正
权威 workflow_spec 和相应 config spec，再重新调用 `WorkflowConfigGenerator`；不得只修最终 `config.yaml`。
在 `generate_complete_runtime_configs` 阶段追加规划记录后调用 `Check`，查看 `runtime_config_reference_audit`，确认其 `static_audit_findings` 和 `unproven_reference_files` 为空。

## 注册与规划来源

默认 `preserve_registrations=true`，未在 spec 指定的注册从已有目标配置文件保留：

- `tools`（包括 `GeneratedTools`）
- `runtime_options.guide_docs`（来自 spec 的 `guide_docs`）
- `template_overwrite`（写入时合并 `INPUT_ROOT` 和 `OUTPUT_ROOT`）

生成配置使用 `applications: []`。`runtime_options.workflow_mode` 取自 spec 的 `mode`（`empty`、`default`、`inc` 或 `eval`）；工作流身份、目录和模型描述保留在规格中。阶段 Checker 由 workflow_spec 注入 `stage[].checker`，确保实现名与注册名一致。

## 完整 Config Spec 示例

```yaml
workflow:
  name: document_processor
  version: "0.1.0"
  description: "文档处理工作流：读取、分析、生成报告"

mode: default

template_overwrite:
  INPUT_ROOT: input/{DUT}
  OUTPUT_ROOT: '{OUT}/{DUT}'

mission:
  name: "文档处理任务"
  prompt:
    system: |
      你是一位文档处理助手。请按照阶段顺序完成文档分析和报告生成。

model:
  provider: openai-compatible
  name: default-model

common:
  agent:
    loop_settings:
      max_loop_retry: 5
      retry_delay_start: 3

guide_docs:
  - guide_doc/overview.md

stages:
  - name: read_input
    desc: "读取输入文档"
    task:
      - "使用 ReadTextFile 完整读取 input/{DUT}/document.txt，记录精确输入路径并核对内容非空。随后调用已注册的 document_inventory，将字节数、首个非空段落和来源校验值写入 {OUT}/{DUT}/inventory.json。确认来源和记录一致后交给本阶段 Checker；发现缺失、空内容或编码错误时，报告输入路径和具体原因并停止。"

  - name: analyze_content
    desc: "分析文档内容"
    task:
      - "读取 {OUT}/{DUT}/inventory.json 和该记录声明的原始文本，核对来源校验值。调用已注册的 document_analyzer，统计行数和字数并提取关键段落，将计算结果和来源路径写入 {OUT}/{DUT}/analysis.json。检查统计值非负且段落确实来自原文；来源不匹配时刷新上游记录，解析失败时说明具体字段。"

  - name: generate_report
    desc: "生成处理报告"
    task:
      - "读取已通过检查的 {OUT}/{DUT}/analysis.json。调用已注册的 document_report，将统计、代表段落及来源路径写入 {OUT}/{DUT}/report.md。对照分析数据逐项复核报告中的数字和摘录，发现报告为空、引用无来源或内容与分析不一致时，重跑报告生成并保留 Checker 的字段级结果。"
```

上述三个阶段必须已在 `.workflow/workflow_spec.yaml` 中存在，并在那里声明各自的
引用文件、输出文件和 Checker 绑定。示例中的三个业务工具必须已注册。

## 验证

使用子工作流的 Make 目标做语法检查。例如：

```text
WorkflowCommandRunner(workflow_root='{TEST_WORKFLOW_ROOT}', command='make check_config')
WorkflowCommandRunner(workflow_root='{TEST_WORKFLOW_ROOT}', command='make check_inc_config')
```

调用 `WorkflowConfigGenerator` 时指定 `workflow_spec_path='.workflow/workflow_spec.yaml'`。
确认阶段名一致、每个 task 至少 100 个有效字符，引用、输出及 Checker 绑定和 workflow_spec 完全一致。
