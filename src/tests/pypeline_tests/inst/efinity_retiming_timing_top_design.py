# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Known issue: Efinity's synthesis retiming moves the registers of a timing top,
so a function's measured delay leaves out part of its logic.

EFINITY.py writes retiming=1 into every Efinity project. A timing top registers
the function's inputs and output (their syn_keep, keep and dont_touch attributes
are not ones Efinity 2021.1 documents), and retiming moves the output register
back through mask_and_add's adder. The adder then drives the top's output ports
directly, and Efinity times only register-to-register paths, so mask_and_add
measures less than the adder alone. The registers placed from that delay land in
the wrong place.

efinity_retiming_timing_top_test.py builds this design with --comb and compares
the two delays.
"""

from pypeline import *

PART("T8F81")


@hw_func
def mask_and_add(a: uint32_t, b: uint32_t) -> uint32_t:
    return (a & b) + b


# One register inside the 32-bit logic, wherever the measured delays put it.
pipe = AUTO_PIPELINE(mask_and_add, latency=1)

LED: Output[uint1_t]


@MAIN(12.0)
def main():
    # A counter feeds both operands, and one bit of the result reaches the pin.
    count: Reg[uint32_t]
    result = pipe(count, ~count)
    LED = result[31]
    count = count + 1
