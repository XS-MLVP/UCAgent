
# 自定义 Checker

Checker 是阶段的确定性验收门。Agent 生成或修改产物后可调用 `Check` 获取反馈。
`Complete` 会重新检查当前产物，并在适用的阶段门禁全部通过后推进。Checker 应以可核对的证据判定是否通过。

## 什么时候需要自定义 Checker

框架提供通用的 `Checker`、`BashScriptChecker` 和 `BatchTask`；工作流所需的 Markdown 格式、单元测试和覆盖率检查由各应用声明。需要验证新的业务规则时，可以编写自定义 Checker，例如：

- 文档必须包含指定标题和字段；
- 生成的配置必须引用现有文件；
- 一个批次中的每个测试项都必须有对应产物；
- 外部命令必须返回成功，并且输出满足明确条件。

Checker 应检查可观察的文件、配置或命令结果。不要只相信 Agent 在文档中写出的进度标记，
也不要为了让阶段通过而放宽测试断言。

### 从阶段目标写到验收规则

设计验证阶段时，先明确三个问题再写代码或搭环境：要验证什么结论、从哪里观测证据、凭什么判定通过。例如“指定用例在本次构建上复现了原首错”，必须同时核对原测试节点、本次构建标识以及两次首错详情——两份日志都报 `FAIL` 未必是同一个故障。要把提取事实和判定规则分开：文件解析、节点归属和构建匹配可交给辅助证据模块，而 Checker 负责明确哪些事实满足验收，以及在什么条件下允许复用、豁免或空集合通过。

在每个失败分支直接给出对应的诊断，写清实际观察到了什么、为什么不符合当前阶段要求，以及下一步应修复哪份文件。编写测试时至少包含一个容易混淆的不合格反例；重构已有规则时，还要核对诊断字段、先报哪个错误，以及 `Check` 和 `Complete` 的行为是否一致。

## 生命周期

`VerifyStage` 创建 Checker 时把配置中的 `args` 和当前 `cfg` 传给构造函数，然后调用
`set_extra`、`set_workspace` 和 `set_stage`。`StageManager` 恢复阶段元数据后才绑定到 Checker，进入阶段时再调用 `on_init()`：

1. `__init__` 必须先调用 `super().__init__()`，只保存参数并创建轻量对象；
2. 在 `on_init()` 中准备依赖工作区或阶段的状态，完成后调用 `super().on_init()`；
3. `do_check(is_complete=False, **kwargs)` 执行实时验证，返回 `(bool, result)`，结果可用字符串、字典或列表表示；
4. `get_template_data()` 只能返回缓存状态，不能扫描文件、推进批次或写 checkpoint；
5. 每个重写的 `do_check` 都应有清晰的 docstring，因为它会直接展示在阶段信息中。

最小结构：

~~~python
from pathlib import Path

from ucagent import Checker


class FileExistsChecker(Checker):
    """检查工作区内的目标文件是否存在。"""

    def __init__(self, path: str, *, need_human_check: bool = False, **kwargs):
        """Store the artifact path and optional human-review setting."""
        super().__init__()
        self.path = path
        self.set_human_check_needed(need_human_check)

    def do_check(self, is_complete=False, **kwargs) -> tuple[bool, object]:
        """检查目标文件，并返回通过结果或结构化诊断。"""
        root = Path(self.workspace).resolve()
        target = (root / self.path).resolve()
        if Path(self.path).is_absolute() or not target.is_relative_to(root):
            return False, {
                "error_code": "INVALID_ARTIFACT_PATH",
                "error": "artifact path must be relative and remain inside workspace",
                "artifact": self.path,
                "next_action": "configure a workspace-relative artifact path",
            }
        if not target.is_file():
            return False, {
                "error_code": "FILE_MISSING",
                "error": f"required artifact is missing: {self.path}",
                "artifact": self.path,
                "expected": "a regular file",
                "next_action": "create the file, then call Check again",
            }
        return True, {"artifact": self.path}
~~~

`get_path` 用于把相对路径拼接到 workspace，但不能替代完整的边界校验。接收可变路径时，应像上例一样解析真实路径并确认它仍位于工作区内，包括符号链接指向的目标。

## 配置 Checker

阶段配置通过 `clss` 指定类，`args` 传给构造函数，`extra_args` 在实例化后通过
`set_extra` 设置新属性。短名优先匹配已加载插件的 Checker 注册表，再查找 `ucagent.core.checkers`；插件短名依赖提供方已加载。以下使用 [Mini 示例](08_mini_example.md)的 `my_checkers` 模块；该模块所在目录须在 `PYTHONPATH` 中：

