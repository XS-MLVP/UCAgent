"""Check a single pulse, a held key, and reset through the public interface."""

import pytest
from toffee import ClockCycles, Execution, FallingEdge, RisingEdge, XCommClockBackend

CATEGORIES = ('release', 'held')


@pytest.mark.asyncio
@pytest.mark.scenario("S1")
@pytest.mark.parametrize("held", [False, True], ids=["release", "held"])
async def test_key_press(native_dut, verify, held):
    """A press triggers once; neither release nor continued hold may retrigger."""
    category = "held" if held else "release"
    dut = native_dut
    for pin in (dut.reset, dut.key_in):
        pin.AsImmWrite()
    dut.InitClock("clk")
    async with Execution(XCommClockBackend(dut)):
        dut.reset.value, dut.key_in.value = 1, 1
        await ClockCycles(dut.clk, 1)
        verify(dut.pulse_out.value, 0)
        await FallingEdge(dut.clk)
        dut.reset.value, dut.key_in.value = 0, 0
        await RisingEdge(dut.clk)
        verify(dut.pulse_out.value, 1)
        await FallingEdge(dut.clk)
        dut.key_in.value = int(not held)
        for _ in range(4):
            await RisingEdge(dut.clk)
            verify(dut.pulse_out.value, 0, category)
