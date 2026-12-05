# pyright: reportInvalidTypeForm=none
"""Arty A7 slide switches SW0 to SW3, 1 when a switch is on.

The port `sw` is `sw[0]` to `sw[3]` in Digilent's master .xdc, bit 0 for SW0.
The switches change at any time (ASYNC), so two registers bring them into the
wire `switches`. The wire has no clock of its own: this module's bare @MAIN
takes the clock of the @MAIN that reads it.
"""

from pypeline import *

# The wire the design reads, bit i for sw[i]
switches: Wire[uint4_t]

sw: Input[uint4_t, ASYNC]


@MAIN
def switches_sync():
    s0: Reg[uint4_t]
    s1: Reg[uint4_t]
    switches = s1
    s1 = s0
    s0 = sw
