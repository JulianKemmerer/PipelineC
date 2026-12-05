# pyright: reportInvalidTypeForm=none
"""Arty A7 push buttons BTN0 to BTN3, 1 while a button is pressed.

The port `btn` is `btn[0]` to `btn[3]` in Digilent's master .xdc, bit 0 for
BTN0. The buttons change at any time (ASYNC), so two registers bring them into
the wire `buttons`. The wire has no clock of its own: this module's bare @MAIN
takes the clock of the @MAIN that reads it. The buttons are not debounced.
"""

from pypeline import *

# The wire the design reads, bit i for btn[i]
buttons: Wire[uint4_t]

btn: Input[uint4_t, ASYNC]


@MAIN
def buttons_sync():
    s0: Reg[uint4_t]
    s1: Reg[uint4_t]
    buttons = s1
    s1 = s0
    s0 = btn
