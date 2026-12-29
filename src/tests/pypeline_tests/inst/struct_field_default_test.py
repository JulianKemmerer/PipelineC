"""A struct field left at its default of 0 has the field's type: `~` of it has the
field's width, also when only constants are given and for an array field."""

from pypeline import *


@struct
class padded_t(NamedTuple):
    data: uint8_t
    pad: uint8_t = 0
    lanes: uint8_t[2] = [0, 0]


@MAIN
def main():
    count: Reg[uint8_t]
    typed: padded_t = padded_t(data=count)
    untyped = padded_t(data=count)
    constant = padded_t(data=3)
    pads: uint16_t[4]
    pads[0] = ~typed.pad
    pads[1] = ~untyped.pad
    pads[2] = ~constant.pad
    pads[3] = ~untyped.lanes[1]
    for i in range(4):
        sim_assert(pads[i] == 0xFF, "an omitted field should be a uint8_t 0")
    sim_print(f"{typed.data} {untyped.data} {constant.data}", debug=True)
    if count == 2:
        sim_finish()
    count += 1
