"""Connect the GPIO device to the simulation top's LED and input ports."""

from pypeline import *

# This example's modules
import gpio.hardware.gpio_device as gpio

# Four simulated LEDs, buttons and switches.
leds: Output[uint4_t]
buttons: Input[uint4_t]
switches: Input[uint4_t]


@MAIN
def gpio_sim_pins():
    leds = gpio.leds
    gpio.buttons = buttons
    gpio.switches = switches
