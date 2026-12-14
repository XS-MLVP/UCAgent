
# LLM Check 与 Refinement

UCAgent 的 Checker 先用确定性规则检查阶段产物。可选的 LLM Check 在此基础上提供两类辅助：

- **Fail Refinement**：在 `Check` 或 `Complete` 返回结构化失败诊断时，按失败次数提供修复建议。
- **Pass Check**：`Complete` 中的确定性校验通过后，用单独配置的模型评审阶段结果。评审正常返回时，阶段需要 `ApproveStagePass` 的肯定结果才能继续。

两项功能默认关闭。它们不会替代 Checker，也不会把测试基础设施失败自动变成 DUT Bug。

## 1. 最小配置

Fail Refinement：

```bash
export ENABLE_LLM_FAIL_SUGGESTION=true
export FAIL_SUGGESTION_MODEL="<model_name>"
export FAIL_SUGGESTION_API_KEY="<api_key>"
export FAIL_SUGGESTION_API_BASE="https://<provider>/v1"
```

Pass Check：

```bash
export ENABLE_LLM_PASS_SUGGESTION=true
export PASS_SUGGESTION_MODEL="<model_name>"
export PASS_SUGGESTION_API_KEY="<api_key>"
export PASS_SUGGESTION_API_BASE="https://<provider>/v1"
```

Fail 和 Pass 分别配置自己的 OpenAI 兼容接口，可以选用与主模型不同的模型或配额。Master 托管任务的环境变量通过 `launch.default_env` 配置，见 [Web Master 使用指南](07_web_master.md)。

同样的配置可以写入项目 YAML：

```yaml
vmanager:
  llm_suggestion:
    check_fail_refinement:
      enable: true
      clss: ucagent.core.stage.llm_suggestion.OpenAILLMFailSuggestion
      args:
        model_name: "<model_name>"
        openai_api_key: "<api_key>"
        openai_api_base: "https://<provider>/v1"
        min_fail_count: 3
      bypass_stages: []
      target_stages: []
      default_apply_all_stages: true
    check_pass_refinement:
      enable: true
      clss: ucagent.core.stage.llm_suggestion.OpenAILLMPassSuggestion
      args:
        model_name: "<model_name>"
        openai_api_key: "<api_key>"
        openai_api_base: "https://<provider>/v1"
      bypass_stages: []
      target_stages: []
      default_apply_all_stages: true
```

配置文件中的 `enable` 也可以用环境变量占位，例如 `enable: $(ENABLE_LLM_FAIL_SUGGESTION: false)`。密钥不要写入文档、日志或运行时快照。

## 2. 什么时候触发

### Fail Refinement

当启用了 Fail Refinement，且 `Check` 或 `Complete` 返回可用的 `failure_summary` 时，连续失败达到 `min_fail_count`（默认 `3`）才调用建议模型。检查通过或批次取得进展会重置连续失败计数；仅推进到下一批不会触发建议。需要看原始结果时可传 `stage_args.full_output: true`，该失败结果不会经过 Fail Refinement。

建议模型收到当前阶段任务和失败报告，可以使用只读工具检查相关文件。建议显示在 `action` 中；按原有 `failure_summary` 核实并修复问题，再运行 `Check`。

### Pass Check

当 `Complete` 路径中的 Checker 通过，且当前阶段启用了 Pass Check 时，UCAgent 把阶段任务、检查结果和阶段 Diff 交给评审模型。评审模型需要：

- 发现问题时给出具体修复建议，并用 `ApproveStagePass` 提交 `{"pass_or_not": false}`。
- 没有问题时用 `ApproveStagePass` 提交 `{"pass_or_not": true}`。

评审正常返回但未批准时，`Complete` 不推进阶段。若生成评审时抛出异常，运行时会记录 `Generate pass suggestion failed`，并允许通过确定性校验的阶段继续进入后续流程（仍需满足人工审核等条件）。需要保证有人审核时，配置[强制人工审核](02_assit.md#4-强制人工审核)。

## 3. 阶段过滤

每一项建议配置都支持：

| 字段 | 作用 |
| --- | --- |
| `bypass_stages` | 全局筛选中排除列出的阶段，优先于 `target_stages` |
| `target_stages` | 非空时排除未列出的阶段；留空时不按目标列表筛选 |
| `default_apply_all_stages` | 对通过上述筛选的阶段应用评审；默认为 `true`，有 `target_stages` 时也需保持 `true` |

在功能整体启用后，阶段的 `need_fail_llm_suggestion` 或 `need_pass_llm_suggestion` 会覆盖上述筛选。可在 Agent 页面切换 LFail/LPass，或在 Console 中用 `lmcheck_fset <index> [true/false/None]` 和 `lmcheck_pset <index> [true/false/None]` 查看或设置。`None` 恢复按全局配置筛选；阶段开关不能启用未配置的评审模型。

每次 `Complete` 都按当时的开关判定。若评审拒绝后关闭该阶段的 Pass Check，重试时仍重新执行 Checker 和必要的人工审核，先前的模型决定不再阻止推进。

例如，仅在 `toffee-ut:ut` 的规格来源复核和测试实现阶段启用 Pass Check（模型连接仍按第 1 节配置）：

```yaml
vmanager:
  llm_suggestion:
    check_pass_refinement:
      enable: true
      target_stages: [functional_specification_review, test_case_implementation_in_batch]
      default_apply_all_stages: true
```

筛选列表使用当前工作流中实际运行阶段的 `name`，例如用 `task_status` 查看；只有子阶段的分组名不会匹配这些子阶段。

## 4. 常用参数

| 参数 | 适用项 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `model_name` | Fail/Pass | 无 | 评审模型名称 |
| `openai_api_key` | Fail/Pass | 无 | API Key |
| `openai_api_base` | Fail/Pass | 无 | OpenAI 兼容 API 地址 |
| `min_fail_count` | Fail | `3` | 连续失败多少次后调用模型 |
| `summary_trigger_tokens` | Fail/Pass | Fail `32768`、Pass `65536` | 建议模型对话摘要触发阈值 |
| `summary_keep_messages` | Fail/Pass | `10` | 摘要后保留的消息数 |
| `ignore_labels` | Fail/Pass | `<think>...</think>` | 从建议文本中过滤的标签对 |
| `temperature`、`top_p` | Fail/Pass | 未设置 | 传给建议模型的采样参数 |

## 5. 排障和成本

- 没有建议输出：先检查 `ENABLE_LLM_*_SUGGESTION` 或 YAML 的显式 `enable`、对应的模型变量和 API 地址，再用 `lmcheck_flist` / `lmcheck_plist` 确认当前阶段的有效开关。
- Fail 建议没有立即出现：默认要连续失败 3 次；可调整 `min_fail_count`，但不要用它掩盖未修复的 Checker 失败。
- Pass Check 不推进：若评审未批准，读取评审理由，修复问题后重新 `Complete`；若评审模型报错，检查运行日志中的连接或配置错误。
- 建议与评审会增加模型调用、延迟和费用。可只对关键阶段启用，并按模型上下文设置摘要阈值。
- 普通 Checker 结果始终是事实来源。LLM 建议只能帮助定位，不能替代测试、源码、报告和波形证据。

配置字段和默认值以 `ucagent/setting.yaml` 当前版本为准；需要修改实现或增加新的评审策略时，参见 `ucagent/core/stage/llm_suggestion/` 及[工作流配置](../03_develop/03_workflow.md)。
