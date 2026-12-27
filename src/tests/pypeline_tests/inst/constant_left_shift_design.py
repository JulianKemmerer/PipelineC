# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Known issue #480: a plain Python integer shifted left by a variable amount keeps only
its own bits in hardware, and native simulation keeps them all.

A plain integer gets the smallest type that holds it (uint3_t for 5, int3_t for -4), and a
left shift keeps the type of its left operand, so the bits that move past it are lost.
Native simulation shifts a Python integer, which has no width. Each FORM is one place
where the integer can come from:

- literal: written in the shift, 5 and -4.
- constant: a module constant, a factory's argument, a loop's index and an untyped local,
  each of them 5.

The amounts have exactly the bits that the shifter takes for these types, so issue #443
doesn't stop the build. Nothing is asserted: the native/GHDL comparison of the printed
values fails while the two differ, and passes once they agree. If the fix refuses the
shift with an error instead, turn this into an error check.
"""

from pypeline import *

FORM = param("FORM", "literal", choices=("literal", "constant"))

FIVE = 5


def make_shift(value):
    @hw_func
    def shift(amount: uint2_t) -> uint16_t:
        return value << amount

    return shift


shift_five = make_shift(5)


@MAIN
def test():
    count: Reg[uint8_t]
    amount: uint2_t = count
    if FORM == "literal":
        positive: uint16_t = 5 << amount
        negative: int16_t = -4 << amount
        sim_print(f"{amount} {positive} {negative}", debug=True)
    else:
        module_constant: uint16_t = FIVE << amount
        argument: uint16_t = shift_five(amount)
        for i in range(5, 6):
            index: uint16_t = i << amount
        five = 5
        local: uint16_t = five << amount
        sim_print(f"{amount} {module_constant} {argument} {index} {local}", debug=True)
    if count == 3:
        sim_finish()
    count += 1
