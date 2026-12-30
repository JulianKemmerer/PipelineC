"""A constructor that leaves a field out makes it 0 where it replaces an older
value too: a local, a register, a feedback wire, a field, an array element, a
global wire and a method's self."""

from pypeline import *


@struct
class point_t(NamedTuple):
    x: uint8_t
    y: uint8_t

    def move(self, x: uint8_t):
        self = point_t(x=x)


@struct
class padded_t(NamedTuple):
    data: uint8_t
    pad: uint8_t = 0


@struct
class shape_t(NamedTuple):
    tag: uint8_t
    center: point_t
    corners: point_t[2]


whole_wire: Wire[point_t]
field_wire: Wire[shape_t]


def is_point(point: point_t, x: uint8_t, y: uint8_t) -> uint1_t:
    return (point.x == x) & (point.y == y)


@MAIN
def locals_main():
    count: Reg[uint8_t]

    point: point_t = point_t(x=1, y=2)
    point = point_t(x=count)
    sim_assert(is_point(point, count, 0), "local")
    emptied: point_t = point_t(x=1, y=2)
    emptied = point_t()
    sim_assert(is_point(emptied, 0, 0), "constructor with no field")
    padded: padded_t = padded_t(data=1, pad=2)
    padded = padded_t(data=count)
    sim_assert(padded.pad == 0, "field with a declared default")
    moved: point_t = point_t(x=1, y=2)
    moved.move(count)
    sim_assert(is_point(moved, count, 0), "self in a method")

    # Written under a condition that hardware checks at run time
    branch: point_t = point_t(x=1, y=2)
    if count == 1:
        branch = point_t(x=9)
        sim_assert(is_point(branch, 9, 0), "in the branch")
    branch_y: uint8_t = 2
    if count == 1:
        branch_y = 0
    sim_assert(branch.y == branch_y, "after the branch")

    # Written, or declared again, in an unrolled loop
    for i in range(2):
        point = point_t(x=count + i)
        sim_assert(is_point(point, count + i, 0), "local in a loop")
        point.y = 7
        again: point_t = point_t(x=count + i)
        sim_assert(is_point(again, count + i, 0), "local declared again")
        again.y = 7
    again: point_t = point_t(x=again.y + count)
    sim_assert(is_point(again, count + 7, 0), "local declared again from itself")
    pair: point_t[2] = [point_t(1, count), point_t(count, 4)]
    pair: point_t[2] = [point_t(x=pair[1].x), point_t(y=pair[0].y)]
    sim_assert(is_point(pair[0], count, 0), "list declared again from itself")
    sim_assert(is_point(pair[1], 0, count), "its second struct")

    sim_print(f"{point.x} {branch.x} {branch.y}", debug=True)
    if count == 2:
        sim_finish()
    count += 1


@MAIN
def paths_main():
    count: Reg[uint8_t]

    shape: shape_t = shape_t(7, point_t(1, 2), [point_t(3, 4), point_t(5, 6)])
    shape.center = point_t(x=count)
    sim_assert(is_point(shape.center, count, 0), "field")
    shape.corners[1] = point_t(y=count)
    sim_assert(is_point(shape.corners[1], 0, count), "array element")
    sim_assert(is_point(shape.corners[0], 3, 4), "other array element")
    sim_assert(shape.tag == 7, "other field")

    # The outer constructor gives every field, the nested ones don't
    nested: shape_t = shape_t(7, point_t(1, 2), [point_t(3, 4), point_t(5, 6)])
    nested = shape_t(8, point_t(x=count), [point_t(y=count), point_t(1, 2)])
    sim_assert(is_point(nested.center, count, 0), "nested struct")
    sim_assert(is_point(nested.corners[0], 0, count), "struct in a nested array")
    points: point_t[2] = [point_t(1, 2), point_t(3, 4)]
    points = [point_t(x=count), point_t()]
    sim_assert(is_point(points[0], count, 0), "list")
    sim_assert(is_point(points[1], 0, 0), "list's second struct")

    # The value is read before the zeros replace it
    source: shape_t = shape_t(7, point_t(count, 2), [point_t(count, 4), point_t(5, 6)])
    source.center = point_t(x=source.center.x + 1)
    sim_assert(is_point(source.center, count + 1, 0), "field from itself")
    source.corners[0] = point_t(y=source.corners[0].x + 1)
    sim_assert(is_point(source.corners[0], 0, count + 1), "element from itself")
    source.corners = [point_t(x=source.corners[1].x), point_t(x=source.corners[0].y)]
    sim_assert(is_point(source.corners[0], 5, 0), "list from itself")
    sim_assert(is_point(source.corners[1], count + 1, 0), "swapped element")

    count += 1


@MAIN
def registers_main():
    count: Reg[uint8_t]
    state: Reg[point_t] = point_t(x=1, y=5)
    padded: Reg[padded_t] = padded_t(data=1, pad=5)
    shape: Reg[shape_t]

    expected: uint8_t[3] = [5, 0, 0]
    sim_assert(state.y == expected[count], "register")
    sim_assert(padded.pad == expected[count], "register field with a declared default")
    sim_assert(is_point(shape.center, count, 0), "register's field")
    if count == 0:
        state = point_t(x=count + 2)
    elif count == 1:
        sim_assert(state.x == 2, "given field of a register")
        state = point_t()
    else:
        sim_assert(state.x == 0, "register after a constructor with no field")
    padded = padded_t(data=count)
    shape.center = point_t(x=shape.center.x + 1)

    count += 1


@MAIN
def wires_main():
    count: Reg[uint8_t]
    feedback: Feedback[point_t]

    sim_assert(is_point(feedback, count, 0), "feedback wire")
    feedback = point_t(x=count)
    whole_wire = point_t(x=1, y=2)
    whole_wire = point_t(x=count)
    sim_assert(is_point(whole_wire, count, 0), "global wire")
    field_wire.center = point_t(x=1, y=2)
    field_wire.center = point_t(x=count)
    sim_assert(is_point(field_wire.center, count, 0), "field of a global wire")

    count += 1
