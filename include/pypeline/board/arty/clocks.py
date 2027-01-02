"""
Arty A7 board clocks.

The 100 MHz oscillator arrives on the pin CLK100MHZ, the name the Arty's
constraints file uses. A design names this clock instead of repeating its
rate:

    import board.arty.clocks as arty_clocks

    @MAIN(arty_clocks.clk100, reset_registers="all")
    def top(): ...

Importing this module binds the pin, so some @MAIN must run on clk100.

clk100_rst is the clock's power-on reset, high for the first two cycles after
configuration. A @MAIN resets its registers with it only when it asks to, with
reset_registers="all" or a Reg[T, RESET].
"""

from pypeline import *

clk100_rst: Wire[uint1_t] = make_reset()
# The unnamed 100 MHz clock, as @MAIN(100.0) runs on
clk100 = make_clock(100.0, reset=clk100_rst)
CLK100MHZ: Input[uint1_t] = clk100  # the pin that clock arrives on


# Not reset: it drives the reset. Its registers start at 0 when the FPGA is
# configured, so the reset holds for cycles 0 and 1.
@MAIN(clk100, reset=None)
def clk100_power_on_reset():
    s0: Reg[uint1_t]
    s1: Reg[uint1_t]
    clk100_rst = ~s1
    s1 = s0
    s0 = 1
