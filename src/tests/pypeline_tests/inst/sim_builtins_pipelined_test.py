# pyright: reportInvalidTypeForm=none
"""sim_assert and sim_print in functions that the sweep may put registers in.

Neither returns anything, and the sweep's schedule once read a return type of each
(`KeyError: 'return_output'`). The other self-checking designs don't show it: theirs are in
functions with registers of their own, which the schedule doesn't enter, or are built with
--comb. Here one is in a @MAIN and one in an AUTO_PIPELINE, at a goal that needs registers.
"""

from pypeline import AUTO_PIPELINE, MAIN, hw_func, sim_assert, sim_print, uint8_t


@hw_func
def scramble(value: uint8_t) -> uint8_t:
    sim_assert(value != 255, "the counter wrapped")
    sim_print(f"value {value}")
    result: uint8_t = value + uint8_t(1)
    result = result ^ uint8_t(0x5A)
    result = result + value
    return result


scramble_pipeline = AUTO_PIPELINE(scramble)


@MAIN(450.0)
def in_auto_pipeline(value: uint8_t) -> uint8_t:
    return scramble_pipeline(value)


@MAIN(450.0)
def in_main(value: uint8_t) -> uint8_t:
    return scramble(value)
