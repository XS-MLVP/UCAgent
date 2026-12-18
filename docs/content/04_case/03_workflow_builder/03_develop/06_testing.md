# 母工作流二次开发测试与回归

本篇说明如何为 Workflow Builder 母工作流编写、筛选和运行测试。完整跑一遍大模型生成流程耗时很长，因此修改母代码后应先用确定性回归把协议与逻辑错误拦截在本地，再用少量真实业务运行验证母 Agent 行为和生成产物，避免把每次完整生成当成基础单测。

## 二次开发目标

改完代码后，根据受影响的责任域挑出最小回归集，为新修的缺陷补上“修前失败、修后通过”的 fixture，把新脚本挂进 regression Makefile，并记录范围外的既有失败。测试应直接校验母模块的输入、输出、边界和当前规范，手工去修测试工作区无法替代确定性验证。

## 母工作流修改入口

测试入口为根 `make regression` 和 `regression/Makefile`。各回归脚本直接调用母生成器或评估控制 core，在临时 workspace 中检验输出产物。涉及 UCAgent import 的测试走项目 venv；需要做真实流程验证时，另建独立业务根并通过监督策略观察母工作流能否自行产出正确结果。

## 回归入口

从 UCAgent 源码根目录进入示例目录，并使用已安装依赖的 Python 环境。路径配置见[安装与环境问题](../04_q_and_experience/01_installation_and_environment.md)。

```bash
cd examples/workflow_builder
make configure-check
make regression
```

`regression/` 下的脚本覆盖构建设计、交付规范、写入边界、评估拆分、增量控制、控制台和生成器行为。修改后先跑最相关的脚本，再跑总入口。

## 分层测试

1. **语法测试**：Python 编译、YAML/JSON 解析、Makefile dry run。
2. **单元测试**：纯函数、schema 校验、路径处理、状态转换和序列化。
3. **组件回归**：用固定 test_data 跑单个生成器并校验产物。
4. **协议回归**：工具、Checker、GuideDoc、config 和环境设施之间的一致性。
5. **真实工作区验证**：选一个小业务跑关键阶段，观察重试次数、耗时和最终产物。

## 测试数据原则

fixture 要尽量小、稳定，且一次只暴露一个错误，不依赖公网、模型随机输出、当前用户名或本机绝对路径。负向样例每次只破坏一条目标规则；涉及外部命令时用白名单和可检测的跳过条件，并在报告里把“未安装”和“测试失败”分开记录。

## 文档回归

`run_documentation_regression.py` 负责校验规定文件、相对链接、图片和指定内容。它会把固定清单 `DOCUMENTED_MAKE_TARGETS` 与 Makefile 做比对，而不会从中英文快速启动页自动抓取所有命令。新增示例时，核对中英文文档的工作目录与参数，用 `make -n` 确认目标展开，并按需同步清单。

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

跑真实流程时，记下每个阶段的起止时间、失败次数、Checker 消息和产物变化。如果某个阶段跑得很慢，先看是否还在产生有效工具调用，确认是母工作流本身的问题再去改规则。监督 Agent 只做观察和排查，不要替子工作流手写产物，否则就测不出真实链路。

收工前跑一遍 `git diff`，确认没有把工作区产物、`.ucagent` 历史、`tmp/`、本地配置或浏览器 profile 带进提交。

## regression Makefile 代码分析与结构

`regression/Makefile` 把每类协议测试拆成独立 target，并汇总到 `all`。根 Makefile 的 `regression` 目标会传入当前 `PYTHON`（默认是 `$(UCAGENT_VENV)/bin/python`，也可通过本地配置或 Make 命令行覆盖）。

```make
all: contract stability checker_descriptions requirement_templates \
     living_plan write_boundaries evaluation_split review_ui \
     documentation environment_setup

contract:
	cd $(ROOT) && PYTHONPATH="..." $(PYTHON) regression/run_delivery_contract_regression.py
```

所有 target 都从 Workflow Builder 根执行，保持相对 test_data 和模块路径一致。新增回归脚本后记得加到 `.PHONY` 和 `all`，否则跑 `make regression` 时会漏掉。依赖 UCAgent 模块的脚本需要用传入的 venv Python，纯文档脚本也可以统一用同一个解释器。

## delivery contract 回归

`run_delivery_contract_regression.py` 覆盖面最广：它构造 workflow build 数据、生成完整工作流，并逐项检验固定交付物、Make 目标、config、环境、文档、工具、Checker 和运行规范。这最容易揪出破坏整体结构的新模板；由于断言数量很多，报错时先定位到具体条目的规范，不要随手改预期字符串敷衍过去。

