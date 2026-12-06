# pyright: reportInvalidTypeForm=none
"""Simulation statements in a @sim_input body take effect in native simulation.

A @sim_input body runs once per cycle, at its first call, which in a
pypeline_sim cycle comes from a convergence pass. Those passes silence
sim_print, sim_assert, sim_finish() and @sim_output calls, so the @sim_input
wrapper clears the gating for its body. Here a simulation-only @MAIN over
@sim_input prints, makes a failing check, calls a @sim_output function and,
in cycle STOP_CYCLE, calls sim_finish(). An @final(sim) hook checks that each
took effect in every cycle: the run, registered with --run 20, ends after
STOP_CYCLE + 1 cycles, and the checker still runs on the finishing cycle.
Run only via the multi-MAIN runner
(pypeline_sim.py sim_input_sim_statements_test.py --run 20).
"""

import contextlib
import io
import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)

from pypeline import (
    MAIN,
    Input,
    Output,
    final,
    sim_assert,
    sim_finish,
    sim_input,
    sim_output,
    sim_print,
    uint8_t,
)

STOP_CYCLE = 4

in0: Input[uint8_t]
out0: Output[uint8_t]

# What each statement did. A mutable container, not rebound module names:
# sim-only bodies run against a detached snapshot of this module's globals.
_seen = {"drive": 0, "printed": 0, "assert_failed": 0, "noted": 0, "checked": 0}


@MAIN
def add_one():
    # Hardware: the only MAIN a build would see
    out0 = in0 + 1


@sim_output
def note():
    _seen["noted"] += 1


@MAIN
@sim_input
def drive():
    cycle = _seen["drive"]
    in0 = cycle
    _seen["drive"] += 1
    text = io.StringIO()
    with contextlib.redirect_stdout(text):
        sim_print(f"drive: cycle {cycle}")
    if f"drive: cycle {cycle}" in text.getvalue():
        _seen["printed"] += 1
    try:
        sim_assert(cycle > 200, "drive's sim_assert fails every cycle")
    except AssertionError:
        _seen["assert_failed"] += 1
    note()
    if cycle == STOP_CYCLE:
        sim_finish()


@MAIN
@sim_output
def check():
    assert int(out0) == _seen["checked"] + 1, f"out0 is {int(out0)}"
    _seen["checked"] += 1


@final(sim=True)
def each_statement_took_effect():
    cycles = STOP_CYCLE + 1
    expected = {
        "drive": cycles,
        "printed": cycles,
        "assert_failed": cycles,
        "noted": cycles,
        "checked": cycles,
    }
    assert _seen == expected, f"{_seen}, expected {expected}"
    print(
        f"sim_input_sim_statements_test: {cycles} cycles, every statement in the "
        f"@sim_input body took effect"
    )
