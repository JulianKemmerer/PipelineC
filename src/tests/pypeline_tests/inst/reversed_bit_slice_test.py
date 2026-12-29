# pyright: reportInvalidTypeForm=none
"""Low-index-first scalar slices reverse reads and stores in both simulators."""

from pypeline import *

REVERSED_BYTE = slice(0, 7)


@struct
class word_t(NamedTuple):
    data: int8_t


def make_reverse(first, last):
    @hw_func
    def reverse(x: word_t) -> uint4_t:
        return x.data[first:last]

    return reverse


reverse_middle = make_reverse(2, 5)


@hw_func
def store_in_parameter(x: uint8_t, data: int4_t) -> uint8_t:
    x[2:5] = data
    return x


wire_data: Wire[uint8_t]


@MAIN
def drive_wire():
    wire_data = 0x01
    wire_data[2:5] = uint4_t(0b0101)


@MAIN
def top():
    x: Reg[uint8_t] = 0x01
    done: Reg[uint1_t]
    y: uint8_t = x[REVERSED_BYTE]
    local: int8_t = -127
    middle: uint4_t = reverse_middle(word_t(data=-107))
    local[2:5] = middle
    param_result = store_in_parameter(x, int4_t(-3))
    wire_result: uint8_t = wire_data[0:7]
    sim_assert(middle == 0b1010, "signed field slice must reverse")
    sim_assert(local == -107, "signed local store must reverse")
    sim_assert(wire_result == 0x94, "wire slice and store must reverse")
    if not done:
        sim_assert(y == 0x80, "first register read must reverse")
        sim_assert(param_result == 0x2D, "parameter store must reverse")
        x[REVERSED_BYTE] = uint8_t(0x20)
    else:
        sim_assert(y == 0x20, "register store must reverse")
    sim_print(f"{y} {local} {middle} {param_result} {wire_result}", debug=True)
    if done:
        sim_finish()
    done = 1
