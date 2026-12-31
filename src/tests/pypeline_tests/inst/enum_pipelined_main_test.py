"""The wire a pipelined @MAIN writes comes from a stage that starts undefined in
hardware, which prints as 0, also for an enum whose first member isn't 0. Runs without
--comb, so the sweep gives the MAIN stages."""

from pypeline import *


@enum
class mode_t:
    FAST = 1
    SLOW = 2


@struct
class job_t(NamedTuple):
    arg: uint8_t
    mode: mode_t


request: Wire[job_t]
response: Wire[job_t]


@MAIN(50.0)
def pipelined():
    result: uint8_t = request.arg
    for i in range(8):
        result = (result * request.arg) + 3
    response = job_t(arg=result, mode=request.mode)


@MAIN(50.0)
def main() -> job_t:
    count: Reg[uint8_t]
    request = job_t(arg=count, mode=mode_t.SLOW)
    mode: uint8_t = response.mode
    if count == 0:
        sim_assert(~(mode == mode_t.SLOW), "the MAIN has no stages")
    sim_print(f"{count} {response.arg} {mode}", debug=True)
    if count == 20:
        sim_finish()
    count += 1
    return response