~~~yaml
stage:
  - name: generate_documentation
    desc: "生成项目文档"
    task:
      - "读取项目资料并写入文档"
    output_files:
      - "{OUT}/{DUT}_documentation.md"
    checker:
      - name: required_sections
        clss: "my_checkers.RequiredSectionsChecker"
        args:
          file_path: "{OUT}/{DUT}_documentation.md"
          required_sections:
            - "项目概述"
            - "功能说明"
          need_human_check: false
~~~

框架传入当前 `cfg`，自定义构造函数可显式接收，也可像上面的实现一样用 `**kwargs` 接收。
列表字段按层整体替换，复制配置时要写出完整的 Checker 列表。

若启动时报 `clss` 无法解析，短名称须是已激活插件通过 `Plugin.checkers` 注册的类名或框架内置名称。完整的 `module.Class` 直接按路径导入，无需注册。按报错路径检查插件选择、`--append-py-path` 和 Python 依赖。

## 诊断结果

通过时返回简洁的结果。失败时，如果能确定修复方法，返回一个有界的结构化诊断，至少包含：

- `error_code`：稳定的机器可读代码；
- `error`：具体问题；
- `next_action`：下一步应执行的修复或工具调用；
- `artifact`、`location`、`observed`、`expected`：在有帮助时提供，内容要有界。

~~~python
return False, {
    "error_code": "DOCUMENT_TOO_SHORT",
    "error": "the document contains 450 words; at least 500 are required",
    "artifact": "documents/Adder_analysis.md",
    "observed": {"word_count": 450},
    "expected": {"minimum_word_count": 500},
    "next_action": "add at least 50 words of relevant content, then call Check",
}
~~~

如果需要保留命令的原始输出，可以把有界的结构化诊断放入 `diagnostic` 字段，并控制原始输出的大小。阶段管理器不会从普通的 `error`、`details`、`STDOUT` 或 `STDERR` 字段推断失败摘要，缺少完整诊断时会直接保留原始结果。调用方可在 `stage_args` 中传 `{"full_output": true}` 请求完整检查结果。

`do_check` 的 `is_complete` 参数默认为 `False`，仅在执行 `Complete` 时由框架传入 `True`（调用方不能在 `stage_args` 中设置它）。如果 Checker 需要读取自定义的 `stage_args` 键，应在 `accepted_stage_args` 中声明；未在任何 Checker 中声明的键会在工具结果中提示未使用。`full_output` 和 `timeout` 是框架控制字段，无需在 Checker 中声明。

需要跟踪长阶段进度时，Checker 可以在显式诊断中附带 `progress: {"scope": "稳定的任务或批次标识", "remaining": 12}`：

