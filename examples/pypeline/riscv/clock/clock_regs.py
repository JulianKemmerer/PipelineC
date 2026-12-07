"""Registers shared by the cycle counter and the CPU firmware."""

from typing import NamedTuple

from pypeline import struct, uint32_t


@struct
class clock_status_regs_t(NamedTuple):
    cpu_clock: uint32_t  # clock cycles since reset
