"""A stateful function in an operand Python skips (issue #460).

Native simulation runs each counter only in the cycles that select its ternary
arm, or that reach its `and`/`or` operand. The hardware advances it every
cycle, so pypeline_sim_debug.py reports MISMATCH.

Registered in known_issues_tests.py.
"""

from pypeline import MAIN, Reg, hw_func, sim_finish, sim_print, uint1_t, uint8_t


@hw_func
def count_ternary() -> uint8_t:
    n: Reg[uint8_t]
    n += 1
    return n


@hw_func
def count_and() -> uint8_t:
    n: Reg[uint8_t]
    n += 1
    return n


@hw_func
def count_or() -> uint8_t:
    n: Reg[uint8_t]
    n += 1
    return n


@MAIN(50.0)
def top() -> uint8_t:
    cycle: Reg[uint8_t]
    c: uint1_t = cycle[0]
    zero: uint8_t = 0
    a: uint8_t = count_ternary() if c else zero
    b: uint1_t = c and (count_and() > 2)
    d: uint1_t = c or (count_or() > 2)
    sim_print(f"{a},{b},{d}", debug=True)
    if cycle == 5:
        sim_finish()
    cycle += 1
    return a
