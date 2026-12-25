# pyright: reportInvalidTypeForm=none
"""Struct methods elaborate as instances and agree in native and VHDL simulation."""

import sys
import types
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "include/pypeline")]

from pypeline import (
    MAIN,
    Reg,
    Wire,
    hw_func,
    sim_assert,
    sim_finish,
    sim_print,
    struct,
    uint1_t,
    uint4_t,
    uint8_t,
)
from floating_point import float32_t, register_float_ops
from stream import make_stream_t

register_float_ops(float32_t)
stream8_t = make_stream_t(uint8_t)


@hw_func
def plus_one(value: uint8_t) -> uint8_t:
    return value + 1


@struct
class point_t(NamedTuple):
    x: uint8_t
    y: uint8_t

    def _x_value(self) -> uint8_t:
        return self.x

    def area(self) -> uint8_t:
        return self._x_value() * self.y

    def advance(self, dx: uint8_t) -> uint8_t:
        before = self.x
        self.x += dx
        return before

    @hw_func
    def move_y(self, dy: uint8_t) -> None:
        self.y += dy
        return None

    def swap(self):
        self = point_t(x=self.y, y=self.x)

    def swap_fields(self):
        self.x, self.y = self.y, self.x

    def shift_in(self, value: uint8_t):
        [self.x, self.y] = [value, self.x]

    def conditional_move(self, move_x: uint8_t):
        if move_x:
            self.x += 1
        else:
            self.y += 1

    def stateful_step(self, amount: uint8_t) -> uint8_t:
        steps: Reg[uint8_t]
        self.x += amount + steps
        steps += 1
        return self.x

    def increment(self) -> uint4_t:
        self.x += 1
        return self.x

    def x_plus_one(self) -> uint8_t:
        return plus_one(self.x)

    def xfer(self, offset: uint8_t) -> uint8_t:
        return self.x + offset

    def ticks(self) -> uint8_t:
        count: Reg[uint8_t]
        count += 1
        return count

    def xfer_by_class(self, offset: uint8_t) -> uint8_t:
        return point_t.xfer(self, offset)


@struct
class selector_t(NamedTuple):
    index: uint1_t

    def take(self) -> uint1_t:
        before = self.index
        self.index = ~self.index
        return before


@struct
class holder_t(NamedTuple):
    point: point_t

    def advance_point(self, dx: uint8_t) -> uint8_t:
        return self.point.advance(dx)


@hw_func
def make_point(x: uint8_t) -> point_t:
    return point_t(x=x, y=2)


position: Wire[point_t]

def plain_point(x: uint8_t) -> point_t:
    return point_t(x=x, y=3)


@hw_func
def counter_point() -> point_t:
    count: Reg[uint8_t]
    count += 1
    return point_t(x=count, y=0)


CORNER = point_t(x=4, y=5)
CORNER_LIST = [point_t(x=3, y=4)]
NS = types.SimpleNamespace(area=CORNER.area)
XF = stream8_t.xfer
BEAT = stream8_t(data=1, valid=1)


