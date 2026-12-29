---
name: ucagent
description: 帮助用户编写、校验和启动 UCAgent 工作流，或定位阶段和 Checker 问题。适用于创建任务 YAML、配置自定义 Checker 和使用 config test。
---

# UCAgent 工作流配置

## 创建最小任务

为文档生成任务创建 `task.yaml`。`applications: []` 从框架配置开始，由这里的阶段定义任务。要扩展现有应用时，先选定应用和工作流，再用 `--config` 提供覆盖项。

```yaml
applications: []
output: docs
write_dirs: ["{OUT}"]
mission:
  name: "{DUT} 项目文档"
  prompt:
    system: 根据项目资料编写可核实的需求说明。
stage:
  - name: requirement_analysis
    desc: 编写需求说明
    task:
      - 阅读 DUT 目录中的项目资料。
      - 将有来源支持的需求写入 {OUT}/{DUT}_requirements.md。
    output_files:
      - "{OUT}/{DUT}_requirements.md"
```

`{WORKSPACE}`、`{DUT}` 和 `{OUT}` 在配置加载后渲染。配置文件中的列表整体替换，覆盖 `stage` 时提供完整的目标阶段列表。更多配置键和加载顺序见[工作流配置](https://ucagent.open-verify.cc/content/03_develop/03_workflow/)。

## 校验和执行

先用 `ucagent config validate task.yaml` 只读校验配置。对可信配置，还可以在临时工作区演练阶段。

```bash
ucagent config test task.yaml
```

演练按顺序初始化启用的阶段，对初始化成功的阶段各调用一次 `Check`。入口命令失败时显示 `BLOCKED` 并继续下一个阶段。演练不启动模型对话，也不调用 `Complete`。阶段命令和 Checker 会实际执行，临时目录不能隔离外部副作用。本例尚未生成需求文档，预期显示 `OUTPUT_FILE_PATTERN_MISSING` 并退出 1。根据诊断在真实任务中补齐输入和交付物，再检查和完成阶段。

将任务资料放入 `workspace/DUT/`，并使用已配置的模型启动任务。以下命令使用 LangChain。

```bash
ucagent run workspace/DUT --root workspace/ --config task.yaml --backend langchain --ui tui --loop
```

`workspace/` 是管理根，每次 `run` 新建一个编号任务。进入启动时显示的任务目录（例如 `workspace/task-1@DUT@ucagent@yaml/`）查看 `docs/` 中的产物、`.ucagent/` 中的任务状态和启用 `--log` 后生成的 `log/`。要继续已停止的任务，使用 `ucagent resume --path 'workspace/task-1@DUT@ucagent@yaml' --ui tui --loop`，将路径替换为实际任务目录。编号任务和 Web Master 的目录布局见[任务工作区](../docs/content/02_usage/15_workspaces.md)。

## 增加验收

- 将阶段生成的必需文件列入 `output_files`。需要检查阶段输入时，用 `OrginFileMustExistChecker`，参数 `files` 接收工作区相对路径或非空路径列表。`Check` 和 `Complete` 都会重新确认文件存在。目录、空路径和越界链接无效。
- 为内容、结构或证据编写 Checker 时，从 `ucagent` 导入 `Checker`。自定义构造函数先调用 `super().__init__()`，在 `on_init()` 准备工作区相关状态，在 `do_check(is_complete=False, **kwargs)` 验证当前产物。可明确定位的失败应返回 `error_code`、`error` 和 `next_action`。
- 在阶段的 `checker` 项中用 `clss` 指定完整类名，用 `args` 提供构造参数。直接开发本地模块时，用 `ucagent config test task.yaml --append-py-path ./checkers` 演练，正式启动时也传入相同的导入目录。
- 补齐阶段任务、参考文档和验收例子。技能用于辅助，关闭技能时仍需通过相同的 Checker。

完整实现和诊断契约见[自定义 Checker](https://ucagent.open-verify.cc/content/03_develop/07_checkers/)。
