"""The module import_by_name_design.py imports from: a clock with a reset, a
global wire or a global instance, with the functions that use it.

Only the selected FORM's hardware is declared: HDL generation refuses a global
wire that no function drives.
"""

from pypeline import *

FORM = param("FORM", "reset")

if FORM == "reset":
    rst: Input[uint1_t] = make_reset()
    clk = make_clock(100.0, reset=rst)

elif FORM == "wire":
    level: Wire[uint8_t]

    @hw_func
    def write_level(x: uint8_t):
        level = x

    @hw_func
    def read_level() -> uint8_t:
        return level

elif FORM == "inst":

    @hw_func
    def add_two(x: uint8_t) -> uint8_t:
        return x + 2

    adder: Inst[add_two]

    @hw_func
    def through_inst(x: uint8_t) -> uint8_t:
        adder.x = x
        return adder.out
