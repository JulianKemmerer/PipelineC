# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Arty A7-100T demo: blink RGB LED 0, and draw a VGA test pattern on PMOD JA + JB.

It runs on the board's 100 MHz pin clock, so one pypelinec command builds its
bitstream, see README.md. Top-level IO here must match arty.xdc (the pins).
pll_top.py is the same demo on a 25 MHz PLL clock, through Vivado.
"""

from pypeline import *

# The 100 MHz clock on CLK100MHZ, with its power-on reset
import board.arty.clocks as arty_clocks

# Sets PART for the Arty A7-100T
import board.arty.part100t

# VGA PMOD output wire, driving ports ja[0..7] and jb[0..7]
import board.arty.vga_pmod_ja_jb as board_vga
from vga.types import vga_timing_signals_t, vga_12bpp_t
from vga.timing import make_vga_timing, VGA_640_480

# RGB LED 0 pins, active-high (1 = on)
led0_r: Output[uint1_t]
led0_g: Output[uint1_t]
led0_b: Output[uint1_t]

# Clock cycles in half a second
HALF_SEC = int(arty_clocks.clk100.mhz * 1e6 / 2)


# Every register below resets (to 0) when the FPGA powers up
@MAIN(arty_clocks.clk100, reset_registers="all")
def blinky_main():
    counter: Reg[uint32_t]
    led_reg: Reg[uint1_t]
    # Drive the LED pins
    led0_b = led_reg  # blue blinks
    led0_r = 0
    led0_g = 0
    # Toggle the LED every half second
    if counter == HALF_SEC - 1:
        counter = 0
        led_reg = ~led_reg
    else:
        counter += 1


# VGA part of the demo: 640x480 has a 25 MHz pixel rate, one pixel every fourth cycle
vga_timing = make_vga_timing(VGA_640_480)
CYCLES_PER_PIXEL = 4


def test_pattern(sig: vga_timing_signals_t) -> vga_12bpp_t:
    """XY gradient: R varies horizontally, G vertically, B is XOR diagonal."""
    r: uint4_t = sig.pos.x[7:4]
    g: uint4_t = sig.pos.y[7:4]
    b: uint4_t = sig.pos.x[3:0] ^ sig.pos.y[3:0]
    out_r: uint4_t = 0
    out_g: uint4_t = 0
    out_b: uint4_t = 0
    if sig.active:
        out_r = r
        out_g = g
        out_b = b
    return vga_12bpp_t(r=out_r, g=out_g, b=out_b, hs=sig.hsync, vs=sig.vsync)


assert vga_timing.pixel_clk_mhz == arty_clocks.clk100.mhz / CYCLES_PER_PIXEL


@MAIN(arty_clocks.clk100, reset_registers="all")
def vga_pmod_main():
    cycle: Reg[uint2_t]  # counts the CYCLES_PER_PIXEL cycles of a pixel
    pixel: Reg[vga_12bpp_t]  # held between pixels
    board_vga.vga_pmod = pixel
    # The `if` is a clock enable: the VGA timing advances once for each pixel
    if cycle == CYCLES_PER_PIXEL - 1:
        # VGA timing for fixed resolution
        sig = vga_timing()
        pixel = test_pattern(sig)
    cycle += 1
