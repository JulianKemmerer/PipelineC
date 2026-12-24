"""Known issue: native simulation misses a declaration nested in an unrolled loop or a
compile-time `if`.

It reads declarations, and the names their types use, only from the function's outer
statements. The hardware is right in each FORM (-D FORM=...):

- reg: a register declared inside the `if` is unbound (UnboundLocalError).
- if_type, loop_type: the type's name is bound inside the `if`, or by the loop, and the
  local silently keeps the bits that its type drops.
- loop_struct: a struct declared without a value, with its type bound by the loop, is
  unbound.

Both types of a loop are the same, since a local has one type (issues_inventory.md#issue-425).
inst/conditional_feedback_design.py has the Feedback form. Registered in
known_issues_tests.py as nested_declaration_<form>_known_issue (native simulation,
expect_fail=True). Inventory: issues_inventory.md#issue-146
"""

from pypeline import (
    MAIN,
    NamedTuple,
    Reg,
    param,
    sim_assert,
    sim_finish,
    struct,
    uint4_t,
    uint8_t,
)

FORM = param("FORM", "reg", choices=("reg", "if_type", "loop_type", "loop_struct"))


@struct
class pair_t(NamedTuple):
    lo: uint8_t
    hi: uint8_t


@MAIN
def test():
    count: Reg[uint8_t]
    wide: uint8_t = count + 30
    low_bits: uint4_t = wide
    if FORM == "reg":
        seen: Reg[uint8_t]
        sim_assert(seen == count)
        seen += 1
    elif FORM == "if_type":
        nibble_t = uint4_t
        nibble: nibble_t = wide
        sim_assert(nibble == low_bits)
    elif FORM == "loop_type":
        for value_t in (uint4_t, uint4_t):
            value: value_t = wide
            sim_assert(value == low_bits)
    elif FORM == "loop_struct":
        for word_t in (pair_t, pair_t):
            word: word_t
            word.lo = wide
            sim_assert((word.lo == wide) & (word.hi == 0))
    if count == 3:
        sim_finish()
    count += 1
