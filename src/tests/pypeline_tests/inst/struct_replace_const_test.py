"""A module-level struct constant built with _replace() or _make() holds the
hardware's values in native simulation (#401).

A hardware function reads a module-level constant at its declared type, so
the VHDL holds 300 in a uint8_t field as 44 and packs the lanes [1, 2] of a
uint8_t[2] field to 0x0201 = 513. Native simulation must agree. Each constant
is bound to a typed local first, the workaround for #402.

Registered in native_vs_vhdl_sim_tests.py's COMB_TEST_FILES
(struct_replace_const_test_comb: native against GHDL). Without the fix native
simulation prints a=300 and lanes=5 and fails its sim_assert, while GHDL
prints 44 and 513.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../.."))

from pypeline import (
    MAIN,
    NamedTuple,
    array_to_uint_le,
    sim_assert,
    sim_finish,
    sim_print,
    struct,
    uint8_t,
)


@struct
class pair_t(NamedTuple):
    a: uint8_t
    lanes: uint8_t[2]


# Built at import, outside any hardware function
BASE = pair_t(a=1, lanes=[0, 0])
REPLACED = BASE._replace(a=300, lanes=[1, 2])
MADE = pair_t._make([300, [1, 2]])


@MAIN
def top():
    # Read each constant through a typed local
    replaced: pair_t = REPLACED
    made: pair_t = MADE
    # Probe and check the hardware's values: a=44, lanes=0x0201
    replaced_lanes = array_to_uint_le(replaced.lanes)
    made_lanes = array_to_uint_le(made.lanes)
    sim_print(f"replaced a={replaced.a} lanes={replaced_lanes}", debug=True)
    sim_print(f"made a={made.a} lanes={made_lanes}", debug=True)
    sim_assert(replaced.a == 44 and replaced_lanes == 513, "_replace constant")
    sim_assert(made.a == 44 and made_lanes == 513, "_make constant")
    sim_finish()
