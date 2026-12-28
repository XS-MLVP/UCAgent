
# 环境、oracle 与场景实现

## 实现路径

1. 对齐实际端口与合同：缺字段报错，不能用默认零补齐。宽度被裁剪时记录语义来源、
   消费者需要、关闭条件和承接位置，不把端口宽度改写为规格。
2. 由 env 绑定实际 DUT，封装 reset 与事务 API；tests 不直接驱动/轮询物理引脚。
   根 conftest.py 负责唯一 fixture 注册，释放顺序为组件/Execution、Backend、DUT。
3. 时序环境使用一个 `Execution` 持有 `XCommClockBackend(dut.GetXClock())`。明确实际时钟
   引脚和采样沿。Execution 独占时序推进，场景通过 Trigger 或组件等待。无时钟 DUT 可在
   Execution 内用 `AsImmWrite()` 配置组合输入，驱动后 `await CombStable()` 求值并采样。
4. 优先复用 Toffee 的 Driver、SamplingMonitor、Scoreboard、Agent 和覆盖组；只有
   通用能力不足才实现自定义组件，说明差异。正常和异常路径都必须释放资源。
5. 从独立模型或性质构造 expected，不读取实际输出来生成 expected，也不照抄 RTL
   同一算法。比较 payload、身份、有效 mask、时序及禁止副作用，不只检查 valid。
   所有断言（`ut_check`、`ut_contract_check`、`assert`）都应锚定独立预期或事件前基准值 `pre`、
   同时核验样本集非空/下界并保证激励可区分正误，避免 `len(set(window)) == 1`、`all([])`
   空集合假通过、`assert (cond, "msg")` 元组永真、裸生成器断言、自比较、恒真
   `ut_contract_check(condition=...)` 与共享可变对象。`condition` 接受 Python `bool` 或 NumPy 布尔标量，不接受数组、容器或计数。
   用 `obs == expected` 检查独立预期，不能用 `obs == obs`。`0 <= len(samples) <= 4` 能检查上界；要求至少采样一次时，下界应为 1。
6. 按身份分别记录 offered、accepted、completed、cancelled 和 outstanding。同拍
   先抓取所有相关通道快照，再更新状态；不能因等待一路响应而漏掉其他 fire。

按合同选能区分两种行为的观察时刻。例如异步复位置于两个有效沿之间，在下一有效沿前确认已生效，并在沿后复核；只在沿后读数无法区分同步与异步。测持续时间要同时观察有效标志和数据，从规定的开始时刻计数到首次退出，设置上界。空闲与有效输出同值时，不能仅凭数据电平判断结束。

独立判据先用手算、规格表或另一种可信方法校准。对可能舍入的数值先覆盖可精确表示的结果，再按合同检查舍入和异常标志。对称性只能补充数值检查：两次都给出同一错误结果也可能满足对称性。

## 端口缺位时仍能复用环境

把规格宽度、当前绑定读数、事务快照分开。独立端口用例按规格检查；环境初始化核对方向、所有权、包装层与本次元数据，采样宽度要与本次绑定一致。不要把首次构建的缺位宽度固化为后续初始化、比较或自检的前提。缺少必要输入、通道或真实接线不一致仍须明确报告。

预期只由规格和合法输入决定。输出裁剪时保留位宽失败，比较仍可观察的字段，缺位单列未证。输出恢复时同一条路径必须自动比较恢复位。自检要能接受合规宽度、检出恢复位单错；只有故障注入对照可以要求出现特定缺口。示例见 `guide_doc/ut_port_width_example.md`。

## 直接可用的 Toffee 接口

用 `UTProject(action="api", symbols=["Bundle.bind", "Bundle.drive", "Bundle.sample", "LogicValue.as_int", "Scoreboard.check"])` 批量查签名，每次最多 6 项。用 `UTProject(action="api")` 列目录。若有 `ports`，可直接用 `UTProject(action="api", topic="ports", section="Bundle")` 读绑定示例。真实接线与比较仍用 `RunToffee` 核验。

