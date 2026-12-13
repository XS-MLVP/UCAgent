
# 运行与阶段失败

## 启动后没有自动执行

**现象**：TUI 打开但停在等待输入。

**确认方法**：检查是否从母 Makefile 启动，以及 `RUN_LOOP_ARGS` 是否为空。母 `make run` 默认传 `--loop --loop-msg`；`make run RUN_LOOP_ARGS=` 启动供 MCP 干预的 TUI。生成工作流自己的 `make run_tui` 也不会自动循环。

**处理**：需要监督模式时，在原实例停止后使用母 `make run` 启动同一 `WS`，保留默认循环参数。确认没有第二个 Agent 同时写该工作区。

## 恢复了旧阶段

母 `make run` 默认读取 `.ucagent/` 的进度；母 `run_cli` 和生成工作流的 `run_tui`、`run_inc_tui` 显式加 `--no-history`。母评估目标会重建 `.ucagent/`，不要在同一工作区与进行中的构建并跑。续跑构建时使用同一 `WS`、`OUT` 和 `run`，先核对保存的阶段；需要保留构建进度时，把评估输入与候选放在独立工作区。

## 第一阶段失败多次

**常见原因**：缺少实现计划的必需章节，阶段块标记不合法，正文详细度不足，或工具/Checker 计划没有给出可验证的实现与测试。

**确认方法**：先读 `Check` 的 Checker 返回；摘要不够时可用 `stage_args.full_output: true` 查看完整结果。对照 `guide_doc/stages/00_extract_requirements_and_plan.md` 和 `wfgen/` 下的计划、需求及输入示例清单，核对标题、阶段标记和有效正文。优先补齐缺失的数据流、异常、测试或扩展分析。

**预防**：阶段 FAQ 明示严格规则，最小示例后说明正式正文必须更详细。

## 引用文件被误判未读

先确认当前阶段、展开后的相对路径及读取是否成功。外层 Builder 工具使用 `workflow/...`（默认输出位置），子工作流内使用自身根的相对路径；混用会读错位置。曾有 `.//workflow/...` 与 `workflow/...` 字符串不一致的问题，应比较规范化后的路径。`reference_files` 和 `output_files` 列具体文件；引用只能来自当前可用输入或严格前序阶段的产物。

## 阶段长时间卡住

先观察工具调用、文件时间戳、Checker 结果和上下文压缩。如果每写一份文档都重跑综合检查，先完成该批文档再集中检查。产物根的 `make check_docs` 对 GuideDoc 和固定用户文档做基础检查；开发文档的源码证据还要通过母阶段的 `generated_user_docs_check`。

如果同一失败检查重复且状态没有变化，属于空转而不是“仍在努力”。应停止并定位状态机或任务描述。

## TUI 突然消失

检查 tmux 会话、进程状态、命令返回码和最后输出。TUI 的 `q` 会返回 Console，实例和任务仍可运行；`Ctrl+C` 请求取消前景操作。要结束整个实例，从可写 Console/TUI 输入 `shutdown` 并等待退出。详见 [TUI](../../../02_usage/04_tui.md)。

## Checker 报描述缺失

核对配置 `clss` 指向的实际类和 `do_check()` 的 docstring；UCAgent 的 `No description provided` 指的是方法，不是类级 `description`。修复中心 spec 或模板后，可从母根用 `make -C regression PYTHON=/path/to/venv/bin/python checker_descriptions` 验证。

## 失败很多次但最终通过

若错误逐步减少，Agent可能在有效修复；若同一格式反复猜测，GuideDoc缺最小示例或错误消息不足；若产物正确却被路径字符串误判，是 Checker问题。失败次数本身不能直接归因于正文长度。

## 长阶段确认命令

```bash
workspace=/path/to/workspace
session=ucagent_workflow_builder
find "$workspace/wfgen" "$workspace/workflow" -type f -mmin -5 -exec ls -l {} +
tmux capture-pane -pt "$session" -S -200
```

示例使用默认 `OUT=.` 和会话名；若有覆盖值，使用实际路径与会话。有新文件和不同调用就继续观察；重复全文读取或全量检查应优化批次；停在模型节点并出现流异常时再检查上下文和服务链路。

## 修复后续跑

先运行相关确定性回归，确认旧实例已关停，再用相同 `WS` 和 `OUT` 启动母 `make run`。若阶段结构已变化，使用新工作区验证，避免沿旧索引续跑。设置 `WS` 不会关闭 TUI；没有界面时检查是否用了 CLI、管道或非 TTY。
