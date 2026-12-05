# pyright: reportInvalidTypeForm=none
"""Arty A7 RGB LED LD0, active high (1 = on).

The ports `led0_r`, `led0_g` and `led0_b` are named as in Digilent's master
.xdc. The design drives the wires led_r, led_g and led_b; each goes to its pin
through one register. The wires have no clock of their own: this module's bare
@MAIN takes the clock of the @MAIN that writes them.
"""

from pypeline import *

# Wires the design drives
led_r: Wire[uint1_t]
led_g: Wire[uint1_t]
led_b: Wire[uint1_t]

led0_r: Output[uint1_t]
led0_g: Output[uint1_t]
led0_b: Output[uint1_t]


@MAIN
def rgb_led0_connect():
    led_r_reg: Reg[uint1_t]
    led_g_reg: Reg[uint1_t]
    led_b_reg: Reg[uint1_t]
    led0_r = led_r_reg
    led_r_reg = led_r
    led0_g = led_g_reg
    led_g_reg = led_g
    led0_b = led_b_reg
    led_b_reg = led_b
