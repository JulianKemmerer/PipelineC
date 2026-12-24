# pyright: reportInvalidTypeForm=none
"""A struct or array local bound without an annotation has value semantics.

Hardware copies the value when the local is bound, so a store through it changes
only that local (issue #438).
"""

from typing import NamedTuple

from pypeline import (
    MAIN,
    hw_func,
    sim_assert,
    sim_finish,
    sim_output,
    struct,
    uint8_t,
)


@struct
class record_t(NamedTuple):
    value: uint8_t
    data: uint8_t[2]


@hw_func
def make_record(a: uint8_t) -> record_t:
    return record_t(value=a, data=[a, a])


class Box:
    def __init__(self):
        self.mem = [0, 0, 0, 0]


MEM = [0, 0, 0, 0]
ADDED = [0, 0, 0, 0]
BOX = Box()


@sim_output
def record(a: uint8_t):
    for i in range(4):
        value = a + i
        mem = MEM
        mem[i] = value
        added = ADDED
        added[i] += value
        box = BOX
        box.mem[i] = value
    expected = [a, a + 1, a + 2, a + 3]
    assert MEM == expected
    assert ADDED == expected
    assert BOX.mem == expected


@MAIN
def top(a: uint8_t) -> uint8_t:
    record(a)

    arr: uint8_t[2] = [1, 2]
    copy = arr
    copy[0] = 7
    sim_assert(copy[0] == 7)
    sim_assert(arr[0] == 1)

    wide: uint8_t[2] = [250, 2]
    added = wide
    added[0] += 10
    added[1] = a + 300
    sim_assert(added[0] == 4)
    sim_assert(added[1] == 44)
    sim_assert(wide[0] == 250)
    sim_assert(wide[1] == 2)

    grid: uint8_t[2][2] = [[1, 2], [3, 4]]
    grid_copy = grid
    grid_copy[1][0] = 9
    row = grid[0]
    row[1] = 8
    sim_assert(grid_copy[1][0] == 9)
    sim_assert(row[1] == 8)
    sim_assert(grid[1][0] == 3)
    sim_assert(grid[0][1] == 2)

    initial = record_t(value=a, data=[1, 2])
    by_attr = initial
    by_attr.value = 7
    by_name = initial
    by_name["value"] = 8
    added_field = initial
    added_field.value += 9
    nested = initial
    nested.data[1] = 6
    sim_assert(by_attr.value == 7)
    sim_assert(by_name.value == 8)
    sim_assert(added_field.value == 9)
    sim_assert(nested.data[1] == 6)
    sim_assert(initial.value == a)
    sim_assert(initial.data[1] == 2)

    called = make_record(a)
    called.value = 5
    called.data[0] = 4
    sim_assert(called.value == 5)
    sim_assert(called.data[0] == 4)

    first, second = initial, arr
    first.value = 11
    second[1] = 12
    sim_assert(first.value == 11)
    sim_assert(second[1] == 12)
    sim_assert(initial.value == a)
    sim_assert(arr[1] == 2)

    chained = also_chained = arr
    chained[0] = 13
    sim_assert(chained[0] == 13)
    sim_assert(arr[0] == 1)

    sim_finish()
    return arr[0]
