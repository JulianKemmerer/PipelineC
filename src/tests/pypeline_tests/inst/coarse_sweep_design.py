# pyright: reportInvalidTypeForm=none
"""A small combinational MAIN without a clock goal, for coarse_sweep_test.py. COUNTER=1
adds one whose register keeps it from taking others."""

from pypeline import *

COUNTER = param("COUNTER", 0, help="1 adds a MAIN that can't take registers")
RESULT_BITS = param("RESULT_BITS", 4, help="how many top bits of the result to return")
result_t = make_uint_t(RESULT_BITS)


@MAIN
def add_xor(a: uint4_t, b: uint4_t) -> result_t:
    result: uint4_t = (a + b) ^ b
    return result[3 : 4 - RESULT_BITS]


if COUNTER:

    @MAIN
    def counter(enable: uint1_t) -> uint4_t:
        count: Reg[uint4_t]
        if enable:
            count += 1
        return count
