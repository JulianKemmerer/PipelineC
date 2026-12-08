# pyright: reportInvalidTypeForm=none
"""The imported module of global_wire_bit_select_design.py: it declares the wire
w, and its imported_* forms read or store bits of w by the bare name w."""

from pypeline import *

FORM = param(
    "FORM",
    "imported_bit",
    help="How the design reaches a bit of a global wire: see global_wire_bit_select_design.py",
    choices=("imported_bit", "imported_slice", "imported_store", "top_first_read"),
)

w: Wire[uint4_t]

if FORM == "imported_store":

    @MAIN
    def drive_w():
        w = 0
        w[3] = 1

else:

    @MAIN
    def drive_w():
        w = 0b1010


if FORM == "imported_bit":

    @MAIN
    def read_w():
        bit: uint1_t = w[3]
        sim_print(f"w[3]={bit}", debug=True)
        sim_assert(bit == 1, "w[3] of 0b1010")
        sim_finish()

elif FORM == "imported_slice":

    @MAIN
    def read_w():
        bits: uint2_t = w[3:2]
        sim_print(f"w[3:2]={bits}", debug=True)
        sim_assert(bits == 2, "w[3:2] of 0b1010")
        sim_finish()

elif FORM == "imported_store":

    @MAIN
    def read_w():
        sim_print(f"w={w}", debug=True)
        sim_assert(w == 8, "w after w = 0 and w[3] = 1")
        sim_finish()
