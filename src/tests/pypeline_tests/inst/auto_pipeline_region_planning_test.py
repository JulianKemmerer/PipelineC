#!/usr/bin/env python3
"""Unit tests of AUTO_PIPELINE.PLAN_REGISTERS: the clocks a sweep's next build gives each
AUTO_PIPELINE call site, from the clock goal, its latency= / start_latency= /
max_latency=, a mini-sweep lock inside it, the call sites that share its .latency, and
what the last build missed. Also what it builds on:

  - PipelineScheduler with pipelines inside it held (HeldPipeline), and the stage
    budget that belongs to a number of clocks (budget_for);
  - AutoPipelineRegion's limits and REGION_FOR_HOTSPOT's attribution.

The designs are rows of 2 ns operators, elaborated in this process
(scripted_sweep_backend.py); no tool is needed. PLAN_REGISTERS compares the clocks of
every pipeline it places with GET_PIPELINE_MAP's. The sweep around it is tested by
sweep_evidence_test.py and sweep_cross_main_test.py, real builds of constrained call
sites by auto_pipeline_constraints_test.py.
"""

import contextlib
import functools
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../"))

import AUTO_PIPELINE
import LOGIC
import SWEEP
from pypeline import AUTO_PIPELINE as AUTO_PIPELINE_TAG
from pypeline import Reg, hw_func, pipeline_latency, uint32_t
from scripted_sweep_backend import (
    ELABORATED,
    EMPTY_TABLE,
    FAKE_LOCK,
    M,
    ONE_CALL_SITE,
    make_steps,
)

AL = LOGIC.AutoPipelineLatency
TWO_NS_EACH = {"BIN_OP_XOR": 2.0}


def _plan(state, main, goal_mhz=100):
    """The sweep's plan of a MAIN before its first build"""
    regions = AUTO_PIPELINE.COLLECT_AUTO_PIPELINE_REGIONS(state)
    plan = SWEEP.MainSweepPlan(main, goal_mhz)
    plan.subtrees = AUTO_PIPELINE.COLLECT_CUT_SUBTREES(main, state)
    plan.regions = [region for region in regions if region.inst.startswith(main + M)]
    plan.pipelines = AUTO_PIPELINE.COLLECT_PLANNED_PIPELINES(
        plan.subtrees, plan.regions, state
    )
    return plan


def _place(plans, state):
    """What a sweep iteration does before its synthesis. Placed again, a plan that
    needs_replan has missed its goal. Returns (table, the plans planned again)."""
    table = EMPTY_TABLE(state)
    for plan in plans:
        SWEEP.APPLY_LOCKS(plan, state, table)
    replanned = AUTO_PIPELINE.PLAN_REGISTERS(plans, state, table, {})
    for plan in plans:
        for region in plan.regions:
            if plan in replanned:
                clocks = table[region.inst].GET_TOTAL_LATENCY(state, table)
                assert clocks == region.realized, (region.inst, clocks, region.realized)
    return table, replanned


def _built(plan):
    """The sweep's note that a plan's pipelines are built, and its goal met"""
    plan.realized_snapshot = {}
    plan.needs_replan = False


# Shared by the tests: an elaboration takes seconds
@functools.lru_cache(maxsize=None)
def _twelve_steps():
    state, _region = ONE_CALL_SITE(12)
    (main,) = state.main_mhz
    return state, main


def test_a_clock_goal_gets_the_fewest_clocks_that_meet_it():
    state, main = _twelve_steps()
    # 24 ns of operators, of which 12, 10, 5, 4, 1 and 1 fit in a period
    for goal_mhz, clocks in (
        (40, 0),
        (50, 1),
        (100, 2),
        (125, 2),
        (500, 11),
        (999, 11),
    ):
        plan = _plan(state, main, goal_mhz)
        (region,) = plan.regions
        _place([plan], state)
        assert region.realized == region.cuts == clocks, (goal_mhz, region.realized)
        assert plan.built_cuts == clocks


def test_a_missed_goal_never_gets_the_build_it_had():
    state, main = _twelve_steps()

    def counts(blame):
        plan = _plan(state, main)
        (region,) = plan.regions
        result = []
        for _ in range(5):
            _place([plan], state)
            result.append(region.realized)
            blame(region)
        return result

    # The numbers of clocks that shorten the longest stage: 4, 3, 2 and 1 operators
    assert counts(lambda region: None) == [2, 3, 5, 11, 11]

    def is_in_the_region(region):
        region.grow = True

    assert counts(is_in_the_region) == [2, 3, 5, 11, 11]


