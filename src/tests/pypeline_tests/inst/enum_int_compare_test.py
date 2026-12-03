"""`==` and `!=` between an unsigned integer and an @enum value, in generated VHDL.

Python compares IntEnum members by value, so native simulation accepts
`count == level_t.MID`. An enum's VHDL type is its unsigned encoding, and the
generated comparison must compare the two as unsigned values. Registered in
native_vs_vhdl_sim, which also checks that GHDL accepts the comparison.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../.."))

from enum import IntEnum

from pypeline import (
    MAIN,
    Reg,
    enum,
    sim_assert,
    sim_finish,
    sim_print,
    uint1_t,
    uint2_t,
    uint8_t,
)


@enum
class level_t(IntEnum):
    LOW = 0
    MID = 1
    HIGH = 2


@MAIN
def top():
    cycle: Reg[uint8_t]
    count: Reg[uint2_t]
    level: Reg[level_t]
    # An integer against a member, and an enum register against an integer
    # register with the operands the other way round.
    same: uint1_t = count == level_t.MID
    differ: uint1_t = level != count
    sim_print(
        f"cycle={cycle} count={count} same={same} differ={differ}",
        debug=True,
    )
    # count runs 0, 1, 2, 3, 0, 1 while level runs LOW, MID, HIGH, LOW, MID,
    # HIGH: the two agree until count wraps past the last member.
    sim_assert(same == (cycle == 1 or cycle == 5), "count == level_t.MID")
    sim_assert(differ == (cycle >= 3), "level != count")
    if level == level_t.LOW:
        level = level_t.MID
    elif level == level_t.MID:
        level = level_t.HIGH
    else:
        level = level_t.LOW
    if cycle == 5:
        sim_finish()
    count += 1
    cycle += 1