@MAIN(50.0)
def check_struct_method() -> uint8_t:
    cycle: Reg[uint8_t]
    point: point_t = point_t(x=3 + cycle, y=2 + cycle)
    sim_assert(
        point_t(x=2, y=3).area() == 6,
        "pure methods can run on a temporary receiver",
    )
    point.move_y(1)
    area = point.advance(1) + point.x * point.y
    expected: uint8_t = 15 + 8 * cycle + cycle * cycle
    sim_assert(area == expected, "modifying methods update the receiver")
    stepped = point.stateful_step(1)
    sim_assert(stepped == 5 + 2 * cycle, "method Reg state persists per instance")
    sim_assert(point.x_plus_one() == stepped + 1, "methods instantiate other functions")
    sim_assert(point.xfer(2) == point.x + 2, "method names are local to their struct")
    sim_assert(point_t.area(point) == point.area(), "a method called through its class")
    sim_assert(point_t.xfer(point, 2) == point.x + 2, "class form with an argument")
    sim_assert(
        point_t.xfer(offset=3, self=point) == point.x + 3, "receiver passed by keyword"
    )
    sim_assert(point.xfer_by_class(4) == point.x + 4, "class form on self")
    sim_assert(point_t.area(point_t(x=2, y=3)) == 6, "class form on a temporary")
    sim_assert(point_t.area(CORNER) == 20, "class form on a module constant")
    sim_assert(point_t.area(make_point(1 + cycle)) == 2 + 2 * cycle, "on an instance")
    sim_assert(point_t.area(CORNER_LIST[0]) == 12, "on a constant list element")
    sim_assert(NS.area() == 20, "a bound method stored under its own name")
    sim_assert(
        point_t.area(point if cycle else make_point(7))
        == (point.area() if cycle else uint8_t(14)),
        "class form on a conditional expression",
    )
    sim_assert(point_t.area(plain_point(2 + cycle)) == 6 + 3 * cycle, "on a call")
    sim_assert(
        point_t.x_plus_one(counter_point()) == cycle + 2,
        "a receiver from a Reg function is not folded to a constant",
    )
    picks: selector_t = selector_t(index=0)
    corners: point_t[2] = [point_t(x=2, y=2), point_t(x=3, y=3)]
    sim_assert(point_t.area(corners[picks.take()]) == 4, "class form on an element")
    sim_assert(picks.index == 1, "a class-form receiver is evaluated once")
    later: point_t = point_t(x=10, y=0)
    sim_assert(
        point_t.xfer(offset=later.advance(1), self=later) == 21,
        "self= is read in keyword order",
    )
    one_half: float32_t = float32_t.as_const(1.5)
    two_quarter: float32_t = float32_t.as_const(2.25)
    addend: float32_t = two_quarter if cycle else one_half
    sim_assert(
        float32_t.to_uint(float32_t.as_const(1.5), uint8_t) == 1,
        "class form on a constructed constant",
    )
    sim_assert(
        float32_t.to_bits(float32_t.as_const(1.5)) == 0x3FC00000,
        "class form to_bits on a constructed constant",
    )
    sim_assert(
        float32_t.to_uint(addend + addend, uint8_t) == 3 + cycle,
        "class form on an operator result",
    )
    beat: stream8_t = stream8_t(data=7, valid=1)
    ready: uint1_t = cycle
    sim_assert(XF(beat, ready) == ready, "a handshake method under a local alias")
    sim_assert(stream8_t.xfer(BEAT, ready) == ready, "handshake on a constant")
    spare: stream8_t = stream8_t(data=9, valid=1)
    sim_assert(
        stream8_t.xfer(beat if ready else spare, ready) == ready,
        "handshake on a computed receiver",
    )
    read_x = point_t.x_plus_one
    sim_assert(read_x(point) == point.x + 1, "class method bound to a local name")
    ticks = point_t.ticks
    selected: uint8_t = ticks(point) if cycle else uint8_t(0)
    sim_assert(selected == cycle, "an unselected class alias keeps its Reg")
    anded: uint1_t = (cycle != 0) and (ticks(point) == 1)
    sim_assert(anded == (cycle == 1), "a skipped 'and' operand keeps its Reg")
    ored: uint1_t = (cycle == 0) or (ticks(point) == 1)
    sim_assert(ored == 1, "a skipped 'or' operand keeps its Reg")
    holder: holder_t = holder_t(point=point_t(x=4, y=0))
    nested = holder.advance_point(2) + holder.point.x
    sim_assert(nested == 10, "nested method writes back through its owner")
    conditional: point_t = point_t(x=1, y=2)
    conditional.conditional_move(1)
    sim_assert(
        conditional.x == 2 and conditional.y == 2,
        "conditional method writes keep the updated receiver",
    )
    conditional.conditional_move(0)
    sim_assert(
        conditional.x == 2 and conditional.y == 3,
        "methods also return the receiver on fallthrough",
    )
    point_state: Reg[point_t]
    point_state = point_t(x=8 + cycle, y=0)
    state_before = point_state.advance(2)
    state_value = state_before + point_state.x
    expected_state: uint8_t = 18 + 2 * cycle
    sim_assert(
        state_value == expected_state,
        "method writeback updates a Reg-backed receiver",
    )
    # Read both sides of a write, including a result narrowed independently
    # of the receiver. Comparing only the later read misses reordered operands.
    ordered: point_t = point_t(x=15, y=2)
    total = ordered.x + ordered.increment() + ordered.x
    sim_assert(total == 31, "earlier operands retain the old value")
    second: point_t = point_t(x=0, y=1)
    if cycle == 1:
        separate = second.stateful_step(3)
        sim_assert(separate == 3, "each enabled call site owns its register")

    inferred = make_point(5 + cycle)
    inferred.move_y(2)
    sim_assert(inferred.y == 4, "instance results are writable locals")
    sim_assert(
        make_point(1 + cycle).area() == 2 + 2 * cycle, "query on a live instance"
    )
    position = point_t(x=6, y=2)
    position.move_y(3)
    sim_assert(position.y == 5, "method writeback reaches a global wire")
    points: point_t[2] = [point_t(x=5, y=0), point_t(x=9, y=0)]
    index: uint1_t = cycle
    points[index].advance(2)
    sim_assert(points[0].x + points[1].x == 16, "write back one array element")
    guarded: point_t = point_t(x=7, y=0)
    choice: uint8_t = (guarded.advance(3) if cycle else guarded.x) + guarded.x
    sim_assert(choice == 14 + 3 * cycle, "only the selected branch updates self")
    took: uint1_t = (cycle == 0) and (guarded.advance(1) == 7)
    sim_assert(took == (cycle == 0), "short circuit returns a predicate")
    sim_assert(guarded.x == 8 + 2 * cycle, "a skipped operand leaves self alone")
    constant_local = point_t(x=9, y=5)
    constant_local.move_y(1)
    sim_assert(constant_local.y == 6, "constant-initialized locals support writeback")
    constant_local.swap()
    sim_assert(
        constant_local.x == 6 and constant_local.y == 9,
        "replacement reads the old self",
    )
    constant_local.swap_fields()
    sim_assert(
        constant_local.x == 9 and constant_local.y == 6,
        "tuple assignment writes back both fields",
    )
    constant_local.shift_in(7)
    sim_assert(
        constant_local.x == 7 and constant_local.y == 9,
        "list assignment reads all fields before writing back",
    )
    selectors: selector_t[2] = [selector_t(index=0), selector_t(index=1)]
    selector: selector_t = selector_t(index=index)
    prior = selectors[selector.take()].take()
    sim_assert(prior == cycle, "read the original indexed receiver")
    sim_assert(selector.index != index, "evaluate the receiver index once")
    sim_assert(selectors[0].index == selectors[1].index, "write the original slot")
    sim_print(f"{area}:{stepped}:{nested}", debug=True)
    if cycle == 1:
        sim_finish()
    cycle += 1
    return area
