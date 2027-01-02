# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Arty A7 demo on a PLL clock: blink RGB LED 0, and draw a VGA test pattern on
PMOD JA + JB. top.py draws the same on the board's 100 MHz pin clock.

Top-level IO here must match board.vhd (the wrapper) and arty.xdc (the pins).
board.vhd makes the 25 MHz clock with a PLL. Build with the Makefile next to this
file, see README.md.
"""

from pypeline import *

# Sets PART for the Arty A7-35T (import board.arty.part100t for the A7-100T)
import board.arty.part35t

# VGA PMOD output wire, driving ports ja[0..7] and jb[0..7]
import board.arty.vga_pmod_ja_jb as board_vga
from vga.types import vga_timing_signals_t, vga_12bpp_t
from vga.timing import make_vga_timing, VGA_640_480

# Every @MAIN here runs at 25 MHz, so the generated top level has one clock
# port named after that rate: clk_25p0. board.vhd drives it from a PLL.

# PLL 'locked' signal: low until clk_25p0 is stable. It is not synchronous to
# clk_25p0 (ASYNC), so lock_sync brings it in through two registers.
pll_locked: Input[uint1_t, ASYNC]
# Reset while the PLL is not locked, synchronous to clk_25p0
pll_rst: Wire[uint1_t] = make_reset()

# RGB LED 0 pins, active-high (1 = on)
led0_r: Output[uint1_t]
led0_g: Output[uint1_t]
led0_b: Output[uint1_t]

CLK_MHZ = 25.0
# Clock cycles in half a second
HALF_SEC = int(CLK_MHZ * 1e6 / 2)
# The 25 MHz clock, with pll_rst as the reset of its @MAINs
clk = make_clock(CLK_MHZ, reset=pll_rst)


# Not reset: it drives the reset. Its registers start at 0, so the design is
# held in reset from power-up until the lock has passed through both.
@MAIN(clk, reset=None)
def lock_sync():
    s0: Reg[uint1_t]
    s1: Reg[uint1_t]
    pll_rst = ~s1
    s1 = s0
    s0 = pll_locked


# Every register below resets (to 0) while the PLL is not locked
@MAIN(clk, reset_registers="all")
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


# VGA part of the demo: 640x480 uses the same 25 MHz clock as pixel clock
vga_timing = make_vga_timing(VGA_640_480)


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


assert vga_timing.pixel_clk_mhz == CLK_MHZ


# The VGA timing counters restart while the PLL is not locked
@MAIN(clk, reset_registers="all")
def vga_pmod_main():
    # VGA timing for fixed resolution
    sig = vga_timing()
    # Pixel colors, driven out the PMOD pins
    board_vga.vga_pmod = test_pattern(sig)
