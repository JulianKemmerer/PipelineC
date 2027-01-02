#!/usr/bin/env python3
# In-process unit tests for SWEEP.AT_PLATEAU and SWEEP.STOPPED_IMPROVING, the
# planned sweep's prediction-independent stops.
#
# The bug: under sky130, sweep_floor_detect_design.py at a 100 MHz goal sat
# flat at 51.42 MHz while the cut count grew 25 -> 64, but its soft-floor
# prediction (~37 MHz) was too pessimistic for AT_PREDICTED_FLOOR's band, and
# nothing else stopped a flat run: all 12 iterations ran (iteration_limit).
#
# The second bug: on the same design with a Yosys lacking `abc -fast`, the clock
# moved by more than AT_PLATEAU's 1% from build to build while registers grew
# 3 -> 199, so the sweep ran large builds up to its limit (STOPPED_IMPROVING).
#
# The build-level wiring (stop reason in sweep_history.json, TIMING NOT MET)
# is covered end to end by sweep_floor_detect_test.py; these cases pin the
# detectors' semantics, and one scripted sweep that STOPPED_IMPROVING's count
# (--pipeline_give_up_after) ends it.
import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../")
)

import SWEEP
from scripted_sweep_backend import (
    ELABORATED,
    SCRIPTED_SWEEP,
    ScriptedBackend,
    make_steps,
    path,
)


def rec(mhz, cuts, met=False):
    return {"achieved_mhz": mhz, "cuts": cuts, "met": met}


# The sky130 evidence trace, iterations 1-5 (the fallback ran after iter 5;
# iter 6 measured 51.422 MHz at 43 cuts)
HANDOFF_TRACE = [
    rec(48.991, 2),
    rec(47.956, 2),
    rec(49.358, 7),
    rec(50.597, 11),
    rec(51.422, 25),
]


def test_handoff_trace_stops_at_iter_6():
    # Iter 5 alone (window 49.36/50.60/51.42) is still improving past noise
    assert not SWEEP.AT_PLATEAU(HANDOFF_TRACE[:4], 51.422, 25, 100.0)
    # Iter 6: 50.60/51.42/51.42 is flat within 1 MHz and cuts grew 11 -> 43
    assert SWEEP.AT_PLATEAU(HANDOFF_TRACE, 51.422, 43, 100.0)


def test_still_improving_does_not_stop():
    history = [rec(40.0, 5), rec(45.0, 10)]
    assert not SWEEP.AT_PLATEAU(history, 50.0, 20, 100.0)
    # Just past noise (range == 1% of the target) still counts as moving
    history = [rec(50.0, 5), rec(50.5, 10)]
    assert not SWEEP.AT_PLATEAU(history, 51.0, 20, 100.0)


def test_flat_without_cut_growth_does_not_stop():
    history = [rec(50.0, 10), rec(50.1, 12)]
    assert not SWEEP.AT_PLATEAU(history, 50.0, 10, 100.0)
    assert not SWEEP.AT_PLATEAU(history, 50.0, 9, 100.0)


def test_short_window_does_not_stop():
    assert not SWEEP.AT_PLATEAU([], 50.0, 10, 100.0)
    assert not SWEEP.AT_PLATEAU([rec(50.0, 5)], 50.0, 10, 100.0)


def test_met_or_incomplete_record_does_not_stop():
    assert not SWEEP.AT_PLATEAU([rec(50.0, 5, met=True), rec(50.0, 7)], 50.0, 10, 100.0)
    assert not SWEEP.AT_PLATEAU(
        [{"achieved_mhz": 50.0, "met": False}, rec(50.0, 7)], 50.0, 10, 100.0
    )
    assert not SWEEP.AT_PLATEAU(
        [{"cuts": 5, "met": False}, rec(50.0, 7)], 50.0, 10, 100.0
    )


def test_only_tail_counts():
    # Older non-flat history before the window is irrelevant
    history = [rec(10.0, 1), rec(30.0, 2), rec(50.0, 5), rec(50.2, 8)]
    assert SWEEP.AT_PLATEAU(history, 50.1, 10, 100.0)


