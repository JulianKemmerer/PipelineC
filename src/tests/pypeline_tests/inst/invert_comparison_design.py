# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Known issue: in native simulation, `~` on the result of `==` is Python's integer
NOT, -1 or -2, not the hardware's one-bit NOT.

Comparisons produce uint1_t in hardware (docs/pypeline_guide.md, "Integer arithmetic
result types"). Native simulation's SimVal inherits int's `==` and `!=`, which
return a Python bool, and `~True` is -2 and `~False` is -1. Both are true in an
`if` and in `|`. Inside `&` with a one-bit value they happen to give the hardware's
answer, which hides the bug. Two forms, both printed every cycle:

  - not_three: `~` on an untyped local holding a comparison;
  - not_four: `~` applied to the comparison directly.

Each also drives an `|` and an `if`. The intended values are the hardware's: 1 when
count differs from 3 (or 4), and 0 when it equals it. While the bug is present,
native simulation prints -1 and -2 and the `if` counts every cycle, so the
native/GHDL comparison differs; once fixed, the two agree.
"""

from pypeline import *


@MAIN
def main():
    count: Reg[uint8_t]
    others: Reg[uint8_t]
    is_three = count == 3
    not_three = ~is_three
    not_four = ~(count == 4)
    either = not_three | not_four
    if not_three:
        others = others + 1
    sim_print(
        f"count={count} not_three={not_three} not_four={not_four} "
        f"either={either} others={others}",
        debug=True,
    )
    if count == 5:
        sim_finish()
    count = count + 1
