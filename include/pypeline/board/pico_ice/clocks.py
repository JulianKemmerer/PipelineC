"""
pico-ice and pico2-ice board clock.

The RP2040 drives 12 MHz on the pin ICE_35, the name the boards' ice40.pcf
uses. A design names this clock instead of repeating its rate:

    import board.pico_ice.clocks as pico_ice_clocks

    @MAIN(pico_ice_clocks.clk12, reset_registers="all")
    def top(): ...

Importing this module binds the pin, so some @MAIN must run on clk12.

clk12_rst is the clock's power-on reset. A @MAIN resets its registers with it
only when it asks to, with reset_registers="all" or a Reg[T, RESET]. It holds
for the first 63 cycles, about 5 us: iCE40 block RAM reads zero for the first
microseconds after configuration, about 36 cycles on a 12 MHz board
(https://github.com/YosysHQ/icestorm/issues/76), so a CPU released sooner could
fetch zeros.
"""

from pypeline import *

clk12_rst: Wire[uint1_t] = make_reset()
# The unnamed 12 MHz clock, as @MAIN(12.0) runs on
clk12 = make_clock(12.0, reset=clk12_rst)
ICE_35: Input[uint1_t] = clk12  # the pin that clock arrives on


# Not reset: it drives the reset. iCE40 registers start at 0 when the FPGA is
# configured, so the count runs once, from 0 to 63, and stays there.
@MAIN(clk12, reset=None)
def clk12_power_on_reset():
    count: Reg[uint6_t]
    done = count == 63
    clk12_rst = ~done
    if ~done:
        count += 1
