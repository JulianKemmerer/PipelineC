"""A local assigned a constant in each arm of a runtime `if` holds the last
arm's constant after the `if` (#411's constant form).

Native simulation runs the arm the condition picks, so `k` is 4 on the first
cycle and 3 after it. Elaboration binds each arm's constant in turn as an
elaboration-time value, so the hardware always takes the else arm's 4, and
GHDL prints k=4 every cycle. One form per -D FORM=...: `if` (an if/else) and
`ternary` (`k = 3 if count > 1 else 4`, which lowers to the same `if`).
Registered as known_issues:if_branch_const_<form>_known_issue (pypeline_sim_debug,
native against GHDL; XFAIL while they differ).
"""

from pypeline import *

FORM = param("FORM", "if", choices=("if", "ternary"))


@MAIN
def main():
    count: Reg[uint8_t]
    count += 1
    if FORM == "if":
        if count > 1:
            k = 3
        else:
            k = 4
    else:
        k = 3 if count > 1 else 4
    out: uint8_t = k
    # The arm's constant, through a hardware local declared before the `if`
    want: uint8_t = 4
    if count > 1:
        want = 3
    sim_print(f"count={count} k={out}", debug=True)
    sim_assert(out == want, "k holds the constant of the arm taken")
    if count == 3:
        sim_finish()
