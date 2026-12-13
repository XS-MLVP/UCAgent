
# 评估与审批完整使用

评估的目标是发现生成工作流与用户需求、UCAgent 协议和运行环境之间的真实差距，并提供可复核证据。评估报告不是评分作文，finding 数量也不是质量指标。

## 分项职责

工具、Checker、流程和环境静态评估各自只处理自己的责任域。跨域问题可以在最直接的根因域提交，并在影响中说明其他组件，不应四份报告复制同一段文字。运行评估单独检查真实执行是否卡住、返回码和产物行为。

## 严重程度

| 等级 | 典型影响 |
| --- | --- |
| critical | UCAgent 无法启动或无限重试；破坏、错误覆盖正式文件；执行越权命令；错误宣称未完成需求已经完成 |
| high | 核心工具或 Checker 不可用；主路径产物错误；配置阶段无法衔接；make check 必然失败 |
| medium | 边界输入处理错误、开发维护困难、非主路径文档与实现不一致 |
| low | 不影响正确性的可读性、提示或局部体验问题 |
| info | 不构成当前缺陷的观察项 |

严重程度必须基于影响和可达性，不能因为规则文字中出现“必须”就全部判为 critical。

## 证据标准

有效证据包含具体文件、符号或字段，以及源码分析、确定性命令返回码或可复现 fixture。只写“看起来不对”“可能有问题”不足以批准修改。评估者提交 finding 前应尝试反证，确认不是可选输入、未来阶段产物、规范化等价路径或旧报告造成的假象。

## 审批动作

- **批准**：允许增量流程在所述范围内修复，并给出验收意图。
- **拒绝**：认为问题不成立或不应修改，说明理由。
- **暂缓**：问题可能成立，但缺少业务决策、资源或合适时机。
- **删除**：移除无效或不再需要的记录，不等同于“已修复”。
- **新增建议**：用户直接提出没有来自评估 Agent 的改进需求。

可用 `make eval-review` 交互审批，用 `make eval-list` 查看条目，或用 `make eval-approve`、`make eval-reject`、`make eval-defer` 对单项操作并传入 `ID` 和 `REASON`。控制台支持批量操作；仅在条目修复范围一致时批量批准，并补充必要的业务决策。

## 闭环

增量修改结束后，重新运行受影响的评估分项。聚合器保留旧 run，因此需要根据新 run 的 finding 状态判断当前质量。旧 finding 文本仍存在并不表示修复失败，也不能在没有新评估时自动标记已验证。

## Finding 结构示例

下面是评估报告 `findings` 数组中的一项；来源 run 由外层运行记录保存：

```json
{
  "id": "flow-first-stage-reference",
  "fingerprint": "flow-first-stage-reference-to-report",
  "rule_id": "FLOW-PROVENANCE",
  "severity": "high",
  "category": "flow",
  "component": "workflow/config.yaml",
  "title": "第一阶段引用尚未生成的报告",
  "description": "第一阶段要求读取由下一阶段生成的报告。",
  "expected": "reference_files 只引用阶段开始前存在的具体文件。",
  "actual": "stage[0] 引用了 stage[1] 才生成的 output/report.json。",
  "severity_reason": "首次运行没有这份报告，主流程无法推进。",
  "confidence": "confirmed",
  "requirement_refs": ["guide_doc/eval_flow.md:FLOW-PROVENANCE"],
  "evidence": [
    {"kind": "source", "path": "workflow/config.yaml", "location": "stage[0].reference_files", "observation": "output/report.json 首次出现在 stage[1].output_files。"}
  ],
  "impact": "首次运行不能完成第一阶段。",
  "recommendation": "同步修正中心规范和运行配置，并补充未来阶段引用的反例。",
  "repro": ["比对 stage[0].reference_files 和 stage[1].output_files。"],
  "status": "open"
}
```

`id` 稳定标识同一问题，`fingerprint` 绑定具体内容；静态审计的 `rule_id` 保留规则原名。`evidence` 写观察事实，`recommendation` 要限定修复位置和验收。评估工作流要求报告中的说明使用中文，字段名、路径和规则 ID 保持原文。

## 审批前检查

确认问题存在、严重程度与影响匹配、建议没有越过用户需求、修改对象和验收明确、是否与其他 finding 同根因。缺少专业判断时选择暂缓并说明需要的用户信息。

批量批准同一种注册缺失或文档同步问题时，每项仍保留独立 source id 和 fingerprint。涉及不同业务决策或互相冲突建议时必须单独审批。

## 重新评估策略

在 Builder 目录使用相应的 Make 目标：工具用 `run_eval_tools`，Checker 用 `run_eval_checkers`，配置、指导文档和用户文档用 `run_eval_flow`，Makefile、环境脚本和依赖用 `run_eval_env`。跨域修改复评所有受影响分项。需要验证实际运行时，单独使用 `run_eval_runtime_default` 或 `run_eval_runtime_inc`。
