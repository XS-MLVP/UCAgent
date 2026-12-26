
# 在真实 DUT 上跑通一笔基本事务

从验证规格选一个已有的 active 场景，优先使用事务 API 阶段交接的合法输入、独立预期和完成条件。
检查已有节点和 `UTProject(action="runs")`。已有适用的 API 结果就复核它；缺少用例时只新增一个节点。
本阶段不遍历其他接口，不展开参数矩阵。其余场景和未比较的 planned 项留给分批实现。

## 一笔队列事务

假设场景 `S1` 的 `M1` 要求队列原样返回接收的身份和数据。示例文件为 `tests/test_basic_api.py`。
把路径、ID、方法和周期预算换成本工程的实际约定。沿用根 `conftest.py` 的 `env`，
其原生 fixture 在复位前调用 `toffee_register_dut(dut)`，退出时释放本例实例。接线见 `guide_doc/ut_environment.md`。

```python
import pytest


@pytest.mark.api
@pytest.mark.scenario("S1")
@pytest.mark.asyncio
async def test_basic_api(env, ut_check):
    """Check the first response against one independently specified input."""
    await env.reset()
    expected = (7, 0x35)
    await env.offer(uid=7, payload=0x35, timeout_cycles=8)
    response = await env.receive(timeout_cycles=12)
    ut_check("M1", expected=expected, actual=(response.uid, response.payload))
    await env.finish(timeout_cycles=8, observe_cycles=2)
```

这里 `offer` 等到实际接受，`receive` 取首个合同响应，`finish` 检查无欠账和额外响应。
不能轮询到数据等于预期才取样，也不能用复位清债。组合逻辑按规定稳定时刻比较。
沿用真实场景的独立判据。用 `ut_check` 时只引用本场景对应的矩阵 ID，不能为套用示例虚构条目。

## 如何核对本次事务

在测试正文或其调用的环境方法中驱动已登记实例的输入，再从同一实例读取输出。
把响应直接传给 `ut_check` 的 `actual` 或用普通 `assert actual == expected` 比较。
预期从合同和已接受输入独立计算。只登记实例、在 fixture 初始化时读写、丢弃响应后比较常量，
或让响应同时充当预期，都不能证明事务正确。

托管运行按节点记录驱动、采样和比较的顺序。若缺少记录，先把采样和比较放在同一测试调用线程，
将环境返回的响应保存为局部变量，再直接比较并定向重跑。遇到外部跟踪器、跨线程采样或动态生成代码
导致无法记录时，保留日志并报告环境限制。仍须人工核对独立判据、时序、握手与收尾。

## 定向验收

1. 缺少当前证据时调用 `RunToffee(targets=["tests/test_basic_api.py::test_basic_api"])`。参数化节点保留完整参数 ID。沿用任务 seed。
2. 核对本次 run、nodeid、call 结果、场景和本 DUT 原生构建。工具执行完成仍需核对测试判定。修复设施或用例后定向复验受影响节点。
3. 正确用例稳定暴露 RTL 违约时保留 FAIL。按 `guide_doc/ut_waveform.md` 用 WaveInfo 对每个失败节点核对同一 run 的信号和时间窗口。按 `guide_doc/ut_results.md` 发布关联该场景 confirmed 要求的 open RTL CASE。未确认、缺证据或设施错误仍阻塞。
4. 工件缺失时保留运行目录，恢复原件或用同一 seed 定向重跑所列完整节点。无法确定全量运行的节点时，重新执行 `RunToffee(refresh=true)`。
5. 有当前执行证据后再调用 `Check`。所有当前非自检 API 节点都要通过或满足 `guide_doc/ut_stages.md` 的失败证据条件。记录实际结果后提交本阶段，无需另跑全量或补覆盖。
