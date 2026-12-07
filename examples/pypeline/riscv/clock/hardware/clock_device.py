"""A cycle counter the firmware reads through the clock status registers.

The counter runs on the CPU's clock and uses its primary reset. The simulation
top supplies that reset from its input pin and the board tops use their PLL
lock. stream_soc's clock device is the PipelineC counterpart of the counter.
"""

from pypeline import *
from clock.clock_regs import clock_status_regs_t

# To the memory map's clock status registers.
status: Wire[clock_status_regs_t]


def add_to_mem_map(mm):
    """Add the clock status registers to the memory map mm."""
    mm.add(name="clock", status_regs_t=clock_status_regs_t)


@MAIN(reset_registers="all")
def clock_main():
    cycles: Reg[uint32_t]
    regs: clock_status_regs_t
    regs.cpu_clock = cycles
    status = regs
    cycles += 1