def test_window_start_slice_respected():
    # The sweep passes history[plateau_window_start:]; a structural reset
    # that leaves fewer than streak-1 records blocks the stop
    history = [rec(50.0, 5), rec(50.0, 8)]
    start = 1
    assert not SWEEP.AT_PLATEAU(history[start:], 50.0, 10, 100.0)
    assert SWEEP.AT_PLATEAU(history[0:], 50.0, 10, 100.0)


def test_streak_parameter():
    history = [rec(50.0, 5)]
    assert SWEEP.AT_PLATEAU(history, 50.0, 6, 100.0, streak=2)
    assert not SWEEP.AT_PLATEAU(history, 50.0, 6, 100.0, streak=1)


# sweep_floor_detect_design.py at 100 MHz with plain abc: (MHz, registers)
PLAIN_ABC_TRACE = [rec(81.5, 3), rec(74.5, 4), rec(75.7, 5), rec(75.2, 9)]
# A float32 multiply-add at 200 MHz with OpenXC7 that met at its 8th build
SLOW_STARTER = [
    rec(mhz, cuts)
    for cuts, mhz in enumerate([98.1, 101.7, 113.1, 194.7, 145.7, 176.5, 150.4], 1)
]


def test_gives_up_when_nothing_beats_an_earlier_result():
    assert SWEEP.STOPPED_IMPROVING(PLAIN_ABC_TRACE, 77.4, 15, 4) is PLAIN_ABC_TRACE[0]
    # Too early, and a count of 0 never gives up
    assert SWEEP.STOPPED_IMPROVING(PLAIN_ABC_TRACE[:3], 75.2, 9, 4) is None
    assert SWEEP.STOPPED_IMPROVING(PLAIN_ABC_TRACE, 77.4, 15, 0) is None
    # One of the last builds is faster than any before them
    assert SWEEP.STOPPED_IMPROVING(PLAIN_ABC_TRACE, 82.0, 15, 4) is None
    # No more registers than the best build had
    assert SWEEP.STOPPED_IMPROVING(PLAIN_ABC_TRACE, 77.4, 3, 4) is None


def test_default_count_lets_a_slow_starter_go_on():
    # Three builds under 194.7 MHz, then 213: a count of 3 would have stopped it
    assert SWEEP.STOPPED_IMPROVING(SLOW_STARTER[:6], 150.4, 7, 3) is not None
    default = SWEEP.PIPELINE_GIVE_UP_AFTER
    assert SWEEP.STOPPED_IMPROVING(SLOW_STARTER[:6], 150.4, 7, default) is None


def test_reused_measurements_and_met_results_do_not_count():
    reused = dict(rec(75.2, 9), observation_origin="reused_observation")
    history = PLAIN_ABC_TRACE[:3] + [reused]
    assert SWEEP.STOPPED_IMPROVING(history, 77.4, 15, 4) is None
    met = [rec(101.0, 3, met=True)] + PLAIN_ABC_TRACE[1:]
    assert SWEEP.STOPPED_IMPROVING(met, 77.4, 15, 4) is None


def test_the_sweep_gives_up_after_the_count():
    # Each build slower than the first, and never flat. The goal is low enough
    # for the registers to keep growing over many builds.
    measured = [20.4, 18.6, 19.3, 18.2, 19.0, 18.0, 19.5, 18.8] * 2
    from pypeline import uint32_t

    steps = make_steps(64)

    def main(x: uint32_t) -> uint32_t:
        return steps(x)

    def sweep(give_up_after):
        state = ELABORATED([main], {"BIN_OP_XOR": 2.0}, goal_mhz=25)
        (inst,) = state.main_mhz

        def rule(*_):
            return [path(inst, 1000 / measured[len(backend.calls) - 1])]

        backend = ScriptedBackend(rule, True)
        extra = [(SWEEP, "PIPELINE_GIVE_UP_AFTER", give_up_after)]
        failures = SCRIPTED_SWEEP(state, backend, extra).sweep_timing_failures
        ((_, _, achieved, reason),) = failures
        return reason.split(":")[0], len(backend.calls), achieved

    assert sweep(4) == ("plateau", 5, 20.4)
    assert sweep(2) == ("plateau", 3, 20.4)
    reason, builds, achieved = sweep(0)
    assert builds > 5 and achieved == 20.4, (reason, builds, achieved)


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"  {t.__name__}: ok")
    print(f"All {len(tests)} sweep plateau unit tests passed.")
