# pyright: reportInvalidTypeForm=none
"""A struct or array local bound without an annotation has value semantics.

Hardware copies the value when the local is bound, so a store through it changes
only that local (issue #438).
"""

from typing import NamedTuple

from pypeline import (
    MAIN,
    Reg,
    char_t,
    hw_func,
    sim_assert,
    sim_finish,
    sim_output,
    sim_print,
    struct,
    uint8_t,
    uint16_t,
)


@struct
class record_t(NamedTuple):
    value: uint8_t
    data: uint8_t[2]


@hw_func
def make_record(a: uint8_t) -> record_t:
    return record_t(value=a, data=[a, a])


@hw_func
def poke_wide(p: uint16_t[2], v: uint16_t) -> uint16_t:
    x = p
    x[0] = v
    return p[0]


@hw_func
def wide_table(a: uint8_t) -> uint16_t[2]:
    return WIDE_TABLE


class Box:
    def __init__(self):
        self.mem = [0, 0, 0, 0]


WIDE_TABLE = [1, 2]
MEM = [0, 0, 0, 0]
ADDED = [0, 0, 0, 0]
BOX = Box()


@sim_output
def record(a: uint8_t):
    ADDED[:] = [0, 0, 0, 0]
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
def top() -> uint8_t:
    count: Reg[uint8_t] = 3
    a: uint8_t = count
    count += 7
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
    sim_assert(added[1] == a + 44)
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
    sim_assert(added_field.value == a + 9)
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

    text: uint8_t[2][2] = [[1, 2], [3, 4]]
    text_copy = text
    text_copy[0] = "xy"
    wrapped = text
    wrapped[0] = [300, 400]
    driven = text
    driven[1] = [a, a]

    words: char_t[2][2]
    words_copy = words
    words_copy[0] = "hi"

    assigned: uint16_t[2]
    assigned = [1, 2]
    assigned_copy = assigned
    assigned_copy[0] = 9
    sim_assert(assigned[0] == 1)

    held: Reg[uint16_t[2]]
    held_copy = held
    held_copy[0] = 9
    sim_assert(held_copy[0] == 9)
    sim_assert(held[0] != 9)

    by_position: uint16_t = poke_wide([1, 2], 9)
    by_keyword: uint16_t = poke_wide(v=9, p=[3, 4])
    sim_assert(by_position == 1)
    sim_assert(by_keyword == 3)

    returned = wide_table(a)
    returned[0] = 9
    again = wide_table(a)
    sim_assert(again[0] == 1)

    rows: uint16_t[2][2]
    rows = [[1, 2], [3, 4]]
    one_row = rows[0]
    one_row[1] = 8
    sim_assert(rows[0][1] == 2)

    narrowed: uint16_t[2]
    narrowed = [70000, 2]
    stored = narrowed
    stored[1] = 70001
    sim_assert(narrowed[0] == 4464)
    sim_assert(stored[1] == 4465)

    sim_print(
        f"wide={assigned_copy[0]},{assigned[0]} held={held_copy[0]},{held[0]}",
        debug=True,
    )
    sim_print(f"args={by_position},{by_keyword}", debug=True)
    sim_print(f"returned={returned[0]},{again[0]}", debug=True)
    sim_print(f"row={one_row[1]},{rows[0][1]}", debug=True)
    sim_print(f"narrowed={narrowed[0]},{stored[1]}", debug=True)
    held = [5, 6]

    sim_print(f"copy={copy[0]},{arr[0]} added={added[0]},{added[1]}", debug=True)
    sim_print(f"grid={grid_copy[1][0]},{row[1]},{grid[1][0]},{grid[0][1]}", debug=True)
    sim_print(
        f"fields={by_attr.value},{by_name.value},{added_field.value},"
        f"{nested.data[1]},{initial.value},{initial.data[1]}",
        debug=True,
    )
    sim_print(
        f"called={called.value},{called.data[0]} "
        f"unpacked={first.value},{second[1]},{arr[1]}",
        debug=True,
    )
    sim_print(
        f"rows={text_copy[0][0]},{text_copy[0][1]},{wrapped[0][0]},"
        f"{wrapped[0][1]},{driven[1][0]},{text[0][0]},{text[1][0]}",
        debug=True,
    )
    sim_print(
        f"words={chr(words_copy[0][0])}{chr(words_copy[0][1])},{words[0][0] == 0}",
        debug=True,
    )

    if a == 24:
        sim_finish()
    return arr[0]