def test_a_correction_slows_logic_and_not_registers():
    """A missed goal says that the logic is slower than its delays, not the launch and
    setup that are in each of them, of which a stage has one. If the correction counted
    them too, the budget of a stage would soon be all launch and setup, and the next
    build would get many times the registers it needs."""
    state, main = _twelve_steps()
    steps = [
        logic
        for name, logic in state.FuncLogicLookupTable.items()
        if name.startswith("BIN_OP_XOR")
    ]
    report = {"launch_clock_to_q_ns": 0.9, "setup_ns": 0.1}

    def clocks(step_ns=2.0, correct=lambda plan, region: None):
        plan = _plan(state, main, 125)
        (region,) = plan.regions
        correct(plan, region)
        with contextlib.ExitStack() as patches:
            for logic in steps:
                for name, value in (
                    ("delay_ns", step_ns),
                    ("delay", int(step_ns * 10)),
                    ("delay_components", report),
                ):
                    patches.enter_context(mock.patch.object(logic, name, value))
            _place([plan], state)
        return region.realized

    # 7 of the 8 ns are logic, 1 ns of it per step
    assert clocks() == 1
    for slower, needed in ((1.3, 2), (2.0, 3), (3.0, 5), (4.5, 11)):

        def the_region(plan, region):
            region.scale = slower

        def the_plan(plan, region):
            plan.global_scale = slower

        def the_function(plan, region):
            plan.func_delay_scale[region.func_name] = slower

        assert clocks(1.0 + slower) == needed
        for correct in (the_region, the_plan, the_function):
            assert clocks(correct=correct) == needed, (slower, correct.__name__)


def test_max_latency_is_a_limit_on_every_way_to_ask_for_more():
    state, region = ONE_CALL_SITE(12, max_latency=4, start_latency=4)
    (main,) = state.main_mhz
    for goal_mhz in (50, 500):
        plan = _plan(state, main, goal_mhz)
        _place([plan], state)
        assert plan.regions[0].realized == 4 and plan.regions[0].at_cap()
    # A remembered number of clocks is one too
    plan = _plan(state, main, 40)
    (region,) = plan.regions
    region.start_pending = False
    with mock.patch.object(SWEEP, "LATENCY_MEMORY_AP_FLOORS", {region.key: 9}):
        _place([plan], state)
    assert region.realized == 4 and region.at_cap()


@hw_func
@pipeline_latency(2)
def two_clocks(x: uint32_t) -> uint32_t:
    first: Reg[uint32_t]
    second: Reg[uint32_t]
    result = second
    second = first
    first = x
    return result


@hw_func
def around_two_clocks(x: uint32_t) -> uint32_t:
    return two_clocks(x) ^ 1


def test_max_latency_below_the_calls_inside_is_refused():
    pipe = AUTO_PIPELINE_TAG(around_two_clocks, max_latency=1)

    def a(x: uint32_t) -> uint32_t:
        result: Reg[uint32_t]
        y = result
        result = pipe(x)
        return y

    state = ELABORATED([a], TWO_NS_EACH)
    (main,) = state.main_mhz
    try:
        _place([_plan(state, main)], state)
    except AUTO_PIPELINE.AutoPipelineLatencyInfeasible as err:
        assert "@pipeline_latency calls inside take 2 clocks already" in str(err), err
        assert "max_latency=1" in str(err), err
    else:
        raise AssertionError("max_latency=1 around two clocks was built")


def test_start_latency_counts_the_clocks_of_a_lock_inside():
    """.latency is what start_latency= is compared with, and it includes them. The
    lock's own registers are not the plan's to add or remove."""
    state, region = ONE_CALL_SITE(12, start_latency=5)
    (main,) = state.main_mhz
    plan = _plan(state, main)
    (region,) = plan.regions
    locked = next(
        i for i in state.LogicInstLookupTable if i.startswith(region.inst + M)
    )
    plan.locked[locked] = FAKE_LOCK(locked, state, clocks=2)
    table, _ = _place([plan], state)
    assert (region.realized, region.cuts, plan.built_cuts) == (5, 3, 3)
    assert table[locked].GET_TOTAL_LATENCY(state, table) == 2
    # The start is where a miss grows from
    _place([plan], state)
    assert region.realized > 5 and region.realized - region.cuts == 2
    # Trimmed to nothing, the lock's remain
    plan.trim_to = 0
    _place([plan], state)
    assert (region.realized, region.cuts) == (2, 0)