- `scope` 为不超过 200 字符的非空字符串，`remaining` 为非负整数，必须由当前输入和已验证产物实际计算得出（仅切换 `scope`、回退后回到旧值或模型自报进度都不会触发重置）。
- 当同一失败诊断中某个已记录 `scope` 的 `remaining` 降到此前最小值以下时，阶段管理器会重置重复失败计数；该字段不改变 `Check` / `Complete` 的验收逻辑或模型执行预算。
- 重复失败计数（`vmanager.checker_repeat_failures`）依据诊断中的 `error_code`、`location`、`failure_key` 以及已有的 `checker_name`、`checker_class` 识别同一问题（`artifact` 仅用于定位证据），与[模型轮次停滞保护](03_workflow.md#9-循环停滞保护)互相独立。不同检查若可能报告相同位置和错误码，请设置稳定的 `failure_key` 加以区分，避免放入每次运行变化的 ID。

当确实缺少必要输入或外部能力时，显式诊断可附带 `prerequisites: [{"kind": "file_exists", "value": "inputs/spec.md"}]`（最多 20 项，须使用已注册的条件类型）：

- 声明的条件必须对应当前失败实际依赖的前置条件，不能照抄模型传入的 `stage_args`；multi 模式的恢复流程会独立探测该条件是否缺失，以及是否有授权工具或其他角色可以恢复。
- 使用 `tool_available` 或 `capability_available` 时，应对应任务真正必需的工具或能力；普通产物尚未完成或实现困难不属于前置条件。
- 声明仅在当前失败检查期间有效，一旦检查通过或切换阶段即告失效。

使用 `BashScriptChecker` 时，若本次检查传入了正数 `timeout`（通常来自 `Check` 或 `Complete` 的工具预算），脚本会优先采用该值，否则回退到构造函数参数。排查失败时需同时检查调用预算和脚本输出——脚本失败有时只返回 `message`、`STDOUT` 和 `STDERR`，未必包含 `error_code`。

脚本必须以状态码 0 退出。命中 `fail_pattern` 即失败。配置了 `pass_pattern` 时至少须命中一条。标准输出和标准错误分别匹配。超时或取消会终止进程组。需要匹配模式时，输出被截断会导致检查失败。

`OrginFileMustExistChecker` 的 `files` 接收工作区相对路径或非空路径列表。每次 `Check` 和 `Complete` 都会在阶段入口命令执行后检查普通文件。跳过阶段不检查输入。缺失文件、目录和指向工作区外的链接都会导致检查失败。

## 批量 Checker

需要分批处理测试用例、功能点或行映射时，使用 `BatchTask`，不要另写 checkpoint
和批次状态机：

从根包导入 `BatchTask`（`from ucagent import BatchTask`）。在 `do_check` 中校验输入与产物、得出当前任务列表后，同步状态并推进批次：

~~~python
note_msg = []
self.batch_task.sync_source_task(current_source_tasks, note_msg, "source tasks changed")
self.batch_task.sync_gen_task(current_generated_tasks, note_msg, "generated tasks changed")
return self.batch_task.do_complete(
    note_msg=note_msg,
    is_complete=is_complete,
    fail_source_msg="generate artifacts for the missing source items",
    fail_gen_msg="remove generated items that are absent from the source",
    exmsg="read the current batch details before continuing",
)
~~~

这段调用用于已有批量 Checker 的 `do_check`，不能代替源数据扫描和产物校验。实际实现还需要：

- 在构造 `BatchTask` 前设置 `batch_size`；
- 保留并同步 `source_task_list`、`gen_task_list`、`tbd_task_list` 和 `cmp_task_list`；
- 把源文件当作事实来源，checkpoint 只用于恢复；
- 调用 `sync_source_task` 和 `sync_gen_task` 前，自行检查空源、重复 ID 和来源不明的产物。差集比较只能判断某个 ID 是否出现，不能区分 `['a']` 与 `['a', 'a']`。源数据改变时移除或标记过期任务；
- 用 `do_complete()` 完成批次转换。当前批通过且还有下一批时，它保存进度、重置阶段连续失败计数，并返回未完成状态与下一批提示；
- 空源列表、无效路径和不完整产物都要返回明确诊断。

批次恢复使用工作流进度文件中对应阶段的 `meta_data.batches`。框架按“恢复阶段元数据 → 绑定 `StageManager` → 初始化 Checker”的顺序装配，单独调用 Checker 时也需遵循这一顺序。正常推进批次由 `do_complete()` 自动保存进度；若在重同步后需要立即保存，可显式调用 `BatchTask.save_state()`。两者均使用 `StageManager` 的统一写入入口，遵循配置的进度文件名，不会另建批次文件。

行映射格式取决于工作流。DesignWithPPA 的 `unit-design-tdd` 用 `file_list` 选取源文件，不纳入运行指南；每个非空物理行对应 `FG-*/FC-*/CK-*` 或带理由的 `IGNORE/FC-*/CK-*`（见运行时 `guide_doc/design_spec_line_map.md`）。ToffeeUT 则按实际输入清单将代码行映射至 checkpoint ID 或带理由的 `IGNORE`（见运行时 `guide_doc/ut_stages.md`）。两者都要求单个映射区间不超过 100 个物理行。

## 人工检查和阶段门禁

Checker 可以在构造函数中用 `set_human_check_needed(True)` 请求人工检查；`VerifyStage` 创建时会据此启用阶段人工审核。阶段的参考文件读取、输出匹配和技能门禁由阶段引擎处理。对于必须存在的输入，Checker 仍应检查其存在性，因为未匹配的 `reference_files` 模式不会产生阅读门禁。

`Complete` 的技能门禁只在技能支持启用且当前阶段的 `skill_list` 非空时生效。`force_use_skill: false` 会让该阶段技能可选；`general_skill_list` 不会进入阶段强制门禁。技能关闭时，Checker 必须仍能用普通工具和现有产物完成相同验证。

## 测试自定义 Checker

至少覆盖：

- 文件不存在、空文件和格式错误；
- 正常输入、边界值和错误输入；
- workspace 路径边界；
- 诊断字段是否完整且内容有界；
- 批任务在新增、删除和修改源数据后的同步行为。

可运行的最小实现见仓库的
[examples/MiniWorkflow/my_checkers.py](https://github.com/XS-MLVP/UCAgent/blob/main/examples/MiniWorkflow/my_checkers.py)。
完整的工具和工作流示例见 [定制开发入门](01_quick_start.md)、[工作流配置](03_workflow.md) 和
[Mini 示例](08_mini_example.md)。