该脚本还会检查初始任务是否使用 `PathList` 等真实工具，并核对“禁止调用不存在的 ListFiles”提示（当前 `config.yaml` 保留了这条提示）。修改任务文案时先弄清这些断言的用意，别把字面措辞误当成工具调用证据。

## stability 与 living plan 回归

`run_builder_stability_regression.py` 检查重复构建、已有文件策略与生成结果稳定性。针对基于哈希的工具生成状态，分别验证首次创建、`create_only` 跳过、`refresh_scaffold` 刷新未改骨架以及拒绝覆盖被改动的文件。

`run_living_plan_regression.py` 验证实现计划的阶段标记、追加幂等性和前序内容保护。新增阶段名或标记语法时，补充对应 fixture，确保后阶段无法覆写前阶段的“问题与处理”。

## Checker 与 requirements 回归

`run_checker_description_regression.py` 在生成 Checker 后直接导入类并校验说明，用来提前拦截 UCAgent 报 `No description provided` 的问题。运行环境要求安装了项目依赖的 Python 3.11+；排查时先排除解释器或导包问题，再看 Checker 业务规则。

`run_requirement_template_contract_regression.py` 验证需求模板能否准确表达可复用模板、工具、Checker、环境和文档要求。调整 guide 模板或 manifest schema 时，为新字段补齐正向示例和缺字段负向示例。

## 写入边界与评估拆分回归

`run_write_boundary_regression.py` 验证工作区初始化、history 权限恢复、`tmp/` 清理以及越界写入拦截。扩充清理逻辑时，验证它不会误删 `eval/`、`res/`、`input/`、当前 inc run 或 change history。

`run_evaluation_split_regression.py` 覆盖 tools/checkers/flow/env 职责拆分、JSON store、审批、增量 run、候选部署与报告聚合。它不启动高成本的模型流程，而是用固定工作区和直接工具调用验证控制逻辑。

## 控制台回归代码模式

`run_review_ui_regression.py` 在临时端口起本地服务，通过 HTTP 请求测试 meta、state、设计文件、结构编辑、审批、建议、历史恢复和删除，并主动拿符号链接和 `../` 越界路径发请求以确认返回 400。

```python
for unsafe_path in ("workflow%2Fconfig-link.yaml", "workflow%2F..%2Feval%2Fsummary.json"):
    try:
        request_json(base_url, f"/api/design-files/{unsafe_path}")
    except HTTPError as exc:
        assert exc.code == 400
    else:
        raise AssertionError(f"unsafe preview unexpectedly passed: {unsafe_path}")
```

脚本直接用 Python HTTP 客户端测试本地 API，不启动浏览器，退出时顺手关掉服务和线程；如果另外开了浏览器手工验证，先关浏览器再清理 profile。

## 如何编写单一变量 fixture

先搭一个最小合法基线，再复制一份并只改目标字段。比如测 reference 不能写目录时，valid spec 用 `reports/result.json`，invalid spec 只把它改成 `reports/`。不要一次既删 stage name、又改错 template、还塞绝对路径，否则分不清到底触发了哪条规则。

负向测试尽量断言具体的错误码或关键字段，别只写一句“抛出了异常”；正向测试则核对实际文件内容、注册项或哈希，而不仅是“函数没报错”。

源码模式：`regression/run_write_boundary_regression.py` 等脚本都采用临时工作区、显式调用和落盘断言：

```python
with tempfile.TemporaryDirectory() as temporary:
    workspace = Path(temporary) / "workspace"
    workspace.mkdir()
    result = operation(workspace)
    assert result["ok"] is True
    assert (workspace / "expected/file.json").is_file()
    assert not (Path(temporary) / "escaped.json").exists()
```

临时目录隔离开本机状态并在结束后清理；同时断言“该生成的文件存在”和“不该生成的文件不存在”，才能验证写入边界。调试需要保留失败产物时，可通过显式环境变量指定保留目录，默认回归保持仓库干净。

## Tool 测试设计

每个 Tool 至少覆盖 spec validation、source compile/import、参数模型、正常调用、边界调用、失败结构、路径逃逸和重复运行。涉及外部程序时用可控的小命令、超时和临时 cwd；涉及网络拉取的工具把下载器与解析逻辑拆开，回归时用本地响应 fixture，不依赖公网。