def test_trimming_leaves_latency_n_alone():
    fixed = AUTO_PIPELINE_TAG(make_steps(3), latency=2)
    free = AUTO_PIPELINE_TAG(make_steps(12))

    def a(x: uint32_t, y: uint32_t) -> uint32_t:
        fixed_result: Reg[uint32_t]
        free_result: Reg[uint32_t]
        result: uint32_t = fixed_result ^ free_result
        fixed_result = fixed(x)
        free_result = free(y)
        return result

    state = ELABORATED([a], TWO_NS_EACH)
    (main,) = state.main_mhz
    plan = _plan(state, main, 250)  # 4 ns: two operators in a stage
    (constant,) = [region for region in plan.regions if region.constraint.is_fixed()]
    (other,) = [region for region in plan.regions if region is not constant]
    _place([plan], state)
    assert (constant.realized, other.realized, plan.built_cuts) == (2, 5, 5)
    # As many as the trim asks for, or the next count below that shortens a stage
    for trim_to, clocks in ((4, 3), (2, 2), (1, 1), (0, 0)):
        plan.trim_to = trim_to
        _place([plan], state)
        assert (constant.realized, other.realized) == (2, clocks), (trim_to, clocks)
        assert plan.built_cuts == clocks and plan.trim_to is None


def test_call_sites_of_one_latency_get_the_same_clocks():
    """Two MAINs at one clock goal share the .latency of one AUTO_PIPELINE object. A
    plan that met its goal isn't planned again, unless the shared call site gets more
    clocks elsewhere."""
    shared = AUTO_PIPELINE_TAG(make_steps(12))

    def a(x: uint32_t) -> uint32_t:
        result: Reg[uint32_t]
        y = result
        result = shared(x)
        return y

    def z(x: uint32_t) -> uint32_t:
        result: Reg[uint32_t]
        y = result
        result = shared(x)
        return y

    state = ELABORATED([a, z], TWO_NS_EACH)
    plans = [_plan(state, main) for main in state.main_mhz]
    (first,), (second,) = (plan.regions for plan in plans)
    assert first.group == second.group
    _place(plans, state)
    assert first.realized == second.realized == 2

    _built(plans[1])  # The first missed: 3 clocks, for the second too
    _, replanned = _place(plans, state)
    assert replanned == plans
    assert first.realized == second.realized == 3

    second.realized = 5  # What it was built with is enough for both
    _built(plans[1])
    plans[0].needs_replan = plans[0].met_timing = True
    _, replanned = _place(plans, state)
    assert replanned == plans[:1] and first.realized == 5


def test_a_call_site_around_call_sites_is_a_pipeline_of_its_own():
    """Its caller doesn't count its clocks, nor it those of the call site inside"""
    inner = AUTO_PIPELINE_TAG(make_steps(12))

    @hw_func
    def around(x: uint32_t) -> uint32_t:
        y: uint32_t = make_steps_before(x)
        return inner(y)

    make_steps_before = make_steps(6)
    outer = AUTO_PIPELINE_TAG(around)

    def a(x: uint32_t) -> uint32_t:
        result: Reg[uint32_t]
        y = result
        result = outer(x)
        return y

    state = ELABORATED([a], TWO_NS_EACH)
    (main,) = state.main_mhz
    plan = _plan(state, main)
    (region,) = plan.regions
    assert "steps" in region.func_name
    (pipeline,) = [p for p in plan.pipelines if region.inst.startswith(p.inst + M)]
    table, _ = _place([plan], state)
    # 12 ns before the inner call site, whose 24 ns take 2 clocks
    assert (region.realized, pipeline.realized) == (2, 1)
    assert table[pipeline.inst].GET_TOTAL_LATENCY(state, table) == 1
    assert plan.built_cuts == 3


