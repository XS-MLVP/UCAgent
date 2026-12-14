
# 启动增量工作流

增量流程只处理用户明确批准且批准仍有效的 finding 和 suggestion。以下命令在 `examples/workflow_builder/` 执行。新增建议后仍需批准，才会进入本轮修复范围。

## 1. 审批或新增建议

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" eval-list
make WS="$HOME/work/ucagent_tasks/docx/workspace" eval-suggest \
  TITLE='补充 DOCX 字体回退说明' \
  DESCRIPTION='用户文档应解释 Linux 环境缺少指定字体时的替代策略'
make WS="$HOME/work/ucagent_tasks/docx/workspace" eval-list
```

从 `eval-list` 输出中复制要处理条目的完整 `review_id`，替换下面的示例值后批准。Finding 使用 `flow/...`、`tools/...` 等前缀；建议使用 `user/...`：

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" eval-approve \
  ID='user/<suggestion-id>' \
  REASON='允许补充生成工作流用户文档中的字体回退说明，并运行文档检查'
```

审批理由应说明允许修改的目标和验收条件。批准不是要求用户逐个输入大段修复代码，而是授权增量流程在受控范围内制定候选方案。

## 2. 启动增量流程

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" run_inc
```

入口会分配新的增量 run id，在 `tmp/inc_runs/<run-id>/` 下保存本轮清单、候选文件、证据和状态。不同运行不能共用一个没有身份的候选目录，否则旧报告、旧补丁和当前审批范围会混淆。

![增量工作流运行界面](../resource/incremental_workflow_running.png)

## 3. 修复和部署语义

增量流程先建立工作流索引，按有效批准分批次暂存和修复候选。部署器预检后保存旧版本并替换正式文件。最终阶段对正式 `workflow/` 运行静态审计、完整 `make check` 和受影响的专项检查。如果失败仍属于原批准范围，流程会开始新的修复尝试，无需再次批准。失败超出批准范围或被外部条件阻塞时，流程记录 `failed` 或 `blocked` 后结束本轮。详见[增量修复与版本管理](../02_usage/05_incremental_updates.md)。

如需在终端复核生成工作流，可执行：

```bash
cd ~/work/ucagent_tasks/docx/workspace/workflow
make check
make check_example
```

如果修改了工具或 Checker，还需核对相应单元测试。`make check_example` 可用于复核示例输入，尤其是改动影响输入契约时。

## 4. 查看结果

- `eval/incremental_report.json`：本轮目标、执行状态、检查和未解决问题。
- `eval/applied_changes.json`：已部署的目标路径、文件哈希、授权和备份位置。
- `tmp/inc_runs/current.json`：当前运行的 ID 和目录。
- `tmp/inc_runs/<run-id>/`：本轮候选和部署前的文件备份；在 `checks/` 中核对检查命令的回执。
- `tmp/change_history/`：控制台恢复前的备份，也可能包含较早的归档。

完成增量后应重新运行受影响的评估分项，旧 finding 不会因为文件被修改而自动成为新结论。聚合报告只有读取到新一轮评估结果，才能形成真正闭环。

## 常见错误

- 没有有效批准：记录 `no_change` 及核验结果，不部署修改。若此前没有部署记录，当前版本会因部署清单为空而卡在验收；首次修复应在取得有效批准后启动。
- 第一阶段阅读很久：认知阶段应读索引和摘要，再按批准目标定向读取，不能全文扫描所有大文档。
- `make check` 失败后没有进展：查看本轮命令回执、失败原因是否仍属批准范围，以及报告是否已给出阻塞原因。
- 正式文件只读：受控部署器应通过同目录临时文件和原子替换处理，并保存旧版本；不能依赖普通覆盖写入。
- 修复过快：检查 applied changes、源码差异和真实命令返回码，确认不是只更新报告。

## 审批理由示例

较好的批准理由：

```text
允许修改 workflow/config.yaml 及其生成源，使第一阶段只引用执行前存在的具体文件；
必须保留现有阶段名称，并以 config 静态检查和 make check 返回 0 为验收。
```

不充分的理由是“同意修复”或“全部优化”。它没有修改边界，增量 Agent难以判断是否可以改 GuideDoc、Checker 或生成器。暂缓则应说明缺少的业务决策，例如用户尚未决定是否允许联网下载字体。

## 当前 run 的目录

```text
tmp/inc_runs/<run-id>/
├── run.json
├── context/
├── batches/<batch-id>/attempts/<attempt-id>/
│   ├── candidate/
│   └── checks/
├── checks/
└── history/<change-id>/before/
```

启动后先从 `tmp/inc_runs/current.json` 确认本轮 `run_id`，再查看对应目录。没有改动或没有被替换的旧文件时，不会有相应候选或备份。

## 部署后的验收顺序

1. 对正式 `workflow/` 运行修改对象的最小测试。
2. 运行 `make check`，必要时运行 `make check_example`。
3. 比较 `applied_changes.json` 的哈希和正式文件。
4. 确认旧版本记录可读取。
5. 重新运行受影响评估分项。

如果第 1 或第 2 步失败，先检查报告中的失败范围和部署记录；本轮不能算通过。重新评估用于独立确认修复，部署后的确定性回归仍须通过。

## 恢复演练

首次启用版本管理后，建议在测试工作区选择一个非关键修改演练恢复：查看历史记录、恢复旧版、确认哈希、运行检查，然后恢复新版本。只有真实演练过，才能确认控制台显示的备份路径不是孤立记录。
