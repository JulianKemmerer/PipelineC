"""Exercise match priority, exhaustive enum dispatch and indexed subjects in both simulators."""

import os
import sys
from typing import NamedTuple

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../.."))

from pypeline import (
    MAIN,
    Reg,
    enum,
    hw_func,
    sim_assert,
    sim_call,
    sim_finish,
    sim_print,
    sim_reset,
    struct,
    uint1_t,
    uint8_t,
)


@enum
class phase_t:
    FIRST = 0
    SECOND = 1
    THIRD = 2


class phases:
    state = phase_t


@struct
class sample_t(NamedTuple):
    phase: phase_t


@hw_func
def step() -> phase_t:
    phase: Reg[phase_t]
    old: phase_t = phase
    match phase:
        case phase_t.FIRST:
            phase = phase_t.SECOND
        case phase_t.SECOND:
            phase = phase_t.THIRD
        case phase_t.THIRD:
            phase = phase_t.FIRST
    return old


@hw_func
def decode(sample: sample_t, enabled: uint1_t) -> uint8_t:
    result: uint8_t = 0
    match sample.phase:
        case phase_t.FIRST | phases.state.SECOND if enabled:
            result = 10
        case 0:
            result = 20
        case _:
            result = 30
    return result


@hw_func
def indexed(values: uint8_t[2], i: uint1_t) -> uint8_t:
    result: uint8_t = 0
    match values[i]:
        case 3 | 5:
            result = 1
        case _ if i:
            result = 2
    return result


@hw_func
def guarded_constant(enabled: uint1_t) -> uint8_t:
    result: uint8_t = 0
    match phase_t.SECOND:
        case phase_t.FIRST if enabled:
            result = 1
        case phase_t.SECOND if enabled:
            result = 2
    return result


@MAIN
def top():
    cycle: Reg[uint8_t]
    phase = step()
    sample: sample_t
    sample.phase = phase
    d = decode(sample, cycle[0])
    table: uint8_t[2] = [3, 8]
    v = indexed(table, cycle[0])
    g = guarded_constant(cycle[0])
    sim_print(f"cycle={cycle} decoded={d} indexed={v} guarded={g}", debug=True)
    if cycle == 0:
        sim_assert(d == 20, "FIRST falls through its guard")
    if cycle == 1:
        sim_assert(d == 10, "SECOND matches the guarded alternative")
    if cycle == 2:
        sim_assert(d == 30, "THIRD takes the default")
    if cycle == 3:
        sim_assert(d == 10, "FIRST matches its guard on the next lap")
    if cycle[0]:
        sim_assert(g == 2, "guard on a matching constant subject")
        sim_assert(v == 2, "guarded wildcard")
    else:
        sim_assert(g == 0, "guard declines a matching constant subject")
        sim_assert(v == 1, "literal alternative")
    if cycle == 5:
        sim_finish()
    cycle += 1


def test_matches():
    sim_reset()
    assert [sim_call(step) for _ in range(4)] == [0, 1, 2, 0]
    for phase, expected in zip(phase_t, [(20, 10), (30, 10), (30, 30)]):
        for enabled in (0, 1):
            assert sim_call(decode, sample_t(phase), enabled) == expected[enabled]
    for values, i, expected in [
        ([5, 0], 0, 1),
        ([8, 5], 1, 1),
        ([9, 8], 1, 2),
        ([9, 8], 0, 0),
    ]:
        assert sim_call(indexed, values, i) == expected


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
