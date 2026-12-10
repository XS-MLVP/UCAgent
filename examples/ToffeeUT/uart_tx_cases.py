"""Observe UART frames with the documented parity, stop bits and baud cadence."""

import pytest
from toffee import ClockCycles, Execution, FallingEdge, XCommClockBackend


@pytest.mark.asyncio
@pytest.mark.scenario("S1")
@pytest.mark.parametrize("value,parity,two_stops", [(0x00, None, False), (0x96, None, False), (0xFF, None, False),
                                                   (0x55, "even", False), (0x80, "odd", True)])
async def test_frame(native_dut, verify, value, parity, two_stops):
    """Check reset, FIFO acceptance, serial bit order, stop, and drained idle."""
    dut = native_dut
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
        for _ in range(4):
            await ClockCycles(dut.PCLK, 1)
            if not dut.TXD.value:
                break
        verify((dut.TXD.value, dut.busy.value), (0, 1))
        frame_tail = [(value >> shift) & 1 for shift in range(8)]
        if parity is not None:
            frame_tail.append((value.bit_count() % 2) ^ (parity == "odd"))
        for bit in frame_tail + [1] * (1 + two_stops):
            await ClockCycles(dut.PCLK, 16)
            verify(dut.TXD.value, bit)
        await ClockCycles(dut.PCLK, 18)
        verify((dut.TXD.value, dut.tx_fifo_empty.value, dut.busy.value), (1, 1, 0))
