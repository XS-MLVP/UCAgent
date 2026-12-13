
# 母工作流二次开发测试与回归

本篇用于指导二次开发者为当前 Workflow Builder 母工作流编写、选择和运行测试。Workflow Builder 的模型流程耗时较高，因此母代码修改应优先由确定性回归发现协议错误，再用少量真实业务运行验证母 Agent行为和生成产物。不能把每次完整生成当成最基本的单元测试。

## 二次开发目标

开发者应能根据修改责任域选择最小回归、为缺陷建立先失败后通过的 fixture、把新脚本接入 regression Makefile，并记录范围外既有失败。测试应证明母模块的输入、输出、边界和当前契约；手工修补测试工作区不能代替这些验证。

## 母工作流修改入口

测试入口是根 `make regression` 与 `regression/Makefile`。各脚本直接调用母生成器或评估控制 core，在临时 workspace 中检查产物。涉及 UCAgent import 的测试必须使用项目 venv；真实流程验证则新建独立业务根，以监督策略观察母工作流是否能自行生成正确结果。

## 回归入口

从 UCAgent 源码根目录进入示例，使用已安装依赖的 Python 环境。路径设置见[安装与环境问题](../04_q_and_experience/01_installation_and_environment.md)。

```bash
cd examples/workflow_builder
make configure-check
make regression
```

`regression/` 中的脚本覆盖构建设计、交付契约、写入边界、评估拆分、增量控制、控制台和生成器行为。开发者应根据修改范围先运行最相关脚本，再运行总入口。

## 分层测试

1. **语法测试**：Python 编译、YAML/JSON 解析、Makefile dry run。
2. **单元测试**：纯函数、schema 校验、路径处理、状态转换和序列化。
3. **组件回归**：用固定 test_data 运行某个生成器并检查产物。
4. **协议回归**：工具、Checker、GuideDoc、config 和环境设施之间的一致性。
5. **真实工作区验证**：选择一个小业务运行关键阶段，观察重试、耗时和最终产物。

## 测试数据原则

fixture 应小、稳定、单一错误。不要依赖网络、模型随机输出、当前用户名或绝对路径。负向样例一次只破坏目标规则。需要外部命令时使用白名单和可检测的跳过条件，并在报告中区分“未安装”与“测试失败”。

## 文档回归

文档检查应验证规定文件存在、Markdown 相对链接和图片存在、必要标题和命令出现。它不能只统计字数，也不能把代码块重复内容算成详细度证明。QuickStart 中的 Make 目标必须在当前 Makefile 中存在。

## 修改后的最小测试集合

| 修改区域 | 最小验证 |
| --- | --- |
| Makefile 或 setup.py | 配置 dry-run、check、变量覆盖、Make help |
| Tool 生成器 | 工具组件回归、注册测试、总回归 |
| Checker 生成器 | 实例化、正反 fixture、阶段注册、总回归 |
| GuideDoc/config | YAML 解析、引用存在性、阶段检查回归 |
| 评估控制 | 报告 CRUD、聚合、审批状态、权限边界 |
| 增量部署 | run 隔离、候选复制、备份、原子替换、恢复 |
| 控制台 | API 测试、结构编辑、过滤、删除、端口冲突 |

## 真实运行验收

真实运行时记录每阶段开始结束、失败次数、Checker 消息和产物变化。若阶段很慢，先确认是否仍在产生有效工具调用；只有确定母工作流问题时才修改规则。监督 Agent 不应直接代写子工作流产物，否则运行结果失去检验价值。

完成后检查 `git diff`，确保没有把工作区产物、`.ucagent` 历史、`tmp/`、本地配置或浏览器 profile 提交到母仓库。

## regression Makefile 代码分析与结构

`regression/Makefile` 把每类协议测试定义为独立 target，再由 `all` 聚合。根 Makefile 的 `regression` 目标传入当前 `PYTHON`，默认是 `$(UCAGENT_VENV)/bin/python`，也可由本机配置或 Make 命令行覆盖。

```make
all: contract stability checker_descriptions requirement_templates \
     living_plan write_boundaries evaluation_split review_ui \
     documentation environment_setup

contract:
	cd $(ROOT) && PYTHONPATH="..." $(PYTHON) regression/run_delivery_contract_regression.py
```

每个 target 都从 Workflow Builder 根运行，使相对 test_data 和模块路径一致。新增回归脚本后要加入 `.PHONY` 和 `all`，否则开发者只跑 `make regression` 时不会执行。依赖 UCAgent 模块的脚本必须使用传入的 venv Python；纯文档脚本可以用同一解释器以保持一致。