def test_a_held_pipeline_is_scheduled_around():
    state, main = _twelve_steps()
    (region,) = _plan(state, main).regions
    order = [
        local
        for stage in AUTO_PIPELINE.GET_PIPELINE_MAP(
            region.inst,
            state.LogicInstLookupTable[region.inst],
            state,
            EMPTY_TABLE(state),
        ).stage_infos
        for level in stage.submodule_level_infos
        for local in level.submodule_insts
    ]
    sixth = order[5]

    def schedule(clocks, input_ns, output_ns, budget_ns=10.0):
        held = AUTO_PIPELINE.HeldPipeline(clocks, input_ns, output_ns)
        return AUTO_PIPELINE.PipelineScheduler(
            region.func_name, state, held=[((sixth,), held)]
        ).at_budget(budget_ns)

    # Behind five operators its 3 ns don't fit: it waits for a register. After its last
    # register 4 ns are gone, so that three of the six operators behind it still fit.
    got = schedule(2, 3.0, 4.0)
    assert got.start_stages[sixth] == 1 and got.latency == 4, got.start_stages
    assert [ns for ns, _path in got.longest_paths] == [10.0, 3.0, 0.0, 10.0, 6.0]
    # Without registers it is an operator of that delay, 1 ns here
    got = schedule(0, 1.0, None, 11.0)
    assert sixth not in got.start_stages and got.latency == 2, got.start_stages
    assert [ns for ns, _path in got.longest_paths] == [11.0, 10.0, 2.0]


def test_the_budget_of_a_number_of_clocks():
    """The smallest stage budget for which a clock goal asks for at most that many"""
    state, main = _twelve_steps()
    (region,) = _plan(state, main).regions
    scheduler = AUTO_PIPELINE.PipelineScheduler(region.func_name, state)
    near = 2 * AUTO_PIPELINE.SCHEDULE_RESOLUTION_NS
    # 12, 6, 4, 3, 3 and 2 operators in a stage
    for clocks, ns in ((0, 24), (1, 12), (2, 8), (3, 6), (4, 6), (5, 4)):
        budget_ns = scheduler.budget_for(clocks)
        assert ns <= budget_ns < ns + near, (clocks, budget_ns)
        assert scheduler.at_budget(budget_ns).latency <= clocks
    # No budget asks for more than 11: two operators don't fit in this one either. A
    # budget near 0 would give a call site with start_latency=11 a huge scale, and a
    # trim would first take the registers of every other pipeline of the MAIN.
    for clocks in (11, 20):
        budget_ns = scheduler.budget_for(clocks)
        assert 4 - near < budget_ns < 4, (clocks, budget_ns)
        assert scheduler.at_budget(budget_ns).latency == 11


class _FakePlan:
    def __init__(self, main_inst, regions):
        self.main_inst = main_inst
        self.regions = regions


class _FakeParserState:
    def __init__(self, func_to_instances):
        self.FuncToInstances = func_to_instances


def test_region_caps_and_hotspot_attribution():
    fixed = AUTO_PIPELINE.AutoPipelineRegion(f"main{M}r0", AL(latency=2), "key_fixed", "core")
    capped = AUTO_PIPELINE.AutoPipelineRegion(f"main{M}r1", AL(max_latency=3), None, "core2")
    started = AUTO_PIPELINE.AutoPipelineRegion(f"main{M}r2", AL(start_latency=1), "key_s", "core3")
    assert capped.group == ("inst", capped.inst) and fixed.group == "key_fixed"
    assert started.start_pending and not fixed.start_pending

    plan = _FakePlan("main", [fixed, capped, started])
    ps = _FakeParserState(
        {
            "leaf": {f"main{M}r0{M}leaf"},
            "shared": {f"main{M}r0{M}x", f"main{M}r1{M}x"},
            "outside": {f"main{M}glue"},
            "elsewhere": {f"other_main{M}r0{M}leaf"},
        }
    )
    assert AUTO_PIPELINE.REGION_FOR_HOTSPOT("leaf", plan, ps) is fixed
    assert AUTO_PIPELINE.REGION_FOR_HOTSPOT("shared", plan, ps) is None  # two groups
    assert AUTO_PIPELINE.REGION_FOR_HOTSPOT("outside", plan, ps) is None
    assert AUTO_PIPELINE.REGION_FOR_HOTSPOT("elsewhere", plan, ps) is None
    assert AUTO_PIPELINE.REGION_FOR_HOTSPOT("leaf", _FakePlan("main", []), ps) is None


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("[PASS]", name, flush=True)
    print("All AUTO_PIPELINE region planning unit tests passed.")