`Bundle.bind(dut, {"lhs": "a", "rhs": "b"})` 将事务字段映射到真实端口。输入输出分开绑定；驱动全部输入后在合同指定相位采样。`snapshot = outputs.sample()` 返回快照，整数比较用 `snapshot["sum"].as_int()`；X/Z 须按合同处理，不能静默转零。实际可读宽度与规格要求分别核对。

| 目的 | API 与注意事项 |
|---|---|
| 同步等待输入接受 | `await driver.send(request)`；接受不等于响应完成 |
| 异步流水提交 | `AsyncDriver.submit(request)` 或 `scoreboard.submit(request)` 返回句柄；调用方定义响应义务 |
| 快照观察 | `SamplingMonitor(trigger, capture=...)` 的 `capture` 同步读取不可变快照。把 DUT 写入和 Driver 提交留给驱动路径 |
| 矩阵比较 | 测试或 env fixture 接收 `ut_check`，用 `ut_check("M-RESUME", expected=..., actual=...)` 比较。同一 pytest 节点内每个矩阵 id 复用一个直接比较的 `Scoreboard`，不同节点或 id 分别计数 |
| 关联与结束 | `Scoreboard.bind(execution, ...)` 显式指定 driver、monitor、时钟、匹配方式和响应预算。退出前 `await scoreboard.finish(timeout_cycles=..., observe_cycles=...)` 校验事务守恒 |
| 功能覆盖 | 直接信号按相位绑定给 `Execution(coverage=[...])`；事务快照在唯一消费路径采样。见 `guide_doc/ut_coverage.md` |
| 组件释放 | 独立组件可用 `Execution(backend, drivers=[...], monitors=[...])` 登记。每个组件只登记一次，已绑定的 Scoreboard 由 Execution 先关闭 |

一个 Monitor 的响应流只由一个消费者管理。检查和覆盖使用同一次事务的响应快照，不能分别 recv 抢数据，也不能重新驱动相同输入代替原响应。输入、响应与模型更新所用相位必须一致。
标准握手优先用 Toffee 的 Driver 和 `ReadyValidMonitor`。协议专用的接受条件、字段解码、
多通道关联及独立 expected 由当前 DUT 的环境实现，复用框架的组件生命周期和超时检查。

## 原生 DUT 与 seed

以能独立复现的场景为一个 pytest 节点。独立的定向或随机向量用 `@pytest.mark.parametrize` 分开，逐例建立 DUT、环境和模型初态。FIFO 顺序、流水线并发或历史无关性等检查把必要前序和目标操作放在同一节点，不能依赖其他节点留下的状态。例如验证历史无关性时，先后构造两种前序，分别采样同一目标输入的响应并直接比较；独立的数值正确性另例检查。

在根 fixture 中使用本轮编译的包，每例创建 DUT，在复位或驱动前调用 `toffee_register_dut(dut)`，最后调用 `Finish()`。已有 fixture 若直接返回 DUT 或持有 DUT 的环境，工具可识别其中的实例；需要录制复位在内的完整窗口、或工厂会提前释放实例时，应在推进仿真前显式登记。每个真实用例关联自己的原生构建。

根 `conftest.py` 可用 `pytest_plugins` 登记工程内的 fixture 模块。正常和异常路径都要释放实例，可使用 `finally`、`request.addfinalizer`、上下文管理器或拥有实例的依赖 fixture。工厂按运行条件选择构造器时，用 `RunToffee(targets=["实际使用该 fixture 的节点"])` 核对这个 fixture 返回的原生类、包来源和构建。其他 fixture 或用例自行登记的实例不能代替它。

使用 VCS 原生覆盖时，通过 `DUTClass(*toffee_ut_sim_args(DUTClass, *sim_args))` 构造；同一 fixture 可在其他后端用该调用传递参数。`toffee_ut_sim_args` 由 `RunToffee` 的受管执行提供。

