# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Known issue: a fixed-latency AUTO_PIPELINE build for the iCE40 UP5K stops while
timing a 32-bit operator, because the operator's timing top needs more package pins
than the part has.

Before it places a pipeline's registers, the build times each operator inside it
in a top of its own (SYN.ADD_PATH_DELAY_TO_LOOKUP). That top registers the
operator's inputs and output, but keeps them as top-level ports, and
nextpnr-ice40 gives each port bit a package pin. A 32-bit AND has 97 port bits:
the clock, two inputs and the output. The UP5K's SG48 package has 39 user pins, so
nextpnr stops with "Unable to find a placement location for cell
'return_output[25]$sb_io'" and the build exits nonzero. nextpnr-ice40 has no
out-of-context mode. The ECP5 flow passes nextpnr-ecp5 --out-of-context, and the
OpenXC7 flow removes such a top's ports after synthesis
(OPEN_TOOLS.XC7_YOSYS_COMMANDS), but the iCE40 flow keeps them.

The design below has two pins, so only the operators' timing tops exceed the
package. Build --comb with open tools. While the bug is present the build exits
nonzero; once fixed it reports the 12 MHz clock's PASS line.
"""

from pypeline import *

PART("ICE40UP5K-SG48")


@hw_func
def mask_and_add(a: uint32_t, b: uint32_t) -> uint32_t:
    return (a & b) + b


# One register inside the 32-bit logic, wherever the operators' delays put it.
pipe = AUTO_PIPELINE(mask_and_add, latency=1)

LED: Output[uint1_t]


@MAIN(12.0)
def main():
    # A counter feeds both operands, and one bit of the result reaches the pin.
    count: Reg[uint32_t]
    result = pipe(count, ~count)
    LED = result[31]
    count = count + 1
