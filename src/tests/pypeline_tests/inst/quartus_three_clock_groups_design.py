# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Three clocks and an async crossing, for quartus_three_clock_groups_test.py.

SYN.WRITE_CLK_CONSTRAINTS_FILE writes one set_clock_groups command per pair of
clocks for Quartus. Two clocks make a single command. Three make three
commands, which Quartus ignores ("Ignored set_clock_groups at
clocks.sdc(4) ...") when they share a line. It then times the crossing from
fast to slow below as a same-clock-tree path, and that crossing is the only
path it reports for fast's clock (issue #422).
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
