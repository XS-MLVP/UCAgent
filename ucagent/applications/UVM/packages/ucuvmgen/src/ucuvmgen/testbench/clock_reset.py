"""Read the optional single-clock configuration shared by TB and Test generation."""

from dataclasses import dataclass
from pathlib import Path

from ..component import SV_IDENTIFIER, validate_fields


@dataclass(frozen=True)
class ResetConfig:
    port: str
    active_low: bool
    cycles: int


@dataclass(frozen=True)
class ClockResetConfig:
    clock_port: str
    period_ns: int
    reset: ResetConfig | None


def _positive_int(description: Path, field: str, value: object) -> int:
    if type(value) is not int or not 1 <= value <= 2**31 - 1:
        raise ValueError(f"{description}: {field} must be a positive signed 32-bit integer")
    return value


def plan_clock_reset(description: Path, tb: object) -> ClockResetConfig | None:
    dut = tb.get("dut") if isinstance(tb, dict) else None
    if not isinstance(dut, dict):
        return None
    if "clock" not in dut:
        if "reset" in dut:
            raise ValueError(f"{description}: tb.dut.reset counts clock cycles and requires tb.dut.clock")
        return None

    clock = dut["clock"]
    validate_fields(description, "tb.dut.clock", clock, {"port": SV_IDENTIFIER}, groups=("period_ns",))
    period = _positive_int(description, "tb.dut.clock.period_ns", clock["period_ns"])
    reset = None
    if "reset" in dut:
        config = dut["reset"]
        validate_fields(
            description, "tb.dut.reset", config, {"port": SV_IDENTIFIER}, groups=("active_low", "cycles")
        )
        if type(config["active_low"]) is not bool:
            raise ValueError(f"{description}: tb.dut.reset.active_low must be a boolean")
        if clock["port"] == config["port"]:
            raise ValueError(f"{description}: Clock and reset must use different DUT ports")
        cycles = _positive_int(description, "tb.dut.reset.cycles", config["cycles"])
        reset = ResetConfig(config["port"], config["active_low"], cycles)
    return ClockResetConfig(clock["port"], period, reset)
