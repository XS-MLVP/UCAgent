"""Verify the complete unsigned result, including the carry boundary."""

import pytest
from toffee import CombStable, Execution, XCommClockBackend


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
        expected = a + b + cin
        verify((dut.sum.value, dut.cout.value), (expected & ((1 << 64) - 1), expected >> 64))
