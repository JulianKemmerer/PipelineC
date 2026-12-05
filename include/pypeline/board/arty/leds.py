# pyright: reportInvalidTypeForm=none
"""Arty A7 green LEDs LD4 to LD7, active high (1 = on).

The port `led` is `led[0]` to `led[3]` in Digilent's master .xdc, bit 0 for
LD4. The design drives the wire `leds`, which goes to the pins through one
register. The wire has no clock of its own: this module's bare @MAIN takes the
clock of the @MAIN that writes it.
"""

from pypeline import *

# The wire the design drives, bit i for led[i]
leds: Wire[uint4_t]

led: Output[uint4_t]


@MAIN
def leds_connect():
    leds_reg: Reg[uint4_t]
    led = leds_reg
    leds_reg = leds
