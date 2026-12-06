# pyright: reportInvalidTypeForm=none
"""Both simulators include prints from the full sim_finish() cycle.

The finisher calls a helper that requests a stop. Both print after the
request, and two other MAINs print the wire value on either side of the
finisher's registration.

It catches two ways to lose a line. A native simulation that stops at the
sim_finish() call drops the helper's and the finisher's later prints. A
std.env.finish that stops GHDL inside the delta cycle calling it drops any
print process GHDL has not yet run at that clock edge, and the run still
passes (issue #361); the generated finish comes from a postponed process.

Registered in native_vs_vhdl_sim_tests.py through pypeline_sim_debug.py,
which fails while either log lacks a line of the finishing cycle.
"""

import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)

from pypeline import MAIN, Reg, Wire, hw_func, sim_finish, sim_print, uint1_t, uint8_t

NUM_CYCLES = 3

# The finisher's count, for both watchers to print
count_w: Wire[uint8_t]


@MAIN
def watcher():
    sim_print(f"watcher count={count_w}", debug=True)


@hw_func
def stop_at(c: uint8_t) -> uint1_t:
    if c == NUM_CYCLES:
        sim_finish()
        sim_print(f"after sim_finish count={c}", debug=True)
    return c == NUM_CYCLES


@MAIN
def finisher():
    c: Reg[uint8_t]
    c = c + 1
    sim_print(f"finisher c={c}", debug=True)
    done = stop_at(c=c)
    sim_print(f"after stop_at count={c} done={done}", debug=True)
    count_w = c


@MAIN
def late_watcher():
    sim_print(f"late_watcher count={count_w}", debug=True)
