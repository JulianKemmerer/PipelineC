"""An enum that nothing has written is its first member, which need not be 0: a
register, a local, a struct's field and a global wire."""

from pypeline import *


@enum
class mode_t:
    FAST = 1
    SLOW = 2


@struct
class job_t(NamedTuple):
    arg: uint8_t
    mode: mode_t


write_only_wire: Wire[mode_t]
read_back_wire: Wire[mode_t]


@MAIN
def main():
    count: Reg[uint8_t]
    register: Reg[mode_t]
    job: Reg[job_t]
    local: mode_t

    is_slow: uint1_t = count == 1
    sim_assert(register == mode_t.FAST, "register")
    sim_assert(job.mode == mode_t.FAST, "struct field")
    sim_assert(local == mode_t.FAST, "local")
    if is_slow:
        write_only_wire = mode_t.SLOW
        read_back_wire = mode_t.SLOW
    sim_assert((read_back_wire == mode_t.SLOW) == is_slow, "global wire read back")

    sim_print(f"{count} {is_slow}", debug=True)
    if count == 2:
        sim_finish()
    count += 1


@MAIN
def reader():
    count: Reg[uint8_t]
    is_slow: uint1_t = count == 1
    sim_assert((write_only_wire == mode_t.SLOW) == is_slow, "global wire written")
    sim_assert((write_only_wire == mode_t.FAST) == (count != 1), "global wire default")
    count += 1
