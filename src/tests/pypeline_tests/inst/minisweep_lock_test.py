#!/usr/bin/env python3
"""Unit tests of what a mini-sweep locks in the instances of a repeated helper: which of
them get the boundary register banks they share (SWEEP.SET_MINISWEEP_BOUNDARY_STRATEGY),
no lock for a helper that meets the goal without registers inside, and a deeper one when
the locked helper still fails in the whole design (SWEEP.DEEPEN_LOCK).

No tool is needed. Which instances may be locked is tested by sweep_cross_main_test.py,
and real mini-sweeps by auto_pipeline_region_minisweep_test.py and
region_root_minisweep_test.py.
"""

import os
import sys
from contextlib import ExitStack
from types import SimpleNamespace
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../")
)

import AUTO_PIPELINE
import SWEEP
import SYN
from pypeline import AUTO_PIPELINE as AUTO_PIPELINE_TAG
from pypeline import Reg, hw_func, uint32_t
from scripted_sweep_backend import (
    CLOCKS,
    ELABORATED,
    EMPTY_TABLE,
    FAKE_LOCK,
    FakeLogic,
    FakeParserState,
    M,
    make_steps,
)


def _chain(*callees):
    """The plan of a MAIN that calls these functions in a row, with every `step` locked:
    (plan, parser state, the instances of step)"""
    main = FakeLogic("main")
    funcs = {name: FakeLogic(name) for name in callees}
    insts = {"main": main}
    for i, name in enumerate(callees):
        main.CALL(f"{name}_{i}", funcs[name])
        insts[f"main{M}{name}_{i}"] = funcs[name]
    ps = FakeParserState(insts)
    plan = SWEEP.MainSweepPlan("main", 100.0)
    steps = [inst for inst in insts if insts[inst].func_name == "step"]
    for inst in steps:
        plan.locked[inst] = FAKE_LOCK(inst, ps)
    return plan, ps, steps


def test_a_row_shares_one_boundary_bank_per_edge():
    plan, ps, insts = _chain(*["step"] * 10)
    assert SWEEP.SET_MINISWEEP_BOUNDARY_STRATEGY(plan, "step", "topology_output", ps)
    diag = plan.mini_sweep_boundary_diagnostics["step"]
    assert len(diag["direct_edges"]) == len(insts) - 1
    assert diag["selected_outputs"] == insts[:-1]
    assert diag["selected_inputs"] == []
    assert all(not plan.locked[inst].has_input_regs for inst in insts)
    assert all(plan.locked[inst].has_output_regs for inst in insts[:-1])
    assert not plan.locked[insts[-1]].has_output_regs

    assert SWEEP.SET_MINISWEEP_BOUNDARY_STRATEGY(plan, "step", "topology_input", ps)
    assert not plan.locked[insts[0]].has_input_regs
    assert all(plan.locked[inst].has_input_regs for inst in insts[1:])
    assert all(not plan.locked[inst].has_output_regs for inst in insts)


def test_an_edge_does_not_cross_an_operation():
    plan, ps, _insts = _chain("step", "op", "step")
    assert SWEEP.FIND_DIRECT_LOCKED_BOUNDARY_EDGES(plan, "step", ps) == []


def test_banks_respect_the_no_io_pragma_and_change_the_fingerprint():
    plan, ps, insts = _chain("step", "step")
    ps.func_marked_no_add_io_regs.add("step")
    SWEEP.SET_MINISWEEP_BOUNDARY_STRATEGY(plan, "step", "topology_output", ps)
    diag = plan.mini_sweep_boundary_diagnostics["step"]
    assert not diag["selected_inputs"] and not diag["selected_outputs"]
    assert len(diag["uncovered_edges"]) == 1
    without_banks = SWEEP.PLAN_PLACEMENT_FINGERPRINT(plan)
    ps.func_marked_no_add_io_regs.clear()
    SWEEP.SET_MINISWEEP_BOUNDARY_STRATEGY(plan, "step", "topology_output", ps)
    assert SWEEP.PLAN_PLACEMENT_FINGERPRINT(plan) != without_banks
    assert plan.locked[insts[0]].has_output_regs


