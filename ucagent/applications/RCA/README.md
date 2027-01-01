# RCA v1 · RTL 根因分析

[English](README.en.md)

默认的 `rca:review` 根据给定的文本证据审查一条 RTL 指控。Master 在一个阶段安排三份独立文件任务。三个角色分别从实现、测试和反例出发，逐项核对驱动、规格义务、触发条件和实际消费。父阶段检查引文并汇总分歧。

完整调查用 [`rca:analyze`](docs/workflows.md) 读取[报告索引](examples/analysis/analysis.json)。一次原生 Master 任务完成拆分、独立初审、取证、补证反证和归并。登记试修后还会检验两种竞争解释。每轮有独立工作区，默认只执行一轮。

## 运行

在包含隔离任务契约的 UCAgent 源码根目录执行。使用能运行受管多角色任务的常规模型配置。RCA 随仓库提供，也可单独安装。

```bash
python -m pip install . ./ucagent/applications/RCA
ucagent run ucagent/applications/RCA/examples/ready \
  --dut Ready --app rca:review --multi --root ./reviews
ucagent tasks --root ./reviews
```

使用 `--max-subs` 限制同时执行的角色数。Master 负责排队、重试、暂停和恢复。用 `ucagent resume` 继续已有任务，换一套证据时创建新任务。只有 Master 确认执行成功且证据已验收，才使用任务目录里的 `rca_output/summary.json`。

## 输入

[示例](examples/ready/case.json) 的 `case.json` 包含 DUT 名称、一条可证伪的指控，以及文件路径到证据类别的映射。只列出 `evidence/` 下的非空 UTF-8 普通文件，每份内容登记一次，至少包含一个 RTL 文件。规格必须由操作者独立提供。不要把按当前实现生成的说明登记为设计义务。

|审查维度|证据类别|支持指控|反对指控|
|---|---|---|---|
|`driver`|`rtl`|`explains` 实现能解释该行为|`rules_out` 实现排除该行为|
|`obligation`|`requirement`|`forbids` 独立要求禁止该行为|`permits` 独立要求允许该行为|
|`trigger`|`observation`|`shown` 记录呈现触发和响应|`excluded` 记录排除触发|
|`consumer`|`consumer`|`reachable` 消费路径可达|`blocked` 路径被阻断|

缺少适用证据时使用 `unknown`，写明缺口。每份意见都要引用至少一行 RTL 来定位审查对象。示例刻意未提供消费方，无法据此确定系统影响。

## 隔离和验收

工作区准备钩子只复制清单和声明的文件，计算 `packet.json`。每个角色只能在自己的任务副本中检索这些材料和自己的输出。先前发表的同伴意见不会出现在宽泛搜索中。文件隔离不等于操作系统沙箱。后端选择和执行授权沿用框架配置。

`design`、`test`、`counter` 分别提交同名 JSON。格式见[完整意见示例](README.en.md#opinion-format)。行号从 1 开始，`quote` 必须与去除首尾空白的整行原文相同。检查器重算输入和意见摘要，否决错误角色、重复或伪造引用、材料替换及未登记证据。已有且不同的汇总不可覆盖。

三个角色在同一维度的结论不一致时，该维度为 `disputed`。有一致反证时汇总为 `counterevidence`，四个维度都一致支持时为 `candidate_for_engineering_review`，其余为 `unresolved`。这反映所提交材料和意见的一致性。引用准确不能自动证明推理正确。`reproduction=not_verified` 和 `repair=not_tested` 始终单列。

## 需要新证据时

正常审查只执行一轮。要测量重复性，显式添加 `--override runtime_options.rca_rounds=3`。每轮仍有三个独立角色。下列工作流各用新任务，原始报告、历史意见和仿真原件均保留。

|目的|工作流|新产物|
|---|---|---|
|从原始报告发起调查|`rca:analyze`|一轮或三轮完整流程、可选试修与逐轮证据|
|复核已封存的决策|`rca:audit`|按独立摘要重算初审、补证反证、归并和稳定性|
|按报告索引归并|`rca:group`|双方一致且共享 RTL 驱动行的候选组和未决项|
|主动调查后归并|`rca:investigate`|由原生工具取得并重新核验的补证、独立分析和反证|
|单独提取实现事实|`rca:extract`|RTL2Spec 源码映射和端口表|
|复现及对照回归|`rca:trial`|原生构建、全量与定向结果、波形采样回执|
|提出最小试修|`rca:propose`|事先冻结的两种预测和独立编辑结果|
|挑战试修解释|`rca:challenge`|按物理节点比较的修复、退化、首错迁移和症状掩盖证据|

[调查、交接与复算指南](docs/workflows.md)说明如何连接各阶段、回验历史统计和生成独立闭环报告。试修不会修改原工程，也不会自动签发缺陷或合入 RTL。
