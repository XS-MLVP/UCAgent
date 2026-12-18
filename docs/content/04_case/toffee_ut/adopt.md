
# 接手已有验证工程 · adopt

接手别人交来的 [Toffee 工程](project.md)时，如果还没弄清哪些测试能复用、哪些需要重跑，可以先用 `toffee-ut:adopt` 梳理一遍工程现状，生成一份供人工确认的接入报告。如果任务目标和阶段清单已经很明确，直接去用 [ut 的限定阶段](ut.md#scope)即可。

## 1. 保留原任务进度

开始前先停掉原有的任务实例，把 `/abs/workspace`、`MyDUT` 和 `ut_project` 分别换成实际的 single 工作区、DUT 名称和工程路径。注意，完整 `ut` 和 `adopt` 默认共用 `.ucagent/ucagent_info.json`，但两套流程的进度不能互读；如果工作区里已经有 `ut` 的进度，直接切换会报错 `Workspace progress belongs to`。因此首次接入时请指定一个未用过的进度文件名，例如 `adopt.json`。

## 2. 在原工作区盘点

```bash
ucagent /abs/workspace MyDUT --output ut_project \
  --application toffee-ut:adopt --override vmanager.progress_file=adopt.json \
  --agent-mode single --backend opencode --tui --loop
```

续跑同一次接入时，重新执行上面的命令并保留相同的 `--override`。注意 Web Projects 重开 single 项目时不会自动恢复这项 CLI 覆盖；如果习惯从 Web 端重开，可以把 `vmanager.progress_file` 写进专门的 `--config` 配置文件里。

启动后向 Agent 说明你的目标、完成标准以及不用动的部分。例如：“只排查 monitor 同拍漏采，列出受影响的测试和复验建议，先不要改代码。”

## 3. 确认交接

查看 `ut_project/docs/reviews/MyDUT-adoption.md`，核对里面的相关资产、依赖关系、建议阶段 `selected_stages` 以及复验建议 `revalidation`。有疑问先补齐需求，确认范围明确后再通过[人工审核](../../02_usage/02_assit.md)。到这一步交付的是一份接入计划，还没有真正编译或运行测试。

审核完成后停掉当前的接入实例，切回 `ut` 时记得去掉 `vmanager.progress_file=adopt.json` 这个覆盖项：

- **按计划只跑部分阶段**：把商定好的 `ut_task` 和 `ut_task_stages` 写入配置，[启动限定任务](ut.md#scope)。它的进度会自动单独保存，之后续跑沿用同一份配置即可。
- **恢复原完整任务**：用原工作区和原配置重启 `ut`（别带入接入专用配置）。因为前面已经把两份进度文件分开了，这里可以直接接着跑。

注意续跑时不要加 `--no-history`，它会跳过读取历史进度，但依然会写入新的进度。