## delivery contract 回归

`run_delivery_contract_regression.py` 是范围最大的确定性测试。它构造 workflow build 数据、生成完整工作流，并检查固定交付物、Make 目标、config、环境、文档、工具、Checker 和运行契约。适合发现新增模板破坏整体结构，但断言多，失败时要定位到具体契约而不是盲目更新预期字符串。

脚本还核对初始任务使用 `PathList` 等真实工具，并检查“禁止调用不存在的 ListFiles”措辞；当前 `config.yaml` 保留这条提示。修改任务文字时应核对这类断言的意图，避免把拼写本身当成调用证据。

## stability 与 living plan 回归

`run_builder_stability_regression.py` 验证重复构建、已有文件策略和生成结果稳定性。对于基于哈希的工具生成状态，检查首次创建、`create_only` 跳过、`refresh_scaffold` 刷新未改骨架和拒绝改动文件。

`run_living_plan_regression.py` 验证实现计划的阶段标记、追加行为和前序内容保护。新增阶段名或标记语法时必须增加相应 fixture，确保后阶段不能覆盖前阶段“问题与处理”。

## Checker 与 requirements 回归

`run_checker_description_regression.py` 生成 Checker 后导入类并校验说明，可发现 UCAgent 报 `No description provided` 的问题。运行时使用安装了项目依赖的 Python 3.11+；先处理解释器或缺包错误，再判断 Checker 业务规则。

`run_requirement_template_contract_regression.py` 验证用户需求模板能表达可复用模板、工具、Checker、环境和文档要求。修改 guide 模板或 manifest schema 时，应增加新字段的正向示例和缺失字段负向示例。

## 写入边界与评估拆分回归

`run_write_boundary_regression.py` 检查工作区初始化、history 权限恢复、tmp 清理和禁止越界写入。新增清理逻辑时必须证明不会删除 `eval/`、`res/`、`input/`、当前 inc run 或 change history。

`run_evaluation_split_regression.py` 验证 tools/checkers/flow/env 职责、JSON store、审批、增量 run、候选部署和报告聚合。它不应启动昂贵真实模型流程，而用固定工作区和工具直接调用证明控制逻辑。

## 控制台回归代码模式

`run_review_ui_regression.py` 在临时端口启动本地服务，通过 HTTP 请求检查 meta、state、设计文件、结构编辑、审批、建议、历史恢复和删除。测试还主动请求符号链接和 `../` 越界路径，预期返回 400。

```python
for unsafe_path in ("workflow%2Fconfig-link.yaml", "workflow%2F..%2Feval%2Fsummary.json"):
    try:
        request_json(base_url, f"/api/design-files/{unsafe_path}")
    except HTTPError as exc:
        assert exc.code == 400
    else:
        raise AssertionError(f"unsafe preview unexpectedly passed: {unsafe_path}")
```

此脚本通过 Python HTTP 客户端验证本地 API，不启动浏览器；退出时应关闭服务和线程。若另做浏览器验证，应关闭浏览器再清理 profile。

## 如何编写单一变量 fixture

先构造最小合法基线，再复制并只改变目标字段。例如测试 reference 不能是目录时，valid spec 使用 `reports/result.json`，invalid spec 只把它改为 `reports/`。不要同时删除 stage name、改错 template 和加入绝对路径，否则失败可能来自任意规则。

每个负向测试要断言稳定错误码或关键字段，不只断言“抛了异常”。正向测试还要检查实际文件内容、注册或哈希，不能只看函数没有抛错。

源码模式：`regression/run_write_boundary_regression.py` 等脚本采用临时工作区、显式调用和断言。

```python
with tempfile.TemporaryDirectory() as temporary:
    workspace = Path(temporary) / "workspace"
    workspace.mkdir()
    result = operation(workspace)
    assert result["ok"] is True
    assert (workspace / "expected/file.json").is_file()
    assert not (Path(temporary) / "escaped.json").exists()
```

临时目录隔离机器状态并在结束后清理；测试同时断言应创建和绝不应创建的文件，才能证明写入边界。需要保留失败产物调试时，可由显式环境变量选择保留目录，默认回归不应污染仓库。

## Tool 测试设计

Tool 至少需要 spec validation、source compile/import、参数模型、正常调用、边界调用、失败结构、路径逃逸和重复运行。涉及外部程序时使用可控小命令、超时和临时 cwd。网络获取工具应把下载器与业务解析分开，用本地响应 fixture 测试，不在回归中依赖公网。

