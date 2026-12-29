
# 为工作流编写技能（Skill）

技能把可复用的任务方法、脚本和参考资料放在一个目录中。Agent 先列出技能，再按需读取 `SKILL.md`，避免一次把所有说明加入上下文。技能用于加速和指导任务；关闭技能时，工作流仍须提供完整任务说明、工具路径和相同的 Checker 验收标准。

## 启用和配置

普通工作流默认启用技能，Global 会话自身关闭技能。使用 `global --start SOURCE` 时，技能开关只作用于首个任务。要覆盖配置，在原启动命令后追加 `--skills` 或 `--no-skills`。未传开关时，按配置中的 `skill.enabled` 决定。要在 YAML 中关闭技能：

```yaml
skill:
  enabled: false
```

`--skill-path <path>` 指定已有的技能目录。配置已关闭技能时，须同时传入 `--skills`，不能与 `--no-skills` 同时使用。初始化时，工作流提供的技能复制到 `.ucagent/skills/ext/<应用 ID>/`，额外集合的内容复制到 `.ucagent/skills/ext/`。工具读取和运行工作区副本；修改来源后重启 UCAgent，让它重新复制文件。

## 阶段技能与通用技能

下面给项目分析阶段增加一个整理资料的技能。先把[示例技能正文](#技能目录与元数据)保存为 `skills/analysis/SKILL.md`，把项目说明放入 `workspace/Calculator/README.md`，再将下面的工作流保存为 `analysis.yaml`：

```yaml
applications: []
stage:
  - name: analyze_project
    desc: "整理项目说明"
    task:
      - "用 ReadTextFile 阅读 {DUT}/README.md，提取项目用途和使用步骤，缺少的资料标为待确认"
      - "用 EditTextFile 把结论和对应原文写入 {OUT}/notes.md"
      - "用 Check 检查结果，按要求登记技能使用情况，记录阶段日志后调用 Complete"
    reference_files:
      - "{DUT}/README.md"
    output_files:
      - "{OUT}/notes.md"
    skill_list:
      - ext/analysis
    force_use_skill: true
```

连接模型后，在包含 `skills/` 和 `workspace/` 的目录里启动：

```bash
ucagent run ./workspace/Calculator --root ./workspace --config ./analysis.yaml --skills --skill-path ./skills --ui tui --loop
```

第一次调用 `ListSkill` 时应能看到 `ext/analysis`。结束后进入启动时打印的编号任务目录，核对 `output/notes.md`。想让其他阶段也能按需使用这份技能，把它加入 `skill.general_skill_list`。修改已有工作流时，在原阶段上添加技能字段，避免用单个阶段[替换完整列表](../03_develop/03_workflow.md#3-配置加载和模板变量)。

| 配置 | 使用要求 |
| --- | --- |
| 技能启用且阶段 `skill_list` 非空 | 默认强制，`Complete` 前必须满足使用证据 |
| 阶段设置 `force_use_skill: false` | 该阶段专用技能可选 |
| 未配置或空 `skill_list` | 不要求 `SetSkillUsage`，不执行阶段技能门禁 |
| `skill.general_skill_list` | 通用技能始终可选 |
| 技能整体关闭 | 所有阶段技能门禁关闭，其他验收要求照常执行 |

技能门禁作用于 `Complete`，不会阻断中间 `Check`。关闭技能也不应因为 `.ucagent/skills/` 不存在而阻断任务。

## 使用流程与证据

强制阶段技能按以下顺序使用：

1. 调用 `ListSkill`，列出当前可用技能。
2. 用 UCAgent 的 `ReadTextFile` 读取返回的工作区 `SKILL.md` 路径。
3. 按技能方法执行任务；需要脚本时，通过 `RunSkillScript` 执行。
4. 调用 `Check` 校验当前产物。
5. 当前 `Check` 通过后，调用 `SetSkillUsage`，在一次调用中提交该阶段所有强制技能的使用情况。
6. 用 `SetCurrentStageJournal` 记录阶段工作，再调用 `Complete`。

`ListSkill` 和 `ReadTextFile` 会分别记下真实的列举与读取记录；`RunSkillScript` 在整次调用的所有脚本都执行成功后才会登记脚本使用。`SetSkillUsage` 不会替模型补造这些过程记录，而是在已有真实的 list/read 记录且当前 `Check` 已通过的前提下，确认并提交本阶段执行的文本方法。

已应用方法时，`SetSkillUsage` 的工具参数如下：

```json
{
  "skill_usage": {
    "ext/analysis": {
      "list": true,
      "read": true,
      "use": true
    }
  }
}
```

如果当前阶段确实没有该技能可处理的对象，仍需先调用 `ListSkill`、读取 `SKILL.md` 并按“无适用对象”分支完成 `Check`，之后再提交 `use: false` 和非空 `reason` 说明原因（请基于真实情况填写，不要为了凑齐技能门禁而构造问题或产物；若已触发过实际使用，也不能改填为 `false`）。提交 `use: true` 时无需填写 `reason`。

## 相关工具

| 工具 | 用途 |
| --- | --- |
| `ListSkill` | 返回当前阶段专用技能和可用通用技能的名称、描述、`SKILL.md` 与脚本路径 |
| `ReadTextFile` | 读取技能正文并登记阅读证据 |
| `RunSkillScript` | 在工作区可发现的技能中查找脚本，顺序执行，全部成功后登记使用 |
| `SetSkillUsage` | 验证并保存当前阶段专用技能的证据 |

`ListSkill` 会先列出当前阶段技能，再从 `skill.general_skill_list` 中补充可用通用技能。`skill.max_skill_list_count`（默认 `15`，`0` 表示不限）只限制补入后列表的总条数，不会截断阶段专用技能。技能标识以 `.ucagent/skills/` 为基准（例如 `ext/toffee-ut/requirements-boundary`）；通过 `--skill-path <path>` 加载 `<path>/analysis/SKILL.md` 时，只需把 `ext/analysis` 加入对应的 `skill_list` 或 `skill.general_skill_list`，即可出现在 `ListSkill` 结果中。

`RunSkillScript.commands` 是非空数组，每项为三个字符串：`[skill_name, script_filename, args]`。脚本名不含目录或 runner；没有脚本参数时以空字符串作为第三项。若上述 `ext/analysis` 已列出脚本 `analyze.py`，调用形式为：

```json
{
  "commands": [
    ["ext/analysis", "analyze.py", "--input 'input.md'"]
  ]
}
```

优先传嵌套 JSON 数组。脚本按顺序执行，任一失败就停止；已执行的文件修改不会自动回滚，整次调用失败也不会登记本次脚本使用。

## 技能目录与元数据

```text
analysis/
├── SKILL.md
├── scripts/                  # 可选
│   ├── analyze.py
│   ├── __init__.py           # 可选阶段 hook
│   └── script_runner.json    # 可选 runner 映射
└── references/               # 可选辅助资料
```

`SKILL.md` 第一行必须直接是 `---`，frontmatter 至少包含 `name` 和 `description`：

```markdown
---
name: analysis
description: 从项目 README 提取用途和使用步骤，逐项核对原文
metadata:
  category: analysis
---

# 分析输入资料

## 目标与输入

整理项目使用说明时，用 ReadTextFile 读取任务指定的 README。

## 执行步骤

先找项目用途，再按顺序提取安装和使用步骤。每条结论旁摘录一段能支持它的原文。README 没写明的步骤标注“待确认”。

## 输出与验收

按阶段要求将结果写入指定文件。逐条对照引文和结论；删除没有依据的推断，然后再调用 Check。
```

- `name`：与技能目录名一致，最多 64 个字符；用小写字母和数字，片段之间可用单个连字符。
- `description`：说明适用任务，最多 1024 字符。插件校验会拒绝超长描述；运行时直接扫描技能目录才会截断。描述帮助 Agent 选择技能，不会自动触发脚本。
- `metadata`：可选的字符串键值映射；运行时会将键和值转换为字符串。

正文要给出可执行步骤和真实脚本参数。强制格式和证据规则还必须在阶段任务、guide_doc 和模板中可用，避免技能关闭后丢失验收依据。

## 脚本运行环境

脚本进程以任务工作区为当前目录。`RunSkillScript` 使用 `shlex` 拆分参数，再以 runner 和 argv 启动进程，`shell=False`；不要依赖管道、重定向或 shell 变量展开。

阶段的 `skill_list` 描述要核对使用记录的技能，并不限制脚本工具能找到哪些技能。复用工作区时，用 `ListSkill` 确认实际脚本版本和路径；脚本自身也要检查输入输出范围。

- `.py` 使用运行 UCAgent 的 Python 解释器；`.sh`、`.bash` 使用 Bash。
- 其他脚本在 `scripts/script_runner.json` 中以 `{"filename": "executable"}` 指定单一可执行程序，不能附带 runner 参数。
- 环境中的 `DUT`、`OUT` 来自 `.ucagent/runtime_config.json` 的已解析配置。
- `RunSkillScript` 将快照中的 `ucagent_python_path` 放在子进程 `PYTHONPATH` 首位，其次是存在的 `plugin_python_paths`，再保留其余不重复的导入路径。

需要导入 `ucagent` 的 Python 技能脚本必须通过 `RunSkillScript` 运行，并使用 `load_runtime_config(workspace)` 读取配置，避免自行解析原始环境变量或根据复制后的脚本位置反推源码目录。如果快照里的导入路径缺失、非绝对路径或已失效，重启 UCAgent 即可重新生成。

当绑定了 Agent 时，`RunSkillScript` 会注入环境变量 `UCAGENT_SKILL_CONTEXT`，以 JSON 形式给出当前调用者的 `write_dirs`、`un_write_dirs` 和可用 `tools`。批量写入脚本应以这组实际权限为准，不要从全局快照推断更大的写入范围；未绑定 Agent 调用时不会从外部环境继承该变量。注意，它提供给脚本自行校验权限，本身不是操作系统级的文件沙箱。

## 阶段 hook（高级）

技能可以在非空 `scripts/__init__.py` 中提供 `setup_vstage(stage)`，通过 `stage.add_hook(method_name, hook_func)` 包装当前阶段已有的方法。阶段专用 `skill_list` 和 `skill.general_skill_list` 中的技能都会参与 hook 加载，并去重。

hook 只作用于当前阶段实例。注册函数应保持幂等，避免模块导入时产生副作用；同时保持关闭技能后工作流仍能正常完成，不要把必需步骤只放在 hook 中。

开发和测试技能时，至少验证启用、关闭及技能目录缺失三种情况。工作流中的配置方式见[工作流配置](../03_develop/03_workflow.md)，工具与路径策略见[定制工具](../03_develop/05_customize.md)。