def test_fanout_and_fanin_share_a_bank():
    # One producer bank covers all fanout edges; one consumer bank covers all
    # fanin edges.  This is why a real bipartite cover is preferable to an
    # instance-order greedy walk.
    outputs, inputs, uncovered = SWEEP._MIN_COST_BIPARTITE_BOUNDARY_COVER(
        [("a", "b"), ("a", "c")], {"a": 8}, {"b": 8, "c": 8}, True
    )
    assert (outputs, inputs, uncovered) == (["a"], [], [])
    outputs, inputs, uncovered = SWEEP._MIN_COST_BIPARTITE_BOUNDARY_COVER(
        [("a", "c"), ("b", "c")], {"a": 8, "b": 8}, {"c": 8}, True
    )
    assert (outputs, inputs, uncovered) == ([], ["c"], [])


def test_a_helper_that_meets_the_goal_whole_is_not_locked():
    """An isolated helper that already meets timing needs no IO-only lock.

    The repeated-hotspot escalation deliberately happens early.  This keeps
    it harmless for a repeated helper such as Divider's one-step function
    when its isolated implementation already meets the target: a successful
    probe without registers must leave all instances untouched rather than adding two
    clocks of input/output registers to each one.
    """
    plan, ps, _insts = _chain("step", "step")
    plan.locked = {}
    plan.subtrees = ["main"]
    met = SimpleNamespace(met_timing=True, initial_guess_latency=0)
    with (
        mock.patch.object(
            AUTO_PIPELINE,
            "FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL",
            lambda *a: True,
        ),
        mock.patch.object(
            SWEEP, "DO_COARSE_THROUGHPUT_SWEEP", return_value=(met, 0, None)
        ) as sweep,
    ):
        assert not SWEEP.RUN_HOTSPOT_MINISWEEP("step", plan, ps)
    assert sweep.call_count == 1
    assert plan.locked == {}


def test_a_lock_that_fails_inside_the_design_gets_deeper():
    """Two rows of four 2 ns operators, locked at one clock each (2 + 2 operators). One
    more clock would leave a stage of two operators, so the next lock has three. After
    that no register shortens a stage."""
    row = make_steps(4)

    @hw_func
    def two_rows(x: uint32_t) -> uint32_t:
        y: uint32_t = row(x)
        return row(y)

    pipe = AUTO_PIPELINE_TAG(two_rows)

    def a(x: uint32_t) -> uint32_t:
        result: Reg[uint32_t]
        y = result
        result = pipe(x)
        return y

    ps = ELABORATED([a], {"BIN_OP_XOR": 2.0})
    (main,) = ps.main_mhz
    (row_func,) = [f for f in ps.FuncToInstances if f.startswith("steps")]
    first, second = sorted(ps.FuncToInstances[row_func])
    plan = SWEEP.MainSweepPlan(main, 100.0)

    with ExitStack() as stack:
        for module, name in (
            (AUTO_PIPELINE, "WRITE_ALL_NON_ZERO_CLK_VHDL_FILES"),
            (SYN, "WRITE_REGISTERS_ESTIMATE_FILE"),
            (SYN, "WRITE_AREA_ESTIMATE_FILE"),
        ):
            stack.enter_context(mock.patch.object(module, name, lambda *a: None))

        state = SWEEP.InstSweepState()
        state.coarse_latency = 1
        _tpl, candidate = SWEEP.BUILD_COARSE_CANDIDATE(first, state, ps)
        for inst in (first, second):
            plan.locked[inst] = SWEEP.MiniSweepLock(1, candidate["concrete"])
        assert SWEEP.DEEPEN_LOCK(plan, row_func, ps)
        assert [lock.latency for lock in plan.locked.values()] == [3, 3]
        assert not SWEEP.DEEPEN_LOCK(plan, row_func, ps)
        assert [lock.latency for lock in plan.locked.values()] == [3, 3]

    # The first row's output bank, which the two share, is a clock too
    params = SimpleNamespace(
        TimingParamsLookupTable=SWEEP.APPLY_LOCKS(plan, ps, EMPTY_TABLE(ps))
    )
    assert sorted(CLOCKS(inst, ps, params) for inst in (first, second)) == [3, 4]


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("[PASS]", name, flush=True)
    print("All mini-sweep lock unit tests passed.")
