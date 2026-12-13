"""Verify the complete unsigned result, including the carry boundary."""

import pytest
from toffee import ClockCycles, CombStable, Execution, XCommClockBackend

CATEGORIES = ('basic', 'cin', 'bit63', 'carry')


@pytest.mark.asyncio
@pytest.mark.scenario("S1")
@pytest.mark.parametrize("a,b,cin", [(100, 200, 0), (100, 200, 1), (1 << 63, 0, 0), ((1 << 64) - 1, 0, 1)])
async def test_addition(native_dut, verify, a, b, cin):
    """Apply a basic vector or a vector that distinguishes bit 63 from carry-out."""
    dut = native_dut
    for pin in (dut.a, dut.b, dut.cin):
        pin.AsImmWrite()
    async with Execution(XCommClockBackend(dut)):
        dut.a.value, dut.b.value, dut.cin.value = a, b, cin
        await CombStable()
        await ClockCycles(dut.GetXClock(), 1)
        expected = a + b + cin
        category = "carry" if expected >> 64 else "bit63" if expected >> 63 else "cin" if cin else "basic"
        verify((dut.sum.value, dut.cout.value), (expected & ((1 << 64) - 1), expected >> 64), category)
