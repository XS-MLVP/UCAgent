
# 启动增量工作流

下文假设构建任务编号为 task-1，增量任务编号为 task-2。请替换为 Master 实际输出的目录。评估时选择已停止的构建任务。

增量流程只处理你明确批准且尚未失效的 finding 和 suggestion。以下命令在 `examples/workflow_builder/` 执行；新提的建议也必须经过批准，才会进入本轮修复范围。

## 1. 审批或新增建议

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" eval-list
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" eval-suggest \
  TITLE='补充 DOCX 字体回退说明' \
  DESCRIPTION='用户文档应解释 Linux 环境缺少指定字体时的替代策略'
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" eval-list
```

从 `eval-list` 输出中复制要处理条目的完整 `review_id`，替换下方 `ID` 的值。评估发现的问题以 `flow/`、`tools/` 等开头，用户新增的建议以 `user/` 开头。下面批准的是刚刚新增的建议：

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" eval-approve \
  ID='user/<suggestion-id>' \
  REASON='允许补充生成工作流用户文档中的字体回退说明，并运行文档检查'
```

审批理由里写清楚允许改哪里、按什么条件验收就行。批准是授权增量流程在受控边界内制定修复方案，不需要由你手写大段补丁代码。

## 2. 启动增量流程

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" run_inc \
  RUN_EXTRA='--override vmanager.progress_file=incremental.json'
```

增量运行将所选基线复制到新编号任务。请在新任务目录下核对 workflow/ 和 eval/。

![增量工作流运行界面](../resource/incremental_workflow_running.png)

## 3. 修复和部署语义

增量流程先建立工作流索引，按有效批准分批次暂存和修复候选。部署器预检后保存旧版本并替换正式文件。最终阶段对正式 `workflow/` 运行静态审计、完整 `make check` 和受影响的专项检查。如果失败仍属于原批准范围，流程会开始新的修复尝试，无需再次批准。失败超出批准范围或被外部条件阻塞时，流程记录 `failed` 或 `blocked` 后结束本轮。详见[增量修复与版本管理](../02_usage/05_incremental_updates.md)。

如需在终端复核生成工作流，可执行：

```bash
cd ~/work/ucagent_tasks/docx/workspace/task-2@workflow_inc@ucagent@yaml/workflow
make check
make check_example
```

如果修改了工具或 Checker，顺便核对相应的单元测试。改动涉及输入格式或要求时，尤其要用 `make check_example` 复核示例输入。

## 4. 查看结果

- `eval/incremental_report.json`：本轮目标、执行状态、检查和未解决问题。
- `eval/applied_changes.json`：已部署的目标路径、文件哈希、授权和备份位置。
- `tmp/inc_runs/current.json`：当前运行的 ID 和目录。
- `tmp/inc_runs/<run-id>/`：本轮候选和部署前的文件备份；在 `checks/` 中核对检查命令的回执。
- `tmp/inc_runs/<restore_id>/history/`：控制台恢复前的备份。

增量改完后记得重跑受影响的评估分项——旧 finding 不会因为文件改过就自动更新状态，聚合报告必须读到新一轮的评估结果才算形成闭环。

## 常见错误

- 没有有效批准：会记录 `no_change` 及核验结果，不部署任何修改。如果此前还没有过部署记录，当前版本会因为部署清单为空而卡在验收；首次修复请先取得有效批准再启动。
- 第一阶段读太久：认知阶段应该先读索引和摘要，再按批准目标定向查看，不要通篇扫描所有大文档。
- `make check` 失败后没进展：查看本轮命令回执、失败原因还在不在批准范围内，以及报告有没有给出阻塞原因。
- 正式文件只读：受控部署器通过同目录临时文件和原子替换来更新并备份旧版本，不要靠普通覆盖写入。
- 修复快得反常：对比 applied changes、源码差异和真实命令返回码，确认不是只改了报告没动代码。

## 审批理由示例

较好的批准理由：

```text
允许修改 workflow/config.yaml 及其生成源，使第一阶段只引用执行前存在的具体文件；
必须保留现有阶段名称，并以 config 静态检查和 make check 返回 0 为验收。
```

像“同意修复”或“全部优化”这种理由太宽泛，没有划定修改边界，增量 Agent 没法判断能不能改 GuideDoc、Checker 或生成器。如果选择暂缓，则要说明缺了哪项业务决定，例如还没确定是否允许联网下载字体。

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

前两步只要有一步失败，本轮就不能算通过，先对照报告检查失败范围和部署记录。重新评估用来独立核实修复效果，部署后的确定性回归也一样得过。

## 恢复演练

刚启用版本管理时，建议在测试工作区找个非关键改动演练一遍恢复：查看历史记录、恢复旧版、确认哈希、跑一遍检查，再切回新版。亲手演练过，才敢确认控制台里显示的备份路径不是摆设。
