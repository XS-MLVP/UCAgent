---
name: ucagent
description: 帮助用户编写、校验和启动 UCAgent 工作流，或定位阶段和 Checker 问题。适用于创建任务 YAML、配置自定义 Checker 和使用 --emulate-config。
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

`{WORKSPACE}`、`{DUT}` 和 `{OUT}` 在配置加载后渲染。配置文件中的列表整体替换，覆盖 `stage` 时提供完整的目标阶段列表。更多配置键和加载顺序见[工作流配置](https://xs-mlvp.github.io/UCAgent/content/03_develop/03_workflow/)。

## 校验和执行

用空后端在临时工作区遍历阶段配置。

```bash
ucagent --backend blank --emulate-config --config task.yaml
```

检查输出中的配置加载、阶段描述和验收反馈。模拟会调用阶段的完成检查，配置中的 Checker 可以执行检查命令。依赖真实输入或交付物的检查，需要在任务工作区验证。

将任务资料放入 `workspace/DUT/`，并使用已配置的模型启动任务。以下命令使用 LangChain。

```bash
ucagent workspace/ DUT --config task.yaml --backend langchain --tui --loop
```

该命令的 `workspace/` 就是 single 项目根；产物在 `workspace/docs/`，状态在 `workspace/.ucagent/`，加 `--log` 后日志在 `workspace/log/`。换 workspace 可独立运行另一项目，续跑使用原路径与 DUT。公开 multi 和 Web Projects 的布局见[项目工作区](../docs/content/02_usage/15_workspaces.md)。

## 增加验收

- 将阶段生成的必需文件列入 `output_files`。需要在 Agent 初始化时检查已有输入时，可用 `OrginFileMustExistChecker`，参数 `files` 接收 workspace 相对路径或路径列表。
- 为内容、结构或证据编写 Checker 时，从 `ucagent` 导入 `Checker`。自定义构造函数先调用 `super().__init__()`，在 `on_init()` 准备工作区相关状态，在 `do_check(is_complete=False, **kwargs)` 验证当前产物。可明确定位的失败应返回 `error_code`、`error` 和 `next_action`。
- 在阶段的 `checker` 项中用 `clss` 指定完整类名，用 `args` 提供构造参数。直接开发本地模块时，用 `--append-py-path ./checkers` 指定导入目录。
- 补齐阶段任务、参考文档和验收例子。技能用于辅助，关闭技能时仍需通过相同的 Checker。

完整实现和诊断契约见[自定义 Checker](https://xs-mlvp.github.io/UCAgent/content/03_develop/07_checkers/)。