对生成器测试还要验证 config 注册和 generation state。修改已有文件后再次生成，断言 `create_only` 保留源码，`refresh_scaffold` 拒绝修改过的文件；对显式 `force_replace` 验证替换结果。多个工具批量生成时检查注册没有丢项或重复。

## Checker 测试设计

Checker 每项业务规则都要有正向和单一负向证据。先测试类可导入、继承 `Checker`、说明及 `do_check()` docstring 非空和构造参数匹配，再执行 direct 测试。预期的无效输入应返回 `(False, evidence)`。

命令 Checker测试白名单拒绝、预期返回码、非预期返回码和超时。文件 Checker 测试相对路径、绝对路径、`..`、符号链接和缺失文件。结构 Checker 测试顶层类型、字段类型、缺字段和边界值。

## GuideDoc 与 config 测试设计

GuideDoc 测试显式 section id、旧标题映射、缺失章节、重复章节、marker、有效正文和注册。用户文档的代码块不能计入正文长度。生成后读取 Markdown，确认命令和路径与实际 Makefile/config 一致。

config 测试未知 placeholder、双花括号、循环覆盖、父流程路径泄漏、目录 file contract、未来 reference、未知 Checker、参数不匹配和阶段衔接。YAML 可解析只是第一层，最终还应执行静态 config checker。

## 增量与版本管理测试设计

在临时 workspace 初始化 eval 文件和两个正式文件，创建批准、启动 run、暂存候选并部署。断言正式和备份哈希、`applied_changes`、run ID 和批准映射。可以模拟第二个文件在部署时替换失败，检查第一个回滚。分别验证恢复会保存当前版本、列表隐藏保留备份、归档删除保留元数据。

部署后的回归失败与部署中途回滚应分开测试。用固定失败/成功脚本模拟在新 attempt 修复；另测超授权或外部阻塞时，报告和真实回执能证明本轮以失败或阻塞结束。

## 从缺陷到回归的完整例子

问题：config generator 允许 `reference_files: [docs/]`。先写最小 invalid spec 并确认旧代码错误通过；在 `_file_contract_errors()` 增加具体文件判断；断言错误包含字段位置；再加入 valid 文件路径确保没有误报。随后运行 config component、delivery contract、evaluation split 和真实生成工作流 `make check`。

文档同步说明为什么目录不能作为 reference、如何列出确定存在文件，以及未知未来文件不能提前引用。这样回归保护机制，文档指导 Agent，评估规则还能发现历史产物。

## 性能与真实性

确定性回归应尽可能在秒级完成，不调用模型。真实业务测试用于观察 Agent 是否理解任务、是否连续失败和产物质量，两者不能互相替代。为了加快真实流程可以批量生成后检查、限制读取和并行独立工具，但不能由监督者手工生成结果。

测试报告需记录命令、解释器、返回码和已知失败。若完整回归在既有问题提前停止，应单独运行剩余 target，并明确哪些通过，不能笼统写“回归失败”或“全部通过”。

## 回归扩展规则

新增组件时优先把测试加入现有责任 target；只有形成独立协议、运行成本或依赖边界时才新增 target。新 target 必须进入 `all`，使用传入解释器，隔离工作区，并在 README说明它保护的行为。删除功能时同时删除已经失去对象的断言，不能让陈旧测试迫使实现保留无意义文字。

## 现有回归脚本完整目录

下表以 `regression/run_*regression.py` 的真实文件为准。二次开发者应先把缺陷放入责任最相近的脚本，只有无法归属时才建新脚本。

