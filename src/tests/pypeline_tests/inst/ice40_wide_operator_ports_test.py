# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""A fixed-latency AUTO_PIPELINE around 32-bit logic builds for the iCE40 UP5K, though
its operators have more port bits than the part has pins (the nextpnr-ice40 half of #446).

Before it places a pipeline's registers, the build times each operator inside it
in a top of its own (SYN.ADD_PATH_DELAY_TO_LOOKUP). That top registers the
operator's inputs and output, and has them as top-level ports. nextpnr-ice40 has no
out-of-context mode and gives each port bit a package pin. A 32-bit AND has 97 port
bits: the clock, two inputs and the output. The UP5K's SG48 package has 39 user pins,
so with its ports such a top stops nextpnr with "Unable to find a placement location
for cell 'return_output[25]$sb_io'" and the build exits nonzero.
OPEN_TOOLS.LATTICE_YOSYS_COMMANDS deletes them before it writes the netlist.

The design below has two pins, so only the operators' timing tops exceed the
package. Build --comb with open tools: it reports the 12 MHz clock's PASS line. The
part has committed delays for these operators, but none for mask_and_add itself, whose
timing top also has 97 port bits and is placed in every build.

GateMate still fails: with -D DEVICE=CCGM1A1 -D BITS=64 a timing top has 193 port bits,
the part has 144 pins, and p_r stops ("Pin count to high"). known_issues registers that
build as gatemate_wide_operator_ports_known_issue (#446).
"""

from pypeline import *

PART(param("DEVICE", "ICE40UP5K-SG48"))
BITS = param("BITS", 32)
word_t = make_uint_t(BITS)


@hw_func
def mask_and_add(a: word_t, b: word_t) -> word_t:
    return (a & b) + b


# One register inside this logic, wherever the operators' delays put it.
pipe = AUTO_PIPELINE(mask_and_add, latency=1)

LED: Output[uint1_t]


@MAIN(12.0)
def main():
    # A counter feeds both operands, and one bit of the result reaches the pin.
    count: Reg[word_t]
    result = pipe(count, ~count)
    LED = result[BITS - 1]
    count = count + 1
