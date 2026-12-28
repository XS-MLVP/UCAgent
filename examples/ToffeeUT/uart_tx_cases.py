"""Observe UART frames and check FIFO saturation through the public pins."""

import pytest
from toffee import ClockCycles, Execution, FallingEdge, XCommClockBackend

CATEGORIES = ("8N1", "8N2", "even", "odd", "fifo_fill", "fifo_full", "fifo_reject", "fifo_drain")


async def check_frame(dut, verify, value, category, parity=None, two_stops=False):
    """Check the serial payload and distinguish an active stop bit from idle high."""
    for _ in range(4):
        await ClockCycles(dut.PCLK, 1)
        if not dut.TXD.value:
            break
    verify((dut.TXD.value, dut.busy.value), (0, 1), category)
    frame_tail = [(value >> shift) & 1 for shift in range(8)]
    if parity is not None:
        frame_tail.append((value.bit_count() % 2) ^ (parity == "odd"))
    for bit in frame_tail + [1] * (1 + two_stops):
        await ClockCycles(dut.PCLK, 16)
        verify((dut.TXD.value, dut.busy.value), (bit, 1), category)
    await ClockCycles(dut.PCLK, 15)
    verify((dut.TXD.value, dut.busy.value), (1, 1), category)


@pytest.mark.asyncio
@pytest.mark.scenario("S1")
@pytest.mark.parametrize("value,parity,two_stops", [
    (0x00, None, False), (0x96, None, False), (0xFF, None, False),
    (0x55, "even", False), (0x80, "odd", True), (0x35, None, True),
])
async def test_frame(native_dut, verify, value, parity, two_stops):
    """Check reset, FIFO acceptance, serial bit order, stop, and drained idle."""
    dut = native_dut
    category = parity or ("8N2" if two_stops else "8N1")
    for pin in (dut.PRESETn, dut.enable, dut.tx_fifo_push, dut.LCR, dut.PWDATA):
        pin.AsImmWrite()
    dut.InitClock("PCLK")
    async with Execution(XCommClockBackend(dut)):
        dut.PRESETn.value, dut.enable.value, dut.tx_fifo_push.value = 0, 0, 0
        await ClockCycles(dut.PCLK, 2)
        verify((dut.TXD.value, dut.tx_fifo_empty.value, dut.busy.value), (1, 1, 0))
        lcr = 3 | (int(two_stops) << 2) | {None: 0, "even": 0x08, "odd": 0x18}[parity]
        await FallingEdge(dut.PCLK)
        dut.LCR.value, dut.PRESETn.value, dut.PWDATA.value, dut.tx_fifo_push.value = lcr, 1, value, 1
        await ClockCycles(dut.PCLK, 1)
        verify(dut.tx_fifo_count.value, 1)
        await FallingEdge(dut.PCLK)
        dut.enable.value, dut.tx_fifo_push.value = 1, 0
        await check_frame(dut, verify, value, category, parity, two_stops)
        await ClockCycles(dut.PCLK, 3)
        verify((dut.TXD.value, dut.tx_fifo_empty.value, dut.busy.value), (1, 1, 0))


@pytest.mark.asyncio
@pytest.mark.scenario("S1")
async def test_fifo_full(native_dut, verify):
    """A seventeenth push must neither grow the FIFO nor overwrite any queued byte."""
    dut = native_dut
    for pin in (dut.PRESETn, dut.enable, dut.tx_fifo_push, dut.LCR, dut.PWDATA):
        pin.AsImmWrite()
    dut.InitClock("PCLK")
    async with Execution(XCommClockBackend(dut)):
        dut.PRESETn.value, dut.enable.value, dut.tx_fifo_push.value = 0, 0, 0
        await ClockCycles(dut.PCLK, 2)
        queued = list(range(0x30, 0x40))
        for n, value in enumerate([*queued, 0xFF], 1):
            await FallingEdge(dut.PCLK)
            dut.LCR.value, dut.PRESETn.value, dut.PWDATA.value, dut.tx_fifo_push.value = 3, 1, value, 1
            await ClockCycles(dut.PCLK, 1)
            category = "fifo_fill" if n < 16 else "fifo_full" if n == 16 else "fifo_reject"
            verify((dut.tx_fifo_count.value, dut.tx_fifo_full.value, dut.tx_fifo_empty.value),
                   (min(n, 16), int(n >= 16), 0), category)
        await FallingEdge(dut.PCLK)
        dut.enable.value, dut.tx_fifo_push.value = 1, 0
        for n, value in enumerate(queued, 1):
            await check_frame(dut, verify, value, "fifo_drain")
            verify((dut.tx_fifo_count.value, dut.tx_fifo_full.value, dut.tx_fifo_empty.value),
                   (16 - n, 0, int(n == 16)), "fifo_drain")
        await ClockCycles(dut.PCLK, 3)
        verify((dut.TXD.value, dut.busy.value), (1, 0), "fifo_drain")
