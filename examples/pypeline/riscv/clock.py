"""The reset pin of the CPU's clock, and a cycle counter the firmware reads.

Every MAIN of the example runs on the default clock and resets with `rst`.
stream_soc's clock device is the PipelineC counterpart of the counter.
"""

from typing import NamedTuple
from pypeline import *

# Synchronous reset of the core and its devices.
rst: Input[uint1_t] = make_reset()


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
