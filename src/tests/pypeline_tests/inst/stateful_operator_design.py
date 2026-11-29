# pyright: reportInvalidTypeForm=none
"""Known issue: an operator implementation with Reg state, registered with
register_operator and used twice in one @MAIN.

  - Elaboration fails with KeyError: 'counting_div[..]____CLOCK_ENABLE' in
    LOGIC.TRIM_COLLAPSE_FUNC_DEFS_RECURSIVE: the operator instance has no
    clock-enable input.
  - Native simulation gives both uses one register: x and y both read
    0, 5, 10, 15. Each use is its own hardware instance (x: 0, 1, 2, ...;
    y: 0, 5, 10, ...). An instance frame is named after its immediate Python
    caller, and every registered implementation is called from one line of
    SimVal._dispatch_binary.

The operator is `/` because native simulation dispatches `/` to a registered
implementation; `+`, `-` and `*` always run the built-in arithmetic there.
Calling counting_div directly instead of through `/` builds and matches GHDL.

Registered in known_issues_tests.py (expect_fail): pypeline_sim_debug.py
fails at elaboration while the first bug is present, and reports MISMATCH
while the second is.
"""

import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)

from pypeline import (
    MAIN,
    Reg,
    Wire,
    hw_func,
    register_operator,
    sim_finish,
    sim_print,
    uint3_t,
    uint7_t,
    uint8_t,
)


@hw_func
def counting_div(a: uint7_t, b: uint3_t) -> uint8_t:
    n: Reg[uint8_t]
    rv: uint8_t = n
    n += b
    return rv


register_operator("DIV", uint7_t, uint3_t, counting_div)

x: Wire[uint8_t]
y: Wire[uint8_t]


@MAIN
def ops():
    a7: uint7_t = 0
    b1: uint3_t = 1
    b5: uint3_t = 5
    x = a7 / b1  # its own register: 0, 1, 2, ...
    y = a7 / b5  # its own register: 0, 5, 10, ...


@MAIN
def check():
    t: Reg[uint8_t]
    if t < 4:
        sim_print(f"t={t} x={x} y={y}", debug=True)
    if t == 5:  # one cycle after the last print
        sim_finish()
    t += 1
