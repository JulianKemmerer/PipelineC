"""Parameter and return types under `from __future__ import annotations`.

They stay strings, and native simulation does not cast a hardware function's
arguments or result to them, so a value too wide for its type is kept.
Elaboration builds both forms. FORM selects one form, since the first failure
stops the simulation.

Registered in known_issues_tests.py, with the form of a @MAIN that has a
parameter, which runs postponed_struct_fields_design.py.
"""

from __future__ import annotations

from pypeline import MAIN, hw_func, param, sim_assert, uint8_t, uint16_t

FORM = param("FORM", "param")


@hw_func
def low_byte(x: uint8_t) -> uint16_t:
    return x


@hw_func
def add_300(x: uint16_t) -> uint8_t:
    return x + 300


@MAIN(50.0)
def top():
    x: uint16_t = 300
    zero: uint16_t = 0
    if FORM == "param":
        y: uint16_t = low_byte(x)
        sim_assert(y == 44, "the argument is not cast to uint8_t")
    elif FORM == "return":
        y: uint16_t = add_300(zero)
        sim_assert(y == 44, "the result is not cast to uint8_t")
