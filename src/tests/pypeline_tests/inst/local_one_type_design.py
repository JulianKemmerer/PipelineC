"""Known issue: a declaration executed again does not start the local fresh in
both simulators, a scalar declared without a value is not zero in native
simulation, and an unannotated local bound to a wider value disagrees.

A local has one type. A declaration without a value starts it at zero. A
declaration executed again (in a later unrolled iteration, or a second
annotation of the same name) starts the local fresh, at zero or at its
initializer, like the first one. A later binding without an annotation keeps
the local's type, so an integer value is truncated to it, as for any typed
local. Each FORM (-D FORM=...) asserts that behavior:

- fresh_struct: `record: pair_t` in each iteration. The hardware keeps the
  previous iteration's field write; native simulation reads zero.
- fresh_scalar: `count: uint8_t` in each iteration. Native simulation keeps the
  previous iteration's value; the hardware reads zero.
- first_read_scalar: `unset: uint8_t` read before any write, no loop. Native
  simulation binds nothing and raises UnboundLocalError; the hardware reads
  zero.
- wider_value: `value = data` then `value = value + 128`, no loop. The hardware
  truncates to `value`'s first type, uint8_t; native simulation keeps the
  9-bit sum.

Each form uses its own name: native simulation reads every annotation in the
function, whichever FORM branch it is in, so a shared name would give the
wider_value form a declared type and hide its bug.

Registered in known_issues_tests.py as
local_one_type_<form>_known_issue (pypeline_sim_debug, native against GHDL,
expect_fail=True). inst/local_one_type_test.py has the forms that should be
elaboration errors. Inventory:
issues_inventory.md#issue-425
"""

from pypeline import (
    MAIN,
    NamedTuple,
    Reg,
    sim_assert,
    sim_finish,
    sim_print,
    struct,
    uint8_t,
    uint16_t,
)


@struct
class pair_t(NamedTuple):
    lo: uint8_t
    hi: uint8_t


@MAIN
def top() -> uint16_t:
    cycle: Reg[uint8_t]
    data: uint8_t = cycle + 128
    answer: uint16_t = 0
    expected: uint16_t = 0
    if FORM == "fresh_struct":
        for i in range(2):
            record: pair_t
            if i == 0:
                record.hi = data
            else:
                answer = record.hi
    elif FORM == "fresh_scalar":
        for i in range(2):
            count: uint8_t
            if i == 0:
                count = data
            else:
                answer = count
    elif FORM == "first_read_scalar":
        unset: uint8_t
        answer = unset
    elif FORM == "wider_value":
        value = data
        value = value + 128
        answer = value
        truncated: uint8_t = data + 128
        expected = truncated
    sim_print(f"answer={answer}", debug=True)
    sim_assert(answer == expected)
    if cycle == 2:
        sim_finish()
    cycle += 1
    return answer
