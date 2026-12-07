"""The reset of the CPU's clock, and a cycle counter the firmware reads.

Every device MAIN resets with `rst`. Each top drives it: top.py from its reset
pin, a board top from its PLL's lock. stream_soc's clock device is the
PipelineC counterpart of the counter.
"""

from typing import NamedTuple
from pypeline import *

# Synchronous reset of the core and its devices, driven by the top.
rst: Wire[uint1_t] = make_reset()


@struct
class clock_status_regs_t(NamedTuple):
    cpu_clock: uint32_t  # clock cycles since reset


# To the memory map's clock status registers.
status: Wire[clock_status_regs_t]


@MAIN(reset=rst, reset_registers="all")
def clock_main():
    cycles: Reg[uint32_t]
    regs: clock_status_regs_t
    regs.cpu_clock = cycles
    status = regs
    cycles += 1
