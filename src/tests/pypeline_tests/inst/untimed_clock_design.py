# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Two clocks, one of them with nothing the tool can time, for
untimed_clock_test.py.

slow's only register samples fast's register through an async wire, so the
50 MHz clock has no register-to-register path of its own and nextpnr reports
no frequency for it.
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
    LED_A = t


@MAIN(50.0)
def slow():
    s0: Reg[uint1_t]
    LED_B = s0
    s0 = flag