在 fixture 用 `request.config.getoption("toffee_ut_seed")` 读取本轮种子。仅在实际把它传给后端构造器时，追加 `request.node.user_properties.append(("toffee_ut_seed", seed))`，使运行保留 `declared_native_seed`。随机和可比较的试修需要核对这项声明；请求或声明值仍不能单独证明仿真器已采用该种子。以下是 Picker Verilator DUT 的 fixture 示例，导入和构造参数须与实际包匹配：

```python
import pytest

from ut_project.dut.Queue import DUTQueue


@pytest.fixture
def native_dut(request, toffee_register_dut, toffee_ut_sim_args):
    """Own and register this test's DUT before the environment resets it."""
    seed = request.config.getoption("toffee_ut_seed")
    dut = DUTQueue(*toffee_ut_sim_args(DUTQueue, f"+verilator+seed+{seed}"))
    try:
        toffee_register_dut(dut)
        request.node.user_properties.append(("toffee_ut_seed", seed))
        yield dut
    finally:
        dut.Finish()
```

fixture 阶段的 `Check` 核对根 `conftest.py` 的注册、公开名称（含 `@pytest.fixture(name="native_dut")`）以及 fixture 交给用例的对象。`evidence="declaration"`、`cleanup="unverified"` 表示声明已核对，资源释放尚未实测。要证明正常或异常退出后释放了实例，用专门自检观察该实例的 `Finish` 等调用；单凭 pytest teardown 通过无法判断。

遇到 `UT_ENVIRONMENT_INPUTS_MISSING`，按提示补齐工程根 `conftest.py`、`pytest.ini`、环境源码或测试路径；`UT_ENVIRONMENT_INCOMPLETE` 表示环境源码仍有占位实现。根 `conftest.py` 要注册名为 `env` 的 fixture。遇到 `UT_ENVIRONMENT_FIXTURE_MISSING` 或 `UT_ENVIRONMENT_FIXTURE_EMPTY`，检查注册名并向用例提供实际事务环境。遇到 `UT_ENVIRONMENT_INTERACTION`，在环境源码中接通适用的驱动、观察与比较或组合求值路径。

启用 Mock 时，在根 `conftest.py` 直接注册或通过 `pytest_plugins` 引入公开名含 `mock`（不区分大小写）的 fixture，例如 `mock_bus`。`UT_MOCK_FIXTURE_ROOT_MISSING` 时先补齐根 `conftest.py`；`UT_MOCK_FIXTURE_MISSING` 时核对注册方式和名称；`UT_MOCK_FIXTURE_EMPTY` 时让 fixture 返回或交出已实现的替身对象。修复后调用 `Check`；已有相关用例时，用 `RunToffee(targets=["<精确 nodeid>"])` 验证实际交互。

## 完整用例示例

以下是已经完成的场景文件形状；env 的方法和 Response 字段必须由本次真实合同
定义，不是插件预设的 DUT API。将其替换为当前 DUT 的事务，不另建演示设计。

