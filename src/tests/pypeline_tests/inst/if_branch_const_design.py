"""A local that is a constant at elaboration time ignores a runtime `if` (#411's
silent forms).

Native simulation runs the arm the condition picks. Elaboration keeps the
constant as an elaboration-time value and makes no mux, so the hardware holds
one constant every cycle and GHDL fails the sim_assert. One form per
-D FORM=...:

- if: an if/else whose arms assign 3 and 4. The hardware always has 4, the else
  arm's.
- ternary: `k = 3 if count > 1 else 4`, which lowers to the same `if`.
- rebound_const: `k = 4` before an `if` that assigns 3. The hardware always has
  3, the arm's.
- rebound_one_arm: `k = 4` before an `if` that assigns a runtime value. The
  hardware always has 4, the constant from before the `if`.
- rebound_both_arms: the same with a runtime value in both arms.

Registered as known_issues:if_branch_const_<form>_known_issue (pypeline_sim_debug,
native against GHDL; XFAIL while they differ).
"""

from pypeline import *

FORM = param(
    "FORM",
    "if",
    choices=("if", "ternary", "rebound_const", "rebound_one_arm", "rebound_both_arms"),
)


@MAIN
def main():
    count: Reg[uint8_t]
    count += 1
    if FORM == "if":
        if count > 1:
            k = 3
        else:
            k = 4
    elif FORM == "ternary":
        k = 3 if count > 1 else 4
    else:
        k = 4
        if FORM == "rebound_const":
            if count > 1:
                k = 3
        elif FORM == "rebound_one_arm":
            if count > 1:
                k = count + 7
        else:
            if count > 1:
                k = count + 7
            else:
                k = count + 1
    out: uint8_t = k
    # The value of the arm taken, through a hardware local declared before the `if`
    want: uint8_t = 4
    if count > 1:
        if FORM in ("rebound_one_arm", "rebound_both_arms"):
            want = count + 7
        else:
            want = 3
    elif FORM == "rebound_both_arms":
        want = count + 1
    sim_print(f"count={count} k={out}", debug=True)
    sim_assert(out == want, "k holds the value of the arm taken")
    if count == 3:
        sim_finish()
