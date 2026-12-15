
# 端口裁剪与恢复：独立检查规格、接线和算术

适用于无时钟、无握手、稳定后立即可读的无符号加法器。例中要求 `a`、`b`、`sum` 为 64 位，`cin`、`cout` 为 1 位。替换端口、规格宽度、checkpoint 和场景 ID；不要把当前输出宽度当成规格宽度。根 fixture 按 `guide_doc/ut_environment.md` 提供已登记、逐例释放的 `native_dut`。

端口测试只按规格判断。环境每次绑定从实际端口取宽度，采样时核对两者是否一致。即使端口缺位也要检查其余可见位和独立进位；恢复后自动比较最高位。以下是环境层代码。多个操作共享环境时，在 fixture 中持有同一个 Execution，不要嵌套进入。

```python
"""One independent unsigned addition per registered DUT."""

from toffee import Bin, Bundle, CombStable, CoverGroupDef, CoverPointDef, Execution, Scoreboard, XCommClockBackend


CARRY = CoverGroupDef("add", (
    CoverPointDef("cout", {"low": Bin.values(0), "high": Bin.values(1)}, description="C-CARRY"),
))


class AdderEnv:
    """Own the input pins and observe both outputs together."""

    def __init__(self, dut, coverage):
        """Bind each port once; the fixture owns the native DUT."""
        self.dut = dut
        self.coverage = coverage
        self.inputs = Bundle.bind(dut, {"a": "a", "b": "b", "cin": "cin"})
        self.outputs = Bundle(sum=dut.sum, cout=dut.cout)
        self.sum_width = self.outputs.sample()["sum"].width
        for pin in self.inputs.values():
            pin.AsImmWrite()

    def check_widths(self):
        """Report missing bits separately from functional comparisons."""
        snap = self.outputs.sample()
        assert (snap["sum"].width, snap["cout"].width) == (64, 1)

    async def check_add(self, *, a, b, cin):
        """Check the first stable response; carry always comes from bit 64."""
        for name, value, width in (("a", a, 64), ("b", b, 64), ("cin", cin, 1)):
            if type(value) is not int or not 0 <= value < (1 << width):
                raise ValueError(f"invalid {name}: {value!r}")
        expected = a + b + cin
        backend = XCommClockBackend(self.dut)
        try:
            async with Execution(backend):
                self.inputs.drive({"a": a, "b": b, "cin": cin})
                await CombStable()
                snap = self.outputs.sample()
                word = snap["sum"]
                assert word.width == self.sum_width, "output width changed during the transaction"
                actual = (word.as_int(), snap["cout"].as_int())
                self.coverage.sample({"cout": actual[1]})
                expected_sum = expected & ((1 << 64) - 1)
                Scoreboard("add").check(expected=(expected_sum, expected >> 64), actual=actual)
                return actual
        finally:
            backend.close()
```

按工程布局把 `CARRY` 放入覆盖模块并在根 `conftest.py` 引入它和 `AdderEnv`。追加以下 fixture。真实 DUT 组使用默认的正式采集；自检辅助组用 `capture=False`。

```python
@pytest.fixture
def env(native_dut):
    """Provide the public transaction interface for one real case."""
    return AdderEnv(native_dut, CARRY.instantiate("adder"))
```

以下用例假定已登记 `S1`。位宽检查必须与事务检查一起保留。缺位时，即使期望高位恰为零、数值相等，也不能据此宣称高位已验证。真实场景保留异常；单错误自检仅在实际比较位置捕获预期的 `ScoreboardMismatch`。

```python
"""Check the interface and the arithmetic independently."""

import pytest


@pytest.mark.scenario("S1")
def test_output_widths(env):
    """The specification requires a full sum and a separate carry."""
    env.check_widths()


@pytest.mark.api
@pytest.mark.asyncio
@pytest.mark.scenario("S1")
@pytest.mark.parametrize("a,b,cin", [(2, 3, 0), (2, 3, 1), (1 << 63, 0, 0), ((1 << 64) - 1, 0, 1)])
async def test_add(env, a, b, cin):
    """Check ordinary sums, the highest sum bit and the carry boundary."""
    await env.check_add(a=a, b=b, cin=cin)
```
