"""Compare arithmetic and comparison cases against independent numeric results."""

import struct

import pytest
from toffee import ClockCycles, CombStable, Execution, XCommClockBackend

CATEGORIES = ('add', 'multiply', 'divide', 'compare', 'underflow', 'overflow')


def binary32(number):
    """Encode the reference value as IEEE-754 binary32."""
    return int.from_bytes(struct.pack(">f", number), "big")


@pytest.mark.asyncio
@pytest.mark.scenario("S1")
@pytest.mark.parametrize("op,left,right,expected", [
    (0, 1.5, 2.25, 3.75), (0, -1.0, 1.0, 0.0),
    (1, -2.5, 4.0, -10.0), (1, 0.5, 0.25, 0.125),
    (2, 6.0, 2.0, 3.0), (2, 1.0, 2.0, 0.5),
    (3, 1.0, 2.0, 0.0), (3, 2.0, 1.0, 0.0), (3, -1.0, -1.0, 0.0),
])
async def test_operation(native_dut, verify, op, left, right, expected):
    """Verify the payload, exception flags, and comparison outputs."""
    dut = native_dut
    for pin in (dut.a, dut.b, dut.op):
        pin.AsImmWrite()
    async with Execution(XCommClockBackend(dut)):
        dut.a.value, dut.b.value, dut.op.value = binary32(left), binary32(right), op
        await CombStable()
        await ClockCycles(dut.GetXClock(), 1)
        flags = (left > right, left < right, left == right) if op == 3 else (0, 0, 0)
        verify((dut.result.value, dut.overflow.value, dut.underflow.value,
                dut.gt.value, dut.lt.value, dut.eq.value), (binary32(expected), 0, 0, *flags), CATEGORIES[op])


@pytest.mark.asyncio
@pytest.mark.scenario("S1")
@pytest.mark.parametrize("op,a,b,expected_flags", [
    (1, 0x00800000, 0x00800000, (0, 1)),  # The product rounds below binary32.
    (2, 0x00800000, 0x7F7FFFFF, (0, 1)),
    (2, 0x7F7FFFFF, 0x00800000, (1, 0)),
])
async def test_range_flags(native_dut, verify, op, a, b, expected_flags):
    """Check underflow and overflow for operands with opposite range limits."""
    dut = native_dut
    for pin in (dut.a, dut.b, dut.op):
        pin.AsImmWrite()
    async with Execution(XCommClockBackend(dut)):
        dut.a.value, dut.b.value, dut.op.value = a, b, op
        await CombStable()
        await ClockCycles(dut.GetXClock(), 1)
        verify((dut.overflow.value, dut.underflow.value), expected_flags,
               "overflow" if expected_flags[0] else "underflow")
