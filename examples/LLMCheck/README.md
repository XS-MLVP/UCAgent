
# LLM Check & Refinement 功能示例

本示例展示了 UCAgent 的 **LLM 检查与优化 (LLM Check & Refinement)** 功能。该功能允许引入“LLM 专家”角色，对验证过程中的关键阶段进行二次评估和指导。

该机制包含两个主要部分：
1.  **Fail Refinement (失败优化)**: 当 Checker 检查未通过时，LLM 专家分析错误原因并给出具体的修复建议。
2.  **Complete Check Pass (通过验收)**: 当关键阶段初步通过（Checker 认为 OK）时，强制要求 LLM 专家进行二次确认，确保验证质量符合高标准，防止“假阳性”或遗漏。

## 1. 功能配置

在任务 YAML 的 `vmanager.llm_suggestion` 下启用评审，并配置评审模型的 OpenAI 兼容 API。评审模型与任务的主后端独立：主任务可用 LangChain、内置 CLI 后端或由独立 MCP 客户端驱动。

### 1.1 启用 Fail Refinement

启用此功能的阶段连续检查失败达到阈值后，LLM 会分析错误并给出建议；默认阈值为 3 次。

```yaml
vmanager:
  llm_suggestion:
    check_fail_refinement:
      enable: true
```

模型连接可由下列环境变量提供；用全局默认配置时也可用同一组变量启用评审：
```bash
export ENABLE_LLM_FAIL_SUGGESTION=true
export FAIL_SUGGESTION_MODEL="<model_name>"
export FAIL_SUGGESTION_API_KEY="<api_key>"
export FAIL_SUGGESTION_API_BASE="https://<provider>/v1"
```

### 1.2 启用 Pass Check

当 `Complete` 的 Checker 通过时，LLM 会再次审查。评审模型调用 `ApproveStagePass(pass_or_not=true)` 后，阶段才算完成。

```yaml
vmanager:
  llm_suggestion:
    check_pass_refinement:
      enable: true
```

模型连接与启用方式如下：
```bash
export ENABLE_LLM_PASS_SUGGESTION=true
export PASS_SUGGESTION_MODEL="<model_name>"
export PASS_SUGGESTION_API_KEY="<api_key>"
export PASS_SUGGESTION_API_BASE="https://<provider>/v1"
```

## 运行示例

例如，在仓库根目录用含上述设置的任务 YAML 启动 Adder 单元测试：

```bash
make test_Adder CFG=/absolute/path/to/config.yaml BACKEND=opencode
```

若任务正在暂停，先恢复任务再触发检查。阶段过滤、模型连接和排障详见 [LLM Check 与 Refinement](../../docs/content/02_usage/06_llm_check.md)。
