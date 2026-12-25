# 运行与阶段失败

## 启动后没有自动执行

**现象**：TUI 打开后停在等待输入状态。

**确认方法**：核对是否从母 Makefile 启动，以及 `RUN_LOOP_ARGS` 是否被置空。母 `make run` 默认传 `--loop --loop-msg`；执行 `make run RUN_LOOP_ARGS=` 会打开供 MCP 干预的 TUI。生成工作流自己的 `make run_tui` 也不会自动开启循环。

**处理**：需要监督模式时，先停掉原实例，再用母 `make run` 对同一 `WS` 启动并保留默认循环参数，同时确认没有第二个 Agent 在写同一个工作区。

## 恢复了旧阶段

母 `make run` 默认读取 `.ucagent/` 保存的进度；母 `run_cli` 和生成工作流的 `run_tui`、`run_inc_tui` 则显式传 `--no-history`。注意母评估目标会重建 `.ucagent/`，不要在同一个工作区里与正在跑的构建并发执行。续跑构建时保持 `WS`、`OUT` 和 `run` 一致并先核对已保存的阶段；如果想保留原构建进度，把评估输入和候选放到独立工作区。

## 第一阶段失败多次

**常见原因**：实现计划缺少必需章节、阶段块标记格式不对、正文详细度不够，或者工具/Checker 计划没写出可验证的实现与测试方案。

**确认方法**：先看 `Check` 返回的 Checker 消息；摘要不够详细时，用 `stage_args.full_output: true` 拉取完整输出。对照 `guide_doc/stages/00_extract_requirements_and_plan.md` 和 `wfgen/` 下的计划、需求及输入示例清单，核对标题、阶段标记和有效正文，优先补齐数据流、异常、测试或扩展分析上的缺口。

**预防**：阶段 FAQ 里明确写出校验规则，并在最小示例后注明正式正文需要达到足够的详细程度。

## 引用文件被误判未读

先核对当前阶段、展开后的相对路径以及读取动作是否真的成功。外层 Builder 工具使用 `workflow/...`（默认输出目录），子工作流内部则使用相对自身根的路径，混用两种前缀会读偏位置。以前出现过 `.//workflow/...` 与 `workflow/...` 因字面不一致被误判的问题，路径比较需要先做规范化。`reference_files` 和 `output_files` 只列具体文件，且引用只能来自当前可用输入或严格前序阶段的产物。

## 阶段长时间卡住

依次观察工具调用、文件时间戳、Checker 结果和上下文压缩。如果每写完一份文档就跑一次全量检查，先等整批文档写完再集中检查。产物根的 `make check_docs` 负责基础的 GuideDoc 和用户文档检查，开发文档中的源码证据还需过母阶段的 `generated_user_docs_check`。

一旦同一个失败检查反复触发、状态和产物没有任何变化，就已经进入空转，应立即停下来排查状态机或任务描述。

## TUI 突然消失

检查 tmux 会话、进程状态、命令返回码和最后输出。在 TUI 里按 `q` 会退回 Console，实例和任务可能仍在后台运行；`Ctrl+C` 请求取消当前前景操作。要彻底停掉整个实例，在可写的 Console/TUI 输入 `shutdown` 并等待退出，详见 [TUI](../../../02_usage/04_tui.md)。

## Checker 报描述缺失

检查配置 `clss` 指向的实际类以及 `do_check()` 的 docstring——UCAgent 报 `No description provided` 指的是方法 docstring 缺失，而不是类级 `description`。修完中心 spec 或模板后，从母根跑一遍 `make -C regression PYTHON=/path/to/venv/bin/python checker_descriptions` 验证。

## 失败很多次但最终通过

如果每次失败后错误都在收敛，说明 Agent 正在有效修正；如果围绕同一格式反复试错，通常是 GuideDoc 缺最小示例或报错提示太模糊；如果产物明明正确却被路径字面差异卡住，则是 Checker 规范化问题。单看失败次数多，不能直接下结论说正文写得太长。

## 长阶段确认命令

```bash
workspace=/path/to/workspace
session=ucagent_workflow_builder
find "$workspace/wfgen" "$workspace/workflow" -type f -mmin -5 -exec ls -l {} +
tmux capture-pane -pt "$session" -S -200
```

上面用默认 tmux 会话名作示例，实际使用时换成覆盖后的会话名。只要还有新文件产出和不同工具调用就可以继续观察；如果出现重复全文读取或反复全量检查，则优化批次策略；如果卡在模型节点并伴随流式报错，再重点查上下文大小和网络链路。

## 修复后续跑

先跑通相关的确定性回归，确认旧实例已经完全退出，再用相同的 `WS` 和 `OUT` 重启母 `make run`。如果阶段结构本身改过，换一个新工作区验证，不要沿用旧历史索引续跑。传入 `WS` 不会关闭 TUI，没看到界面时检查是否误用了 CLI 目标、管道或非 TTY 会话。