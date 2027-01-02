# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""pico-ice / pico2-ice blinky: blinks the red channel of the on-board RGB LED.

It runs on the board's 12 MHz pin clock, so one pypelinec command builds its bitstream,
see README.md. Top-level IO here must match ice40.pcf (the pins).
"""

from pypeline import *

# The 12 MHz clock on ICE_35, with its power-on reset
import board.pico_ice.clocks as pico_ice_clocks

PART("ICE40UP5K-SG48")  # iCE40 UltraPlus 5K, on both the pico-ice and pico2-ice

# RGB LED pins, active-low (0 = on)
ICE_39: Output[uint1_t]  # green
ICE_40: Output[uint1_t]  # blue
ICE_41: Output[uint1_t]  # red

# Clock cycles in half a second
HALF_SEC = int(pico_ice_clocks.clk12.mhz * 1e6 / 2)


# Every register below resets (to 0) when the FPGA powers up
@MAIN(pico_ice_clocks.clk12, reset_registers="all")
def blinky_main():
    counter: Reg[uint32_t]
    led_reg: Reg[uint1_t]
    # Drive the LED pins
    ICE_41 = led_reg  # red blinks
    ICE_39 = 1  # green off
    ICE_40 = 1  # blue off
    # Toggle the LED every half second
    if counter == HALF_SEC - 1:
        counter = 0
        led_reg = ~led_reg
    else:
        counter += 1
