# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Known issue: a shift by a variable amount builds VHDL that GHDL rejects unless the
amount has exactly ceil(log2(width)) bits for the shifted value's width.

The default soft shifter (operators.soft_shift, registered with
register_left_operator) takes its amount as uint<ceil(log2(width))>_t: uint5_t
for a 32-bit value, uint6_t for 33 bits. The elaborator wires the caller's amount
to that port without converting it, so any other amount width gives
"actual constraints don't match formal ones" in GHDL. Each FORM is one way to
get there:

  - narrow_right: an int33_t shifted right by a uint5_t;
  - wide_right: a uint32_t shifted right by a uint8_t, the usual width of a
    byte-sized count, by 40, which shifts every bit out;
  - narrow_left: a uint12_t shifted left by a uint3_t.

The intended result is Python's, as for any integer operator: the amount's value,
zero-extended when narrower, and a value shifted out entirely when the amount is
the width or more. The design checks it at count 3 and prints it there. While the
bug is present, GHDL rejects the VHDL and the native/GHDL comparison fails; once
fixed, both simulations pass the check. `checked` is typed uint1_t because `~` on
an untyped comparison is wrong in native simulation (#444).
"""

from pypeline import *

FORM = param(
    "FORM", "narrow_right", choices=("narrow_right", "wide_right", "narrow_left")
)


@MAIN
def main():
    count: Reg[uint8_t]
    checked: uint1_t = count == 3
    if FORM == "narrow_right":
        value: int33_t = -256
        amount: uint5_t = count
        result: int33_t = value >> amount
        sim_assert(~checked | (result == -32), "-256 >> 3 is not -32")
        if checked:
            sim_print(f"result={result}", debug=True)
    elif FORM == "wide_right":
        word: uint32_t = 0x80000000
        wide_amount: uint8_t = count + 37
        shifted_out: uint32_t = word >> wide_amount
        sim_assert(~checked | (shifted_out == 0), "0x80000000 >> 40 is not 0")
        if checked:
            sim_print(f"result={shifted_out}", debug=True)
    else:
        small: uint12_t = 1
        small_amount: uint3_t = count
        moved: uint12_t = small << small_amount
        sim_assert(~checked | (moved == 8), "1 << 3 is not 8")
        if checked:
            sim_print(f"result={moved}", debug=True)
    if count == 4:
        sim_finish()
    count = count + 1
