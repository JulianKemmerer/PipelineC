"""A leading underscore and a hyphen in the source basename stay out of the
generated entity names (issue #440).

The simulation-control builders put the source location, which includes the
basename, in an entity name, and the two identical additions merge into one
instance named after the file.
"""

from pypeline import MAIN, Reg, sim_assert, sim_finish, sim_print, uint8_t


@MAIN
def top():
    count: Reg[uint8_t]
    step: Reg[uint8_t]
    # Two identical additions, merged into one instance
    a = count + step
    b = count + step
    sim_print(f"count={count} a={a} b={b}", debug=True)
    sim_assert(a == b, "merged sums differ")
    if count == 3:
        sim_finish()
    count += 1
    step += 2
