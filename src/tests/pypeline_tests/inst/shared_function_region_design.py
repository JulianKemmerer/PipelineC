"""Two AUTO_PIPELINE call sites that add with one shared function (#496).

FORM selects who else uses `fold`:
  shared    both pipelines call it
  outside   only short_pipe does, and the MAIN also calls it outside both pipelines
  separate  short_pipe alone: the control, where the sweep finds its region
"""

from pypeline import (
    AUTO_PIPELINE,
    MAIN,
    Input,
    Reg,
    hw_func,
    make_reset,
    param,
    uint1_t,
    uint32_t,
)
from shared_function_region_math import fold, fold2

FORM = param("FORM", "shared", type=str)


@hw_func
def short_pipe(x: uint32_t) -> uint32_t:
    a: uint32_t = x
    for i in range(8):
        a = a + x
    return fold(a, x)


@hw_func
def long_pipe(x: uint32_t) -> uint32_t:
    a: uint32_t = x
    for i in range(24):
        a = a + x
    o: uint32_t
    if FORM == "shared":
        o = fold(a, x)
    else:
        o = fold2(a, x)
    return o


SHORT = AUTO_PIPELINE(short_pipe, name="short_pipe")
LONG = AUTO_PIPELINE(long_pipe, name="long_pipe")

rst: Input[uint1_t] = make_reset()


@MAIN(80.0, reset=rst, reset_registers="all")
def shared_function_region_top(x: uint32_t, y: uint32_t) -> uint32_t:
    toggle: Reg[uint1_t]
    toggle = ~toggle
    a: uint32_t = SHORT(x)
    b: uint32_t = LONG(y)
    o: uint32_t = a ^ b
    if FORM == "outside":
        o = fold(a, b)
    return o
