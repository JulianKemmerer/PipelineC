# pyright: reportInvalidTypeForm=none
"""pico-ice on-board RGB LED. Pins from old PipelineC's `include/board/pico_ice.h`
and register placement from `include/rgb_led/led_rgb_wires.c`.

The LED pins are active-low (0 = on). The design drives the wires led_r,
led_g and led_b; each goes to its pin through one register. The wires have no
clock of their own: this module's bare @MAIN takes the clock of the @MAIN that
writes them.
"""

from pypeline import *

# Wires the design uses, named as in the C code
led_r: Wire[uint1_t]
led_g: Wire[uint1_t]
led_b: Wire[uint1_t]

ICE_39: Output[uint1_t]  # green
ICE_40: Output[uint1_t]  # blue
ICE_41: Output[uint1_t]  # red


@MAIN
def rgb_led_connect():
    led_r_reg: Reg[uint1_t]
    led_g_reg: Reg[uint1_t]
    led_b_reg: Reg[uint1_t]
    ICE_41 = led_r_reg
    led_r_reg = led_r
    ICE_39 = led_g_reg
    led_g_reg = led_g
    ICE_40 = led_b_reg
    led_b_reg = led_b