```python
"""Check two accepted entries against the independent input history."""

from types import SimpleNamespace

import pytest
from toffee import ScoreboardMismatch


def check_resume(ut_check, accepted, responses):
    """Match every dequeued identity and value against the accepted FIFO history."""
    observed = [(item.uid, item.payload) for item in responses]
    ut_check("M-RESUME", expected=accepted, actual=observed)


@pytest.mark.selftest
@pytest.mark.envcheck
def test_resume_comparison(ut_check):
    """Reject reordered and duplicated responses even when the count is correct."""
    accepted = [(0, 0x12), (1, 0xA7)]
    first = SimpleNamespace(uid=0, payload=0x12)
    second = SimpleNamespace(uid=1, payload=0xA7)
    check_resume(ut_check, accepted, [first, second])
    wrong_id = SimpleNamespace(uid=1, payload=first.payload)
    wrong_data = SimpleNamespace(uid=second.uid, payload=first.payload)
    for wrong, field in (([wrong_id, second], "[0][0]"), ([first, wrong_data], "[1][1]"),
                         ([second, first], "[0][0]"), ([first, first], "[1][0]")):
        with pytest.raises(ScoreboardMismatch, match="M-RESUME") as rejected:
            check_resume(ut_check, accepted, wrong)
        assert rejected.value.differences[0].path == field


@pytest.mark.scenario("Q-BACKPRESSURE")
async def test_order_after_backpressure(env, ut_check):
    """Exercise a legal pause, compare each response and settle all obligations."""
    await env.reset()
    accepted = []
    for uid, value in enumerate([0x12, 0xA7]):
        await env.offer(uid=uid, payload=value)
        accepted.append((uid, value))
    await env.backpressure(cycles=3)
    responses = [await env.receive(timeout_cycles=20) for _ in accepted]
    check_resume(ut_check, accepted, responses)
    await env.finish(timeout_cycles=40, observe_cycles=2)
```

上例的 `offer` 在真实接受后返回，`receive` 返回不可变快照。仅 FIFO 合同要求按此顺序比较。允许乱序时按合同身份配对；固定时序按输入划分窗口，保留静默拍；允许等待或取消时只核对相应的时间界限和终态。

不能用“等到结果等于 expected 才读”的轮询选择有利样本；应在合同规定时刻读取首个
响应。`finish` 不得自动补响应、复位或发出尚未授权的计划来清债。

## 自检与验收

先按规格独立核对合规样本的输入、响应内容和有效时刻。保留这份正例，用同一输入和观察窗口，从正例快照派生反例。两者都从功能测试的解码、过滤或汇总之前送入，先验证正例通过，再核对反例的首错位置，不能把 setup error 当成检出。
按合同选择单一偏差：错字段、错身份、丢失、重复或接受后不完成。逐笔对应时可保持总数不变而交换归属；固定时刻返回时可保持内容不变而移动响应。零接受、允许的等待或乱序也按约定核对。

关键功能和引理 CK 共用上述方法：固定输入和预期，复用实际比较器，核对拒绝反例的具体字段。不要直接改汇总布尔值或另写一个简化断言。环境阶段之后才实现的比较器随用例一起自检，同一判据可复用已有对照。

例如要求立即保持时，事件前实际值为 0，恢复后应输出 1。让正例和反例只差暂停首拍：`0 → [0] → 1` 应通过，`0 → [1] → 1` 应在首拍保持检查处失败。正例被拒绝时查解码是否误把暂停拍当成下一笔数据；反例漏过时查跨沿比较是否进入断言。允许延迟生效时按合同窗口选样。

自检使用 `@pytest.mark.selftest`，其结果不计入 DUT 功能覆盖；模块实现自检归其 tests，
真正共享自检归 shared/tests。
分阶段验收另按测试目标加标记：环境自检 `@pytest.mark.envcheck`，独立模型自检
`@pytest.mark.modelcheck`，上游替身自检 `@pytest.mark.mockcheck`；真实 DUT 基础事务
API 用例 `@pytest.mark.api`，约束随机场景 `@pytest.mark.random` 并保留实际 seed 接线。
这些标记只能分类真实执行节点，不能自动证明已检查语义或原生构造器用了请求 seed。
分批 Mock 自检时，让测试文件名或用例名能识别完整组件名，例如 `mock_bus.py` 对应
`test_mock_bus`。`test_mock_ab` 不覆盖另一个名为 `mock_a` 的组件。只计本任务 seed 的结果。
辅助覆盖组显式 `capture=False`，这样自检期间仍能做局部采样和断言。通过 `report()` 检查
局部命中，通过同次 `RunToffee` 的功能覆盖 JSON 核对自动汇总的组。

删除初始占位 `assert False, "Not implemented"`。先定向 `RunToffee(targets=[...])`，
再用 `RunToffee()` 完整选择回归；编译、目录或静态审计通过不代替真实仿真和比较。
