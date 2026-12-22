# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""`~` on a comparison is a one-bit NOT, 1 or 0, in native simulation and GHDL
(issue #444).

Comparisons produce uint1_t in hardware
(docs/pypeline_guide.md#integer-arithmetic-result-types). Native simulation's
SimVal returns a uint1_t SimVal from its own comparisons. Before the fix, `==`
and `!=` came from int and the orderings fell back to int's result, a Python
bool, so `~` gave Python's integer NOT: -1 or -2, both true in an `if` and in
`|`. Forms, printed and asserted every cycle:

  - not_three: `~` on an untyped local holding `==`;
  - not_four: `~` applied to `==` directly;
  - not_below: `~` applied to `<` directly;
  - same: `~` applied to `!=` directly;
  - flipped: `~` applied to `==` with the constant on the left.

`either` drives an `|` and `others` counts an `if`. Registered in
native_vs_vhdl_sim (pypeline_sim_debug.py, --comb): native simulation and
cocotb + GHDL print the same values every cycle, and the sim_asserts hold in both.
"""

from pypeline import *


@MAIN
def main():
    count: Reg[uint8_t]
    others: Reg[uint8_t]
    is_three = count == 3
    not_three = ~is_three
    not_four = ~(count == 4)
    not_below = ~(count < 2)
    same = ~(count != 1)
    flipped = ~(2 == count)
    either = not_three | not_four
    if not_three:
        others = others + 1
    sim_print(
        f"count={count} not_three={not_three} not_four={not_four} "
        f"not_below={not_below} same={same} flipped={flipped} either={either} "
        f"others={others}",
        debug=True,
    )
    sim_assert(not_three == (count != 3), "~ of a local bound to ==")
    sim_assert(not_four == (count != 4), "~ of ==")
    sim_assert(not_below == (count >= 2), "~ of <")
    sim_assert(same == (count == 1), "~ of !=")
    sim_assert(flipped == (count != 2), "~ of == with the constant on the left")
    sim_assert(either == 1, "| of two inverted comparisons")
    sim_assert(others == count + (count < 3), "if on an inverted comparison")
    if count == 5:
        sim_finish()
    count = count + 1
