"""Design under test for issue #491, an ``@enum`` field of a struct that Python computes.

The build writes the member's integer value where VHDL needs the member's name, so GHDL
rejects the generated module. Native simulation is right. The struct can also be an
element of a module-level list, or what a plain Python function returns.

-D FORM=struct  the whole struct, into a typed local
-D FORM=field   its enum field alone
"""

from pypeline import *

FORM = param("FORM", "struct", choices=("struct", "field"))


@enum
class mode_t:
    IDLE = 0
    SLOW = 2


@struct
class job_t(NamedTuple):
    arg: uint8_t
    mode: mode_t


JOB = job_t(arg=5, mode=mode_t.SLOW)


@MAIN
def main():
    mode: uint8_t
    if FORM == "struct":
        job: job_t = JOB
        mode = job.mode
    else:
        mode = JOB.mode
    sim_print(f"mode: {mode}", debug=True)
    sim_assert(mode == 2, "the mode is SLOW")
    sim_finish()
