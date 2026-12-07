"""The board's LEDs, buttons and switches, as one memory-mapped device.

The CPU writes the LEDs through the control registers and reads the buttons
and switches through the status registers. Each top imports the gpio pin file
that connects these three wires to its pins.
"""

from pypeline import *
from gpio.gpio_regs import gpio_ctrl_regs_t, gpio_status_regs_t

# The blinky program's LED toggle interval in CPU cycles.
BLINK_CYCLES = param(name="BLINK_CYCLES", default=5000000)

# To the top's LED pins, and from its button and switch pins.
leds: Wire[uint4_t]
buttons: Wire[uint4_t]
switches: Wire[uint4_t]

# From the memory map's control registers, and to its status registers.
control: Wire[gpio_ctrl_regs_t]
status: Wire[gpio_status_regs_t]


def add_to_mem_map(mm):
    """Add the GPIO registers, and BLINK_CYCLES for blinky.c, to the memory map."""
    mm.add(name="gpio", ctrl_regs_t=gpio_ctrl_regs_t, status_regs_t=gpio_status_regs_t)
    mm.add_constant(name="BLINK_CYCLES", value=BLINK_CYCLES)


@MAIN
def gpio_main():
    leds = control.led
    regs: gpio_status_regs_t
    regs.buttons = buttons
    regs.switches = switches
    status = regs