| 脚本 | 保护的母工作流契约 | 扩展方法 |
| --- | --- | --- |
| `run_builder_runtime_directory_regression.py` | 验证 `config.common.agent.loop_settings`、拒绝未限定的配置，以及 Builder 自动创建 `.workflow/tool_tests/logs` | 涉及目录或循环配置时，在隔离工作区验证生成 YAML 和实际路径。 |
| `run_builder_stability_regression.py` | 限制命令、计划追加、GuideDoc 契约、Tool 生成安全和重复构建稳定性 | 修改已有文件策略、哈希、路径或详细度逻辑时，比较首次、重跑与源码漂移。 |
| `run_checker_description_regression.py` | 生成 Checker 的类 description、方法 docstring、import 和基本运行协议 | 新增 renderer/rule type 时生成该类型并真实 import，防止再出现 `No description provided` 运行失败。 |
| `run_delivery_contract_regression.py` | 从中心设计到完整子工作流的广泛交付契约：骨架、config、Tool、Checker、GuideDoc、docs、Make 和迁移 | 只增加真正的跨组件不变量；单模块细节放入组件脚本，避免陈旧提示字符串成为伪契约。 |
| `run_documentation_regression.py` | 本 `docs/` 信息架构、链接/图片、开发文档详细度、源码分析与动态组件清单 | 新文档加入 REQUIRED；新 stage/UCTool/Checker/GuideDoc/regression 应通过动态盘点要求对应开发文档出现类名或文件名。 |
| `run_environment_setup_regression.py` | Workflow Builder 根 `setup.py`、`.workflow_builder/local.mk`、非交互配置、命令行覆盖和秘密边界 | 为新环境字段测试默认值、持久化、show/check 和非法值。 |
| `run_evaluation_split_regression.py` | 五类评估拆分、JSON store、审批新鲜度、inc run 隔离、候选、部署、备份恢复和报告聚合 | 新 JSON 类型、批准动作、状态转移或 deploy mapping 优先加在这里，必须断言持久化结果与文件哈希。 |
| `run_living_plan_regression.py` | `workflow_implementation_plan.md` 阶段 marker、必需章节、追加幂等与前序不覆盖 | 新阶段或计划章节要有正常追加、同阶段重试、缺 marker、重复 marker 和覆盖前序负例。 |
| `run_requirement_template_contract_regression.py` | requirements manifest/输入 guide 模板对 Tool、Checker、环境、文档、模板和需求追踪的表达能力 | 新需求类别增加正向最小映射与单字段缺失负例，不把某业务名当通用必需项。 |
| `run_review_ui_regression.py` | 控制台 HTTP API、报告筛选/审批/建议/删除、构建设计阅读编辑、工作流树、进度、历史恢复/删除和路径安全 | 前端变化不能只测 DOM；请求 API 后重新读 JSON/YAML/目标文件，同时覆盖 revision 冲突和越界路径 400。 |
| `run_write_boundary_regression.py` | 母 Agent、评估、增量、history 权限守护和 `tmp/` 清理的可写范围 | 新工具可写根或清理规则必须增加允许正例和 `..`/绝对路径/符号链接/无关目录不受影响负例。 |

## 当前 regression Makefile 与显式运行

`regression/Makefile` 的 `all` 当前聚合上面 Make 片段列出的十个目标。`run_builder_runtime_directory_regression.py` 未接入 `all`，可在 Workflow Builder 根用已配置环境的 Python 单独运行：

```bash
python regression/run_builder_runtime_directory_regression.py
```

如果一份脚本是必需交付门禁，正确修改是在 `regression/Makefile` 增 target 并加入 `all`，同时更新本清单；不是仅在文档告诉用户永远手动多跑一条命令。对昂贵、依赖网络/模型或专用硬件的测试，则应保留显式 target 并清楚标注不进入确定性 `all` 的原因。

## 新增回归的代码模式

每份脚本使用 `tempfile.TemporaryDirectory()` 或同等隔离，通过公开 core/UCTool 创建真实产物，再读回文件断言。下面的结构是最小模式，实际脚本应对错误码和持久化状态做具体断言：

```python
with tempfile.TemporaryDirectory() as temporary:
    workspace = Path(temporary)
    create_valid_baseline(workspace)
    report = call_public_core(workspace)
    assert report.ok
    assert (workspace / "expected/file.yaml").is_file()

    break_exactly_one_rule(workspace)
    try:
        call_public_core(workspace)
    except ExpectedContractError as exc:
        assert "STABLE-CODE" in str(exc)
    else:
        raise AssertionError("invalid input unexpectedly passed")
```

`regression/Makefile` 直接执行 Python 脚本；同类测试沿用 `assert`/`main()` 风格。子进程用参数数组、明确的 cwd 和超时，检查返回码并保留有限输出；退出时关闭线程、HTTP 服务或浏览器进程。

## 二次开发验收顺序

1. 先运行修改模块的 `py_compile` 与 YAML/JSON 解析，排除低成本语法失败。
2. 运行上表中责任最接近的一到三份回归，确认新负例旧实现会失败、新实现会通过。
3. 运行 `make regression`，如已知失败使 `all` 提前终止，记录精确断言并单独运行后续 target。
4. 生成一个全新且规模可控的业务工作流，用监督策略观察失败次数、产物时间戳和上下文压缩，不替 Agent 生成子产物。
5. 对生成的子工作流运行自身 `make check`，然后选择对应评估和增量闭环，确认母修改没有只让静态回归通过。

## 继续阅读

完成母工作流修改后，开发者还需要知道“生成的子工作流中哪些组件应怎样继续开发”。请继续阅读[工作流产物二次开发指南](07_generated_workflow_development.md)。
