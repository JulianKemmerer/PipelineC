"""GPIO: the board's LEDs, buttons and switches, as one memory-mapped device.

The CPU writes the LEDs through the control registers and reads the buttons and
switches through the status registers. Each top imports the gpio pin file that
connects the three pin wires to its pins. In simulation the device prints each LED
change.
"""

from pypeline import *

# This example's modules
from gpio.gpio_regs import gpio_ctrl_regs_t, gpio_status_regs_t

# Build parameters (-D NAME=value)
# The blinky program's LED toggle interval in CPU cycles.
BLINK_CYCLES = param("BLINK_CYCLES", 5000000)


def add_to_mem_map(mm):
    """Add the GPIO registers, and BLINK_CYCLES for blinky.c, to the memory map mm."""
    mm.add("gpio", ctrl_regs_t=gpio_ctrl_regs_t, status_regs_t=gpio_status_regs_t)
    mm.add_constant("BLINK_CYCLES", BLINK_CYCLES)


# To the top's LED pins, and from its button and switch pins.
leds: Wire[uint4_t]
buttons: Wire[uint4_t]
switches: Wire[uint4_t]
# From the memory map's control registers, and to its status registers.
control: Wire[gpio_ctrl_regs_t]
status: Wire[gpio_status_regs_t]


@MAIN
def gpio_main():
    leds = control.led
    status.buttons = buttons
    status.switches = switches


# Simulation output, in native and VHDL simulation: each change of the LEDs, LED 3
# first, as "LEDs 0101". Its register, last cycle's LEDs, is built as hardware too.
@MAIN(reset_registers="all")
def print_leds():
    previous: Reg[uint4_t]
    # A local copy: a bit select of a global wire, leds[3], does not elaborate yet.
    current: uint4_t = leds
    if current != previous:
        sim_print(f"LEDs {current[3]}{current[2]}{current[1]}{current[0]}")
    previous = current
