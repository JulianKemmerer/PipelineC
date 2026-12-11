# pyright: reportInvalidTypeForm=none
"""A scalar local declared without a value starts at zero, in native
simulation and GHDL (the scalar forms of #425).

top declares three uint8_t locals without a value and reads each one:

- before any write;
- in each iteration of an unrolled loop, written in the first iteration and
  read in the second;
- a second time in straight-line code, after a write.

Each reads zero. Native simulation binds a declaration without a value to a
zero (pypeline._TypedAnnAssignRewriter Rule 3), and elaboration drives the
declared local from a zero constant (PY_TO_LOGIC.FuncElaborator._declare_var).
The value written before a declaration runs again is data, never zero. Before
the fix, native simulation left a scalar declaration unbound: the first read
raised UnboundLocalError, and the other two kept data (128 on the first cycle).

Registered in native_vs_vhdl_sim (pypeline_sim_debug.py, --comb): native
simulation and cocotb + GHDL print the same values every cycle, and the
sim_asserts hold in both. The remaining #425 forms are known issues in
inst/local_one_type_design.py and inst/local_one_type_test.py
(issues_inventory.md#issue-425).
"""

from pypeline import MAIN, Reg, sim_assert, sim_finish, sim_print, uint8_t


@MAIN
def top() -> uint8_t:
    cycle: Reg[uint8_t]
    data: uint8_t = cycle + 128  # never zero
    # Read before any write
    unset: uint8_t
    first_read: uint8_t = unset
    # Declared in each unrolled iteration: the second starts at zero again
    in_loop: uint8_t = 0
    for i in range(2):
        count: uint8_t
        if i == 0:
            count = data
        else:
            in_loop = count
    # Declared again after a write
    again: uint8_t = data
    again: uint8_t
    redeclared: uint8_t = again
    sim_print(
        f"first_read={first_read} in_loop={in_loop} redeclared={redeclared}",
        debug=True,
    )
    sim_assert(first_read == 0, "a scalar read before any write")
    sim_assert(in_loop == 0, "a scalar declared again in a loop")
    sim_assert(redeclared == 0, "a scalar declared again")
    if cycle == 2:
        sim_finish()
    cycle += 1
    return first_read | in_loop | redeclared
