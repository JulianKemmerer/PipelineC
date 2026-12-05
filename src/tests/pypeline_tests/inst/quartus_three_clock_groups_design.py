# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Known issue: a Quartus build of a design with three or more clocks loses its
clock groups and stops at a clock crossing.

SYN.WRITE_CLK_CONSTRAINTS_FILE writes one set_clock_groups command per pair of
clocks for Quartus, with no newline between them. Two clocks make a single
command. Three make three commands joined on one line, which Quartus
ignores ("Ignored set_clock_groups at clocks.sdc(4) ..."). It then times the
crossing from fast to slow below as a same-clock-tree path, and
QUARTUS.PathReport stops the build (exit status 255) with "Multiple clocks in
path report?".

Build --comb with Quartus. While the bug is present the build exits nonzero;
once fixed it reports a PASS line per clock.
"""

from pypeline import *

flag: Wire[uint1_t, ASYNC]
LED_A: Output[uint1_t]
LED_B: Output[uint1_t]


@MAIN(100.0)
def fast():
    t: Reg[uint1_t]
    t = ~t
    flag = t


# The third clock: its MAIN shares no wire with the others
@MAIN(50.0)
def mid():
    c: Reg[uint8_t]
    LED_A = c[7]
    c = c + 1


@MAIN(25.0)
def slow():
    s0: Reg[uint1_t]
    s1: Reg[uint1_t]
    LED_B = s1
    s1 = s0
    s0 = flag
