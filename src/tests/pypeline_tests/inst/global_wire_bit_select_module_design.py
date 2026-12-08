# pyright: reportInvalidTypeForm=none
"""The imported module of global_wire_bit_select_test.py: it declares the wires
w and s, reads bits of w and stores a bit of s by their bare names. env holds
an imported module's wires under module-prefixed keys."""

from pypeline import *

w: Wire[uint4_t]
s: Wire[uint4_t]


@MAIN
def drive_w():
    w = 0b1010


# w[3] is the function's first read of w, w[3:2] the second
@MAIN
def read_w():
    bit: uint1_t = w[3]
    bits: uint2_t = w[3:2]
    sim_print(f"w[3]={bit} w[3:2]={bits}", debug=True)
    sim_assert(bit == 1, "w[3] of 0b1010")
    sim_assert(bits == 2, "w[3:2] of 0b1010")


@MAIN
def drive_s():
    s = 0
    s[3] = 1


@MAIN
def read_s():
    sim_print(f"s={s}", debug=True)
    sim_assert(s == 8, "s after s = 0 and s[3] = 1")
