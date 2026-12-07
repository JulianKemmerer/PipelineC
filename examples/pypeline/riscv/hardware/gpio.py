"""The board's LEDs, buttons and switches, as one memory-mapped device.

The CPU writes the LEDs through the control registers and reads the buttons
and switches through the status registers. The top connects the three wires
to its pins.
"""

from typing import NamedTuple
from pypeline import *

# To the top's LED pins, and from its button and switch pins.
leds: Wire[uint4_t]
buttons: Wire[uint4_t]
switches: Wire[uint4_t]


@struct
class gpio_ctrl_regs_t(NamedTuple):
    led: uint4_t  # drives the leds wire
    padding: uint8_t[3]


@struct
class gpio_status_regs_t(NamedTuple):
    buttons: uint4_t
    switches: uint4_t
    padding: uint8_t[2]


# From the memory map's control registers, and to its status registers.
control: Wire[gpio_ctrl_regs_t]
status: Wire[gpio_status_regs_t]


@MAIN
def gpio_main():
    leds = control.led
    regs: gpio_status_regs_t
    regs.buttons = buttons
    regs.switches = switches
    status = regs
