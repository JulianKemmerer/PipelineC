# pyright: reportInvalidTypeForm=none
"""Reg state in simulation-only functions (@sim_output, @sim_input) in native
simulation. Run only via the multi-MAIN runner
(pypeline_sim.py sim_only_reg_state_test.py --run N).

Each register is checked every cycle it runs, against a Python count of the
earlier cycles its check ran in (from the reset, for a register that resets):
- each call site of a @sim_output has its own registers: two sites in one
  body, one of them skipped in most cycles, where it holds its value; so do
  two @hw_func instances that call it from one line, and two loop iterations;
- the registers start from their initial value and update once per cycle:
  each check runs at most once per cycle;
- a @sim_input keeps Reg state: a simulation-only @MAIN counts cycles in a
  register and drives the reset pin once, at the end of RESET_CYCLE;
- they reset like registers of the MAIN that calls them: under
  reset_registers="all" a plain Reg resets, under the default policy only a
  Reg[T, RESET] does, and a simulation-only @MAIN, which names no policy,
  resets only its Reg[T, RESET], with the reset of its clock.
The cycle count the checks use comes from that @sim_input, which runs once
per cycle, first, whatever the @sim_output gating does. An @final(sim) hook
checks how many times each check ran, so a run in which a call never happened
does not pass.
"""

import sys, os

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)

from pypeline import (
    MAIN,
    RESET,
    Input,
    Reg,
    final,
    hw_func,
    make_clock,
    make_reset,
    sim_finish,
    sim_input,
    sim_output,
    uint1_t,
    uint8_t,
)

CYCLES = 9
RESET_CYCLE = 5  # the reset pin is 1 in this cycle, so registers reset at its end
INIT = 5  # initial value of every checked register

# The pin the @sim_input drives (so it gets no cycle-0 pulse), as the primary
# reset of the clock every hardware MAIN names: the simulation-only MAINs run
# on that clock and take its reset
rst: Input[uint1_t] = make_reset()
clk = make_clock(100.0, reset=rst)

# Mutable containers, not rebound module names: simulation-only bodies run
# against a detached snapshot of this module's globals.
_cycle = [-1]  # the cycle running now; drive_reset advances it
_expected = {}  # check name -> its register's expected value, INIT if absent
_last = {}  # check name -> the cycle it last ran in
_runs = {}  # check name -> how many times it ran
# Checks whose registers reset at the end of RESET_CYCLE
_RESETS = ("all policy", "default-policy RESET", "sim-only RESET")
# @sim_output call sites, by the number their hardware MAIN passes
_SITES = {
    1: "site A",
    2: "site B",
    3: "instance 1",
    4: "instance 2",
    5: "iteration 0",
    6: "iteration 1",
    7: "all policy",
}


def _check(name, value):
    """Check that a register holds INIT plus the number of earlier cycles its
    check ran in, and that the check runs at most once per cycle."""
    assert _last.get(name) != _cycle[0], f"cycle {_cycle[0]}: {name} ran twice"
    _last[name] = _cycle[0]
    want = _expected.get(name, INIT)
    assert (
        int(value) == want
    ), f"cycle {_cycle[0]}: {name} register is {int(value)}, expected {want}"
    _expected[name] = want + 1
    _runs[name] = _runs.get(name, 0) + 1


@MAIN
@sim_input
def drive_reset():
    # Registered first, so it runs first in every cycle, once: it starts the
    # cycle for the checks, and forgets the counts of the registers that the
    # last cycle's reset reset
    _cycle[0] += 1
    if _cycle[0] == RESET_CYCLE + 1:
        for name in _RESETS:
            _expected.pop(name, None)
    # A plain register of a simulation-only MAIN never resets, so this count
    # runs on through the reset it drives
    count: Reg[uint8_t] = INIT
    _check("sim_input count", count)
    rst = 1 if count == INIT + RESET_CYCLE else 0
    count += 1


@sim_output
def count_calls(site: uint8_t):
    seen: Reg[uint8_t] = INIT
    _check(_SITES[int(site)], seen)
    seen += 1


@sim_output
def count_with_reset():
    seen: Reg[uint8_t, RESET] = INIT
    _check("default-policy RESET", seen)
    seen += 1


@hw_func
def instance(site: uint8_t):
    count_calls(site)


@MAIN(clk)
def calls():
    # The default reset policy: only Reg[T, RESET] registers reset
    cycle: Reg[uint8_t]
    count_calls(1)
    if (cycle == 0) | (cycle == 3) | (cycle == 6):
        count_calls(2)
    instance(3)
    if (cycle == 0) | (cycle == 4):
        instance(4)
    for i in range(2):
        if (i == 0) | (cycle == 2):
            count_calls(5 + i)
    count_with_reset()
    cycle += 1


@MAIN(clk, reset_registers="all")
def all_policy():
    count_calls(7)


@MAIN
@sim_output
def sim_only():
    plain: Reg[uint8_t] = INIT
    resets: Reg[uint8_t, RESET] = INIT
    _check("sim-only plain", plain)
    _check("sim-only RESET", resets)
    plain += 1
    resets += 1


@MAIN
@sim_output
def finish():
    # Registered last: runs after every check of the last cycle
    if _cycle[0] == CYCLES - 1:
        sim_finish()


@final(sim=True)
def every_check_ran():
    every = (
        "site A",
        "instance 1",
        "iteration 0",
        "all policy",
        "default-policy RESET",
        "sim_input count",
        "sim-only plain",
        "sim-only RESET",
    )
    want = dict.fromkeys(every, CYCLES)
    want.update({"site B": 3, "instance 2": 2, "iteration 1": 1})
    assert _cycle[0] == CYCLES - 1, _cycle
    assert _runs == want, _runs
    print(f"sim_only_reg_state_test: {CYCLES} cycles, {len(want)} registers checked")
