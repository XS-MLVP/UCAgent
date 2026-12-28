"""Check each Mux selector over every input pattern."""

import pytest
from toffee import ClockCycles, CombStable, Execution, XCommClockBackend

CATEGORIES = ('sel0', 'sel1', 'sel2', 'sel3')


@pytest.mark.asyncio
@pytest.mark.scenario("S1")
@pytest.mark.parametrize("select", range(4))
async def test_select(native_dut, verify, select):
    """Check the selected bit, exercising both values and unrelated inputs."""
    dut = native_dut
    for pin in (dut.in_data, dut.sel):
        pin.AsImmWrite()
    async with Execution(XCommClockBackend(dut)):
        dut.sel.value = select
        for inputs in range(16):
            dut.in_data.value = inputs
            await CombStable()
            await ClockCycles(dut.GetXClock(), 1)
            verify(dut.out.value, (inputs >> select) & 1, f"sel{select}")