测生成器时还要兼顾 config 注册和 generation state：改过既有文件后重跑生成，确认 `create_only` 保留源码、`refresh_scaffold` 拒绝修改过的文件、显式 `force_replace` 正常替换；批量生成多个工具时核对注册项没有漏项或重复。

## Checker 测试设计

Checker 的每条业务规则都需要正向和单一负向证据。先验证类可导入、继承 `Checker`、description 及 `do_check()` docstring 非空且构造参数对齐，再跑 direct 测试；预期不合法的输入返回 `(False, evidence)`。

按类型补充覆盖：命令 Checker 测白名单拒绝、预期返回码、非预期返回码和超时；文件 Checker 测相对路径、绝对路径、`..`、符号链接和缺失文件；结构 Checker 测顶层类型、字段类型、缺字段和边界值。

## GuideDoc 与 config 测试设计

GuideDoc 测试覆盖显式 section id、旧标题映射、缺失章节、重复章节、marker、有效正文长度和注册（注意用户文档的代码块不计入正文长度）。生成后读回 Markdown，核对里面的命令和路径是否与实际 Makefile/config 对得上。

config 测试覆盖未知 placeholder、双花括号、循环覆盖、父流程路径泄漏、目录 file contract、未来 reference、未知 Checker、参数不匹配和阶段衔接。YAML 能解析只是底线，之后还需跑通静态 config checker。

## 增量与版本管理测试设计

在临时 workspace 初始化 eval 文件和两个正式文件，创建批准、启动 run、暂存候选并部署，然后断言正式和备份哈希、`applied_changes`、run ID 及批准映射。接着可以模拟第二个文件替换失败，检查第一个文件能否回滚；再分别测恢复会备份当前版本、列表隐藏保留备份、归档删除保留元数据。

部署后回归失败与部署中途回滚建议分开测：前者用固定失败/成功脚本模拟在新 attempt 里修好，后者和超授权/外部阻塞一起验证报告与真实回执确实把本轮标记为失败或阻塞。

## 从缺陷到回归的完整例子

问题：config generator 放过了 `reference_files: [docs/]`。修复流程是：先写一个最小 invalid spec，确认旧代码确实漏放；在 `_file_contract_errors()` 加上具体文件检查并断言报错带出字段位置；再加一条 valid 文件路径保证没有误报；最后依次跑通 config 组件回归、delivery contract、evaluation split 和真实生成工作流的 `make check`。

同时更新文档，讲清楚为什么不能把目录写成 reference、怎样列出明确存在的文件以及为什么不能提前引用未来产物。这样回归锁住机制，文档指导 Agent，评估规则也能扫描出历史遗留问题。

## 性能与真实性

确定性回归不调用模型，尽量控制在秒级跑完；真实业务测试则用来观察 Agent 是否理解任务、是否卡在重复失败以及最终产物质量，两者各司其职、互不替代。想给真实流程提速，可以采用批量生成后集中检查、收紧读取预算和并行独立工具，但不要由监督者代写产物。

测试报告写清执行命令、Python 解释器、返回码和已知失败。如果整套回归因某个既有问题提前停下，把剩余 target 单独跑完并写明各自结果，避免笼统写“回归失败”或“全部通过”。

## 回归扩展规则

新增组件时优先把用例并入职责相近的现有 target；只有形成独立协议、运行成本或依赖边界时才单开 target。新 target 挂进 `all`，使用传入解释器、隔离工作区，并在 README 里写明它保护的范围。删掉某个功能时，把失去对象的旧断言也一并清掉，别让陈旧测试拖着实现保留无用文字。

## 现有回归脚本完整目录

下表对应 `regression/run_*regression.py` 的实际脚本。新增回归用例时，先找职责最接近的脚本放进去，实在归不进去再新建脚本。

