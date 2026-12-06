"""Compare structural field stores, casts and wire readback in both simulators."""

from pypeline import (
    Feedback,
    MAIN,
    Reg,
    Wire,
    hw_func,
    sim_assert,
    sim_finish,
    sim_print,
    uint8_t,
)
import field_by_name_wire_design as wires
from field_by_name_wire_design import nested_t, pair_t

# The two fields are traversed at one call site.
FIELDS = ("left", "right")

# This writer reads its own wire before the first write in every cycle.
readback: Wire[pair_t]


@hw_func
def update(arg: pair_t, value: uint8_t) -> pair_t:
    for name in FIELDS:
        arg[name] = value + 255
    return arg


@MAIN
def drive():
    cycle: Reg[uint8_t]
    held: Reg[pair_t]
    connected: Feedback[pair_t]
    rv: nested_t
    original: pair_t
    updated = update(arg=original, value=cycle)
    for name in FIELDS:
        rv["inner"][name] = updated[name] + 256
        held[name] = held[name] + 1
        connected[name] = held[name]
    if cycle != 0:
        rv["inner"]["left"] += 2
    sim_assert(original.left == 0 and original.right == 0)
    sim_assert(rv.inner.right == uint8_t(cycle + 255))
    sim_assert(rv["inner"]["right"][3:0] == (cycle + 255) % 16)
    sim_assert(rv.inner.left == (uint8_t(cycle + 1) if cycle != 0 else uint8_t(255)))
    sim_assert(connected["left"] == cycle + 1)
    sim_assert(readback["right"] == 0)
    readback["right"] = rv.inner.right
    # A conditional write must drive zero on cycles in which it is skipped.
    for name in FIELDS:
        if cycle < 2:
            wires.bus["inner"][name] = cycle + 259
    cycle += 1


@MAIN
def check():
    cycle: Reg[uint8_t]
    pair = wires.bus["inner"]
    expected: uint8_t = 0
    if cycle < 2:
        expected = cycle + 3
    sim_assert(pair.left == expected and pair.right == expected)
    sim_assert(readback["right"] == uint8_t(cycle + 255))
    sim_print(f"named fields {cycle}: {pair.left}, {pair.right}", debug=True)
    if cycle == 4:
        sim_finish()
    cycle += 1
