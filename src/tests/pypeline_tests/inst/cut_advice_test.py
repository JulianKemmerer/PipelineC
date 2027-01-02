#!/usr/bin/env python3
"""SWEEP.ANALYZE_TIMING_EVIDENCE's cut advice on elaborated designs: the registers that
AUTO_PIPELINE's schedule for the clock goal would place on a failing path. No tool runs,
neither in the test nor for the advice."""

import os
import sys
from types import SimpleNamespace
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../")
)

import AUTO_PIPELINE
import LOGIC
import SWEEP
import SYN
from pypeline import AUTO_PIPELINE as AUTO_PIPELINE_TAG
from pypeline import Reg, uint32_t
from scripted_sweep_backend import ELABORATED, EMPTY_TABLE, M, make_steps


def _cached_widths(widths, _state):
    """SYN.CACHED_OPERATOR_WIDTH_DELAYS of a delay cache with three adders"""
    cached = {("PLUS", 1): 1.0, ("PLUS", 8): 3.0, ("PLUS", 16): 4.0}
    return {width: cached[width] for width in widths if width in cached}


def _advice(state, start, end, goal_mhz=100):
    """The advice on a failing path from a register of `start` to one of `end`"""
    (main,) = state.main_mhz
    registers = {"start_reg_name": "launch/Q", "end_reg_name": "capture/D"}
    path = SimpleNamespace(path_group="clk", path_elements=None, **registers)
    cells = {main: {"cells": [("launch/Q", start), ("capture/D", end)]}}
    clock = {"main": main, "constrained_name": "clk", "target_mhz": goal_mhz}
    context = {
        "_parser_state": state,
        "_timing_lookup": EMPTY_TABLE(state),
        "clock_targets": [clock],
    }
    evidence = {"clock": "clk", "timing": {"check": "setup", "slack_ns": -1.0}}
    patches = {
        "PATH_CELLS_BY_MAIN": mock.Mock(return_value=cells),
        "LEAST_LAUNCH_AND_SETUP_NS": mock.Mock(return_value=(0.0, 0.0)),
        "CACHED_OPERATOR_WIDTH_DELAYS": _cached_widths,
        "OPERATOR_WIDTH_DELAYS": mock.Mock(side_effect=AssertionError("ran a tool")),
    }
    with mock.patch.multiple(SYN, **patches):
        return SWEEP.ANALYZE_TIMING_EVIDENCE([path], context, [evidence])[0]


def test_a_register_follows_the_operators_that_fit_in_the_goal():
    steps = make_steps(8)

    def eight_steps(x: uint32_t) -> uint32_t:
        return steps(x)

    state = ELABORATED([eight_steps], {"BIN_OP_XOR": 2.0, "eight_steps": 16.0})
    (main,) = state.main_mhz
    advice = _advice(state, main, main)
    assert advice["status"] == "graph_interval_planner_estimate", advice
    assert advice["analysis_scope"] == "measured_interval"
    assert advice["root_instance"] == main and advice["target_period_ns"] == 10.0
    # Five of the eight 2 ns operators
    assert advice["planner_stage_delays_ns"] == [10.0, 6.0], advice
    assert advice["planner_predicted_root_stage_ns"] == 10.0
    assert advice["planner_added_stage_boundary_count"] == 1
    assert advice["bottleneck"] is None
    schedule = AUTO_PIPELINE.PipelineScheduler(main, state).at_budget(10.0)
    stages = AUTO_PIPELINE.INSTANCE_STAGES(main, schedule)
    fifth = max(
        inst
        for inst, first_and_last in stages.items()
        if inst.count(M) == 2 and first_and_last == (0, 0)
    )
    (register,) = advice["placements"]
    assert (register["instance"], register["stage"]) == (fifth, 0), register
    assert register["kind"] == "instance_output"
    assert register["affected_outputs"] == [LOGIC.RETURN_WIRE_NAME]
    # No report prices the operators apart from their registers
    assert advice["prediction_scope"] == "graph_cutset_found_but_interval_cost_unknown"
    assert advice["measured_path_meets_target"] is None
    assert advice["bypass_analysis"] == "not_established"


def test_operators_longer_than_the_goal():
    def xor_then_add(x: uint32_t, y: uint32_t) -> uint32_t:
        return (x ^ y) + y

    delays_ns = {"BIN_OP_XOR": 2.0, "BIN_OP_PLUS": 5.0, "xor_then_add": 7.0}
    state = ELABORATED([xor_then_add], delays_ns)
    (main,) = state.main_mhz
    # 4 ns per stage: half of the adder, from the delay cache
    advice = _advice(state, main, main, goal_mhz=250)
    after, inside = advice["placements"]
    assert after["kind"] == "instance_output" and "XOR" in after["function"], after
    assert inside["kind"] == "bit_internal" and "PLUS" in inside["function"], inside
    assert (inside["stage"], inside["bit_width"]) == (1, 32), inside
    assert inside["bit_boundaries"] == [16], inside
    assert advice["planner_stage_delays_ns"] == [2.0, 4.0, 4.0], advice
    # 1 ns: the adder fits in 32 pieces, but an XOR can't be split
    advice = _advice(state, main, main, goal_mhz=1000)
    assert advice["bottleneck"]["function"] == after["function"], advice["bottleneck"]
    assert advice["bottleneck"]["floor_ns"] == 2.0, advice["bottleneck"]


def test_a_stateful_caller_leaves_its_auto_pipeline_call():
    pipe = AUTO_PIPELINE_TAG(make_steps(8))

    def around_pipe(x: uint32_t) -> uint32_t:
        launched: Reg[uint32_t]
        result = pipe(launched)
        launched = x
        return result

    state = ELABORATED([around_pipe], {"BIN_OP_XOR": 2.0, "steps": 16.0})
    (main,) = state.main_mhz
    advice = _advice(state, main + M + "@state:launched", main)
    assert advice["analysis_scope"] == "automatic_pipeline_region", advice
    assert advice["path_root_instance"] == main, advice
    region = advice["root_instance"]
    assert region.startswith(main + M) and region.count(M) == 1, advice
    (register,) = advice["placements"]
    assert register["instance"].startswith(region + M), advice
    assert advice["prediction_scope"] == (
        "automatic_pipeline_region_planner_estimate_surrounding_logic_unpriced"
    ), advice
    assert advice["measured_path_meets_target"] is None, advice


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