| 脚本 | 保护的母工作流规范 | 扩展方法 |
| --- | --- | --- |
| `run_builder_runtime_directory_regression.py` | 验证 `config.common.agent.loop_settings`、拒绝未限定的配置，以及 Builder 自动创建 `.workflow/tool_tests/logs` | 涉及目录或循环配置时，在隔离工作区验证生成 YAML 和实际路径。 |
| `run_builder_stability_regression.py` | 限制命令、计划追加、GuideDoc 规范、Tool 生成安全和重复构建稳定性 | 修改已有文件策略、哈希、路径或详细度逻辑时，比较首次、重跑与源码漂移。 |
| `run_checker_description_regression.py` | 生成 Checker 的类 description、方法 docstring、import 和基本运行协议 | 新增 renderer/rule type 时生成该类型并真实 import，防止再出现 `No description provided` 运行失败。 |
| `run_delivery_contract_regression.py` | 从中心设计到完整子工作流的广泛交付规范：骨架、config、Tool、Checker、GuideDoc、docs、Make 和迁移 | 只增加真正的跨组件不变量；单模块细节放入组件脚本，避免陈旧提示字符串成为伪规范。 |
| `run_documentation_regression.py` | 本 `docs/` 信息架构、链接/图片、开发文档详细度、源码分析与动态组件清单 | 新文档加入 REQUIRED；新 stage/UCTool/Checker/GuideDoc/regression 通过动态检查确保对应开发文档出现类名或文件名。 |
| `run_environment_setup_regression.py` | Workflow Builder 根 `setup.py`、`.workflow_builder/local.mk`、非交互配置、命令行覆盖和秘密边界 | 为新环境字段测试默认值、持久化、show/check 和非法值。 |
| `run_evaluation_split_regression.py` | 五类评估拆分、JSON store、审批新鲜度、inc run 隔离、候选、部署、备份恢复和报告聚合 | 新 JSON 类型、批准动作、状态转移或 deploy mapping 优先加在这里，同时断言持久化结果与文件哈希。 |
| `run_living_plan_regression.py` | `workflow_implementation_plan.md` 阶段 marker、必需章节、追加幂等与前序不覆盖 | 新阶段或计划章节要有正常追加、同阶段重试、缺 marker、重复 marker 和覆盖前序负例。 |
| `run_requirement_template_contract_regression.py` | requirements manifest/输入 guide 模板对 Tool、Checker、环境、文档、模板和需求追踪的表达能力 | 新需求类别增加正向最小映射与单字段缺失负例，不把某业务名当通用必需项。 |
| `run_review_ui_regression.py` | 控制台 HTTP API、报告筛选/审批/建议/删除、构建设计阅读编辑、工作流树、进度、历史恢复/删除和路径安全 | 前端变化不能只测 DOM；请求 API 后重新读 JSON/YAML/目标文件，同时覆盖 revision 冲突和越界路径 400。 |
| `run_write_boundary_regression.py` | 母 Agent、评估、增量、history 权限守护和 `tmp/` 清理的可写范围 | 新工具可写根或清理规则增加允许正例和 `..`/绝对路径/符号链接/无关目录不受影响负例。 |

## 当前 regression Makefile 与显式运行

`regression/Makefile` 的 `all` 目前聚合上面列出的十个目标。`run_builder_runtime_directory_regression.py` 暂未加入 `all`，可在 Workflow Builder 根用配好环境的 Python 单独运行：

```bash
python regression/run_builder_runtime_directory_regression.py
```

如果某个脚本是必过的交付门禁，应把它正式加进 `regression/Makefile` 的 `all` 并同步更新本清单，而不是靠文档提醒人工多敲一条命令。耗时高、依赖网络/模型或需要专用硬件的测试，则保留独立 target 并写明不进 `all` 的原因。

## 新增回归的代码模式

每个脚本用 `tempfile.TemporaryDirectory()` 做隔离，通过公开 core/UCTool 跑出真实产物，再读回文件做断言。下面是最简骨架，实际脚本要对错误码和持久化状态做精确断言：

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

`regression/Makefile` 直接执行 Python 脚本，新脚本沿用 `assert`/`main()` 风格即可。调用子进程时传入参数数组、明确 cwd 和超时，检查返回码并截断输出；退出前记得清理线程、HTTP 服务或浏览器进程。

## 二次开发验收顺序

1. 先对修改模块跑 `py_compile` 和 YAML/JSON 解析，排掉低级语法错误。
2. 跑上表中最相关的 1–3 个回归脚本，确认新负例在旧实现上失败、在新实现上通过。
3. 跑 `make regression`；如果因已知问题提前中断，记下精确断言并单独补跑其余 target。
4. 用一个规模可控的全新业务生成子工作流，通过监督策略观察失败次数、产物时间戳和上下文压缩情况，不替 Agent 手写产物。
5. 在生成的子工作流里跑通它自己的 `make check`，再配合相应的评估与增量闭环，确认母代码改动不仅过了静态回归，在真实生成里也有效。

## 继续阅读

改完母工作流后，还需要知道“生成的子工作流里哪些组件该怎么继续开发”。请继续阅读[工作流产物二次开发指南](07_generated_workflow_development.md)。