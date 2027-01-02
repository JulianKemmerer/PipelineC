#!/usr/bin/env python3
"""Unit tests of AUTO_PIPELINE.PipelineScheduler: small hardware functions are elaborated in this
process, given the operator delays of DELAYS_NS, and scheduled. No tool is needed.

Every schedule a test makes is also lowered (PLACE_SCHEDULE) and compared with the
stages AUTO_PIPELINE.GET_PIPELINE_MAP builds from it (_check_realized): the clocks,
and the stage every submodule starts in.
"""

import contextlib
import functools
import io
import json
import math
import os
import sys
import tempfile
import types
from typing import NamedTuple
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../")
)

import AUTO_PIPELINE
import LOGIC
import PY_TO_LOGIC
import RAW_VHDL
import SWEEP
import SYN
from pypeline import (
    Reg,
    hw_func,
    pipeline_latency,
    struct,
    uint1_t,
    uint4_t,
    uint32_t,
    uint33_t,
)

M = LOGIC.SUBMODULE_MARKER
# By the start of the operator's name. Everything else is wiring.
DELAYS_NS = {
    "BIN_OP_PLUS": 4.0,
    "BIN_OP_MINUS": 4.0,
    "BIN_OP_XOR": 1.0,
    "BIN_OP_AND": 1.0,
    "MUX_uint32_t": 1.0,
}


@struct
class pair_t(NamedTuple):
    a: uint32_t
    b: uint32_t


def _width_delays(widths, _parser_state):
    """SYN.OPERATOR_WIDTH_DELAYS without a tool: half the bits take half the time of
    the 32-bit operator in DELAYS_NS"""

    def of_32_bits(op):
        return next(ns for name, ns in DELAYS_NS.items() if op in name)

    return {(op, bits): of_32_bits(op) * bits / 32 for op, bits in widths}


SYN.OPERATOR_WIDTH_DELAYS = _width_delays


def _elaborate():
    """Every function of ROOTS, each as a root of its own"""
    state = PY_TO_LOGIC.ELABORATE_LIVE_ROOTS(ROOTS)
    for name, logic in state.FuncLogicLookupTable.items():
        ns = next((ns for op, ns in DELAYS_NS.items() if name.startswith(op)), 0.0)
        logic.delay_ns = ns
        logic.delay = int(ns * 10)
    return state


# Shared by the tests: an elaboration takes seconds
_elaborated = functools.lru_cache(maxsize=None)(_elaborate)


def _root(function, state):
    (root,) = [
        r for r in state.main_mhz if state.pypeline_entity_callables[r] is function
    ]
    return root


def _scheduler(function):
    state = _elaborated()
    root = _root(function, state)
    return AUTO_PIPELINE.PipelineScheduler(root, state), state, root


def _empty_table(state):
    return {
        inst: AUTO_PIPELINE.TimingParams(inst, logic)
        for inst, logic in state.LogicInstLookupTable.items()
    }


def _realize(schedule, latency, state, root):
    table = _empty_table(state)
    AUTO_PIPELINE.PLACE_SCHEDULE(schedule, root, latency, state, table)
    return table


def _map_stages(inst, state, table):
    """{submodule: stage it starts in} of one function, from its pipeline map"""
    logic = state.LogicInstLookupTable[inst]
    pipeline_map = AUTO_PIPELINE.GET_PIPELINE_MAP(inst, logic, state, table)
    return {
        local: stage.stage_num
        for stage in pipeline_map.stage_infos
        for level in stage.submodule_level_infos
        for local in level.submodule_insts
    }


def _check_realized(schedule, latency, state, root):
    """The pipeline built from the schedule has its clocks and its stages"""
    table = _realize(schedule, latency, state, root)
    assert table[root].GET_TOTAL_LATENCY(state, table) == latency

    def check(inst, schedule):
        stages = _map_stages(inst, state, table)
        for local, stage in schedule.start_stages.items():
            assert stages[local] == stage, (inst, local, stages[local], stage)
        for local, pieces in schedule.pieces.items():
            operator = table[inst + M + local]
            assert operator.GET_TOTAL_LATENCY(state, table) == pieces - 1, local
        for local, called in schedule.functions.items():
            clocks = table[inst + M + local].GET_TOTAL_LATENCY(state, table)
            assert clocks == called.latency, (inst, local, clocks, called.latency)
            check(inst + M + local, called)

    check(root, schedule)
    return table


def _named(places, prefix):
    """The one value in {submodule: value} whose submodule's name starts with prefix"""
    (value,) = [value for local, value in places.items() if local.startswith(prefix)]
    return value


@hw_func
def subtract_beside_add(a: uint32_t, b: uint32_t, c: uint32_t, d: uint32_t) -> uint32_t:
    return (a - b) ^ uint32_t(c + d)


def test_operators_beside_each_other_are_both_split():
    """One cut position on a delay axis can split one of two operators beside each
    other and leaves the other whole."""
    scheduler, state, root = _scheduler(subtract_beside_add)
    whole = scheduler.at_budget(math.inf)
    assert whole.latency == 0 and whole.longest_stage_ns() == 5.0
    assert not whole.pieces and not whole.start_stages

    # 2 + 1 ns after the split, against 4 + 1 with only one of them split
    split = scheduler.for_latency(1)
    assert (
        _named(split.pieces, "BIN_OP_PLUS") == _named(split.pieces, "BIN_OP_MINUS") == 2
    )
    assert split.latency == 1 and split.longest_stage_ns() == 3.0, split.longest_paths
    _check_realized(split, 1, state, root)


@hw_func
def add_then_pick(a: uint32_t, b: uint32_t, pick: uint1_t) -> uint32_t:
    total: uint32_t = a ^ b
    total = total + a
    if pick:
        total = b
    return total ^ a


def test_an_operator_is_held_for_a_register_before_it():
    scheduler, state, root = _scheduler(add_then_pick)
    schedule = scheduler.at_budget(2.0)
    # Behind the XOR the addition has 1 ns left in the first stage, which takes four
    # pieces. From registers two do, and it is done a stage earlier.
    assert _named(schedule.start_stages, "BIN_OP_PLUS") == 1
    assert _named(schedule.pieces, "BIN_OP_PLUS") == 2
    # The MUX no longer fits behind it, and the XOR fits behind the MUX
    assert _named(schedule.start_stages, "MUX_uint32_t") == 3
    assert schedule.latency == 3 and len(schedule.start_stages) == 2
    assert [ns for ns, _path in schedule.longest_paths] == [1.0, 2.0, 2.0, 2.0]
    _check_realized(schedule, 3, state, root)


def test_a_smaller_budget_never_takes_fewer_stages():
    for function in (subtract_beside_add, add_then_pick, two_steps, passed_through):
        scheduler, state, root = _scheduler(function)
        latency = 0
        for tenths in range(120, 1, -1):
            schedule = scheduler.at_budget(tenths / 10.0)
            assert schedule.latency >= latency, (
                function,
                tenths,
                schedule.latency,
                latency,
            )
            if schedule.latency > latency:
                latency = schedule.latency
                _check_realized(schedule, latency, state, root)
        assert latency > 4, (function, latency)


def test_an_operator_over_budget_gets_its_own_stage():
    scheduler, state, root = _scheduler(add_then_pick)
    schedule = scheduler.at_budget(0.75)
    # The XORs and the MUX take 1 ns: a stage each, of 1 ns. The addition fits in
    # eight pieces of 4 bits, each two thirds of the way from 1 bit to 8.
    assert _named(schedule.pieces, "BIN_OP_PLUS") == 8
    assert schedule.latency == 10, schedule.latency
    assert schedule.longest_stage_ns() == 1.0
    piece_ns = round((0.125 + 2 * 1.0) / 3, 6)
    assert [round(ns, 6) for ns, _path in schedule.longest_paths] == [1.0] + [
        piece_ns
    ] * 8 + [1.0, 1.0]
    _check_realized(schedule, 10, state, root)


def test_a_budget_out_of_reach():
    """Nothing makes a stage of the XORs shorter than 1 ns. A sweep still splits the
    addition for the budget, as its synthesis may show that the delays are wrong. With
    --no_sweep nothing will, so registers that by them don't help are left out."""
    scheduler, _state, _root_name = _scheduler(add_then_pick)
    assert scheduler.clocks_for_budget(0.75) == 10
    with mock.patch.object(SWEEP, "NO_SWEEP", True):
        # Four pieces of 1 ns instead of eight shorter ones
        assert scheduler.clocks_for_budget(0.75) == 6
        assert scheduler.at_budget(1.0).latency == 6
        assert scheduler.clocks_for_budget(2.0) == 3
    assert scheduler.clocks_for_budget(2.0) == 3


def test_a_piece_costs_what_its_width_does():
    """Half an adder isn't half its delay. The price comes from the delays of the same
    operator at a few widths."""
    scheduler, state, _root_name = _scheduler(subtract_beside_add)
    minus = next(
        logic
        for name, logic in state.FuncLogicLookupTable.items()
        if name.startswith("BIN_OP_MINUS")
    )

    def prices(measured):
        delays = {("MINUS", n): ns for n, ns in measured.items()}
        delays |= {("PLUS", n): 1.0 for n in measured}
        with mock.patch.object(
            SYN,
            "OPERATOR_WIDTH_DELAYS",
            lambda widths, _s: {w: delays[w] for w in widths},
        ):
            of_region = AUTO_PIPELINE.OperatorDelays(scheduler.func_name, state)
        return [
            round(of_region.piece(minus, bits, 32), 6) for bits in (32, 16, 11, 8, 2, 1)
        ]

    # Asked for at 1, 8 and 16 bits, and 4 ns for all 32
    between = round(3.0 + 0.2 * math.log2(11 / 8), 6)
    assert prices({1: 1.0, 8: 3.0, 16: 3.2}) == [4.0, 3.2, between, 3.0, 1.666667, 1.0]
    # More bits never cost less, and no piece more than all of them
    assert prices({1: 1.0, 8: 3.0, 16: 2.8}) == [4.0, 3.0, 3.0, 3.0, 1.666667, 1.0]
    assert prices({1: 1.0, 8: 5.0, 16: 6.0}) == [4.0, 4.0, 4.0, 4.0, 2.0, 1.0]


@hw_func
def add_4_bits_to_32(count: uint32_t, step: uint4_t) -> uint32_t:
    return count + step


def test_a_piece_of_unequal_operands_takes_its_share():
    """A 32-bit count plus a 4-bit step takes less than the sum of two 32-bit operands,
    and half of it less than the sum of two 16-bit ones. Priced like the latter, half
    would look no faster than all of it, and the register would go behind it."""
    _scheduler_of, state, root = _scheduler(add_4_bits_to_32)
    unequal = "BIN_OP_PLUS_uint32_t_uint4_t"
    equal_ns = {1: 1.0, 8: 2.0, 16: 3.0, 32: 4.0}

    def half_ns(times):
        with (
            mock.patch.object(
                SYN,
                "OPERATOR_WIDTH_DELAYS",
                lambda widths, _s: {(op, bits): equal_ns[bits] for op, bits in widths},
            ),
            _delays(state, {unequal: 2.5}),
            _launch_and_setup(state, times),
        ):
            schedule = AUTO_PIPELINE.PipelineScheduler(root, state).for_latency(1)
            assert list(schedule.pieces.values()) == [2]
            _check_realized(schedule, 1, state, root)
            return round(schedule.longest_stage_ns(), 6)

    assert half_ns({}) == 2.5 * 3.0 / 4.0
    # Both halves have a launch and a setup of their own
    both = {"BIN_OP_PLUS": (0.4, 0.1)}
    assert half_ns(both) == round(0.5 + 2.0 * 2.5 / 3.5, 6)


@hw_func
def running_difference(x: uint32_t) -> uint32_t:
    total: Reg[uint32_t]
    total = total - x
    return total


@hw_func
def add_to_running_difference(a: uint32_t, b: uint32_t) -> uint32_t:
    return running_difference(a) + b


def test_only_what_registers_can_split_is_timed_narrower():
    """Each narrower operator that the delay cache lacks costs a run of the timing tool.
    The subtract needs none: no register goes into its stateful function."""
    asked = []

    def ask(widths, parser_state):
        asked.extend(widths)
        return _width_delays(widths, parser_state)

    with mock.patch.object(SYN, "OPERATOR_WIDTH_DELAYS", ask):
        _scheduler(add_to_running_difference)
    assert asked == [("PLUS", 1), ("PLUS", 8), ("PLUS", 16)], asked


@hw_func
def add_33_bits(a: uint33_t, b: uint33_t) -> uint33_t:
    return a + b


def test_the_fewest_pieces_that_fit_are_found():
    """At every budget, against trying each number of pieces"""
    scheduler, state, root = _scheduler(add_33_bits)
    plus = state.FuncLogicLookupTable["BIN_OP_PLUS_uint33_t_uint33_t"]

    def longest_ns(pieces):
        bits = RAW_VHDL.GET_EQUAL_WIDTH_BITS_PER_STAGE_DICT(33, pieces - 1)
        return max(scheduler.delays.piece(plus, n, 33) for n in bits.values())

    by_pieces = {pieces: longest_ns(pieces) for pieces in range(1, 34)}
    for hundredths in range(1, 420, 3):
        budget_ns = hundredths / 100.0
        limit_ns = max(budget_ns, min(by_pieces.values())) + 1e-6
        fewest = min(n for n, ns in by_pieces.items() if ns <= limit_ns)
        schedule = scheduler.at_budget(budget_ns)
        assert schedule.latency == fewest - 1, (budget_ns, fewest, schedule.latency)
    _check_realized(scheduler.at_budget(0.0), 32, state, root)


def test_a_mux_is_split_where_its_delay_depends_on_its_width():
    """A piece's select drives only the piece's bits. A tool whose delays don't show
    that has nothing to gain from pieces: there the MUX waits for the next stage."""

    def schedule(by_width):
        with mock.patch.object(SYN, "MUX_DELAY_KEY_BY_WIDTH", by_width):
            scheduler, state, root = _scheduler(add_then_pick)
            schedule = scheduler.at_budget(5.5)
        assert schedule.latency == 1
        _check_realized(schedule, 1, state, root)
        return schedule, [ns for ns, _path in schedule.longest_paths]

    # The first stage has 0.5 ns left behind the XOR and the addition
    split, stages_ns = schedule(by_width=True)
    assert _named(split.pieces, "MUX_uint32_t") == 2 and not split.start_stages
    assert stages_ns == [5.5, 1.5]
    whole, stages_ns = schedule(by_width=False)
    assert _named(whole.start_stages, "MUX_uint32_t") == 1 and not whole.pieces
    assert stages_ns == [5.0, 2.0]


@contextlib.contextmanager
def _launch_and_setup(state, times):
    """Timing reports for the operators whose names start with the keys of `times`,
    each {start of the name: (launch ns, setup ns)}"""
    with contextlib.ExitStack() as patches:
        for name, logic in state.FuncLogicLookupTable.items():
            for operator, (launch_ns, setup_ns) in times.items():
                if name.startswith(operator):
                    components = {
                        "launch_clock_to_q_ns": launch_ns,
                        "setup_ns": setup_ns,
                    }
                    patches.enter_context(
                        mock.patch.object(logic, "delay_components", components)
                    )
        yield


def _unpipelined_ns(function, times):
    """The longest path without registers, given launch and setup times"""
    _scheduler_of, state, root = _scheduler(function)
    with _launch_and_setup(state, times):
        scheduler = AUTO_PIPELINE.PipelineScheduler(root, state)
        return round(scheduler.at_budget(math.inf).longest_stage_ns(), 6)


@hw_func
def pick_by_logic(a: uint32_t, b: uint32_t, x: uint1_t, y: uint1_t) -> uint32_t:
    total: uint32_t = a
    if x ^ y:
        total = b
    return total


def test_a_stage_has_one_launch_and_one_setup():
    """Every measured delay holds both. A path pays them at its registers only."""
    assert _unpipelined_ns(subtract_beside_add, {}) == 4.0 + 1.0
    both = {"BIN_OP_MINUS": (0.4, 0.1), "BIN_OP_XOR": (0.4, 0.1)}
    assert _unpipelined_ns(subtract_beside_add, both) == 4.0 + (1.0 - 0.5)
    # Without a report of its own (an older cache entry), the XOR has the least times
    # that the other operators show
    others = {"BIN_OP_MINUS": (0.4, 0.2), "BIN_OP_PLUS": (0.6, 0.1)}
    assert _unpipelined_ns(subtract_beside_add, others) == 4.0 + (1.0 - 0.5)


def test_the_first_reports_of_a_part_count():
    """Where a region's own operators were cached before launch and setup were, only
    the narrower ones that are timed for it may report them. The next build finds those
    reports in the cache, so this one has to look after they were made."""
    scheduler, state, _root_name = _scheduler(subtract_beside_add)
    adder = next(
        logic
        for name, logic in state.FuncLogicLookupTable.items()
        if name.startswith("BIN_OP_PLUS")
    )
    report = {"launch_clock_to_q_ns": 0.5, "setup_ns": 0.25, "path_delay_ns": 2.0}
    with tempfile.TemporaryDirectory(prefix="pipelinec_schedule_unit_") as cache_dir:

        def time_them(widths, _parser_state):
            path = os.path.join(cache_dir, "BIN_OP_PLUS_uint8_t_uint8_t.timing.json")
            with open(path, "w") as f:
                json.dump({**report, "schema_version": 1}, f)
            return _width_delays(widths, _parser_state)

        with (
            mock.patch.object(SYN, "GET_PATH_DELAY_CACHE_DIR", lambda *_: cache_dir),
            mock.patch.object(SYN, "OPERATOR_WIDTH_DELAYS", time_them),
        ):
            first = AUTO_PIPELINE.OperatorDelays(scheduler.func_name, state)
            again = AUTO_PIPELINE.OperatorDelays(scheduler.func_name, state)
    for delays in (first, again):
        assert delays.arrival(adder, {"left": 1.0, "right": 0.0}, 4.0) == 4.25


def test_the_narrowest_input_keeps_the_launch_its_load_caused():
    """The select of a MUX drives every bit of it, behind logic as well as from a
    register. Its data inputs are as wide as the output."""
    times = {
        "BIN_OP": (0.2, 0.1),
        "MUX_uint32_t": (0.7, 0.1),
    }
    assert _unpipelined_ns(pick_by_logic, times) == round(1.0 + (1.0 - 0.3), 6)
    # The XOR, 4 ns of addition and the XOR behind the MUX, whose data adds 0.2 ns
    expected = 1.0 + (4.0 - 0.3) + (1.0 - 0.8) + (1.0 - 0.3)
    assert _unpipelined_ns(add_then_pick, times) == round(expected, 6)


@contextlib.contextmanager
def _delays(state, delays_ns):
    """Other delays than DELAYS_NS for some functions, by their whole name"""
    with contextlib.ExitStack() as patches:
        for name, ns in delays_ns.items():
            logic = state.FuncLogicLookupTable[name]
            patches.enter_context(mock.patch.object(logic, "delay_ns", ns))
            patches.enter_context(mock.patch.object(logic, "delay", int(ns * 10)))
        yield


@hw_func
def xor_sum(x: uint32_t, y: uint32_t) -> uint32_t:
    return uint32_t(x + y) ^ y


@hw_func
def xor_sum_twice(x: uint32_t, y: uint32_t) -> uint32_t:
    return xor_sum(xor_sum(x, y), y)


def test_a_measured_function_scales_what_its_operators_add():
    """Timed in one piece, a function is often faster than its operators one after the
    other. They then add that much less behind each other, and as much as before
    straight from a register."""
    _unused, state, root = _scheduler(xor_sum_twice)
    (called,) = set(state.LogicInstLookupTable[root].submodule_instances.values())

    def longest_ns(measured_ns, budget_ns=math.inf):
        with _delays(state, measured_ns):
            scheduler = AUTO_PIPELINE.PipelineScheduler(root, state)
            # A pipeline of a given latency is placed without looking at it
            assert scheduler.at_budget(math.inf).longest_stage_ns() == 10.0
            schedule = scheduler.at_budget(budget_ns, as_measured=True)
        return schedule.latency, round(schedule.longest_stage_ns(), 2)

    assert longest_ns({}) == (0, 4.0 + 1.0 + 4.0 + 1.0)
    # Half of what the last three operators would add. xor_sum wasn't measured: its
    # operators take after its caller's
    assert longest_ns({root: 7.0}) == (0, 4.0 + 0.5 + 2.0 + 0.5)
    assert longest_ns({root: 7.0}, 4.5) == (1, 4.0 + 0.5)
    # Its own measurement counts for the operators inside it, wherever it is called
    assert longest_ns({root: 7.0, called: 4.2}) == (0, 4.0 + 0.2 + 0.8 + 0.2)
    # Never more than the operator's own delay, and never less than nothing
    assert longest_ns({root: 12.0}) == (0, 10.0)
    assert longest_ns({root: 3.0}) == (0, 4.0)


def test_a_function_slower_than_its_operators_is_divided():
    """A function can also be slower than its operators add up to, where a signal drives
    many of them. A clock goal then gives it at least the registers that divide its own
    delay, but none that shorten no stage."""

    def clocks(function, measured_ns, budget_ns):
        _unused, state, root = _scheduler(function)
        with _delays(state, {root: measured_ns}):
            scheduler = AUTO_PIPELINE.PipelineScheduler(root, state)
            return scheduler.clocks_for_budget(budget_ns)

    # 4 + 1 and 4 + 1 ns
    assert [clocks(xor_sum_twice, ns, 5.0) for ns in (8.0, 10.0, 20.0, 21.0)] == [
        1,
        1,
        3,
        4,
    ]
    # Nothing shortens a stage of 1 ns, for which 6 clocks are enough
    assert [clocks(add_then_pick, ns, 5.0) for ns in (6.0, 30.0, 100.0)] == [1, 5, 6]
    # Also the other way: the goal to which a number of clocks belongs
    _unused, state, root = _scheduler(xor_sum_twice)
    with _delays(state, {root: 20.0}):
        scheduler = AUTO_PIPELINE.PipelineScheduler(root, state)
        for latency, budget_ns in ((0, 20.0), (1, 10.0), (3, 5.0)):
            assert abs(scheduler.budget_for(latency) - budget_ns) < 0.03, latency


@hw_func
def step(state: pair_t, x: uint32_t) -> pair_t:
    return pair_t(a=state.a + x, b=state.b)


@hw_func
def passed_through(p: pair_t, x: uint32_t) -> uint32_t:
    p = step(p, x)
    return p.b + x


@hw_func
def two_steps(p: pair_t, x: uint32_t) -> uint32_t:
    p = step(p, x)
    p = step(p, p.b)
    return p.a


def test_a_struct_field_is_ready_when_it_alone_is():
    """step adds to one field and passes the other on: what reads the second one
    doesn't wait for the addition, unless step holds registers."""
    scheduler, state, root = _scheduler(passed_through)
    schedule = scheduler.at_budget(4.0)
    assert schedule.latency == 0 and schedule.longest_stage_ns() == 4.0
    _check_realized(schedule, 0, state, root)

    # Two clocks for both additions: step hands its fields over together, in its
    # last stage, where p.b comes from a register again
    schedule = scheduler.at_budget(2.0)
    called = _named(schedule.functions, "step")
    assert called.latency == 1 and _named(called.pieces, "BIN_OP_PLUS") == 2
    assert _named(schedule.pieces, "BIN_OP_PLUS") == 2 and schedule.latency == 2
    assert schedule.longest_stage_ns() == 2.0 and not schedule.start_stages
    _check_realized(schedule, 2, state, root)


@hw_func
def mix_a(p: pair_t, x: uint32_t) -> pair_t:
    return pair_t(a=xor_sum(p.a, x), b=p.b)


@hw_func
def mix_b(p: pair_t, x: uint32_t) -> pair_t:
    return pair_t(a=p.a, b=xor_sum(p.b, x))


@hw_func
def mix(p: pair_t, x: uint32_t) -> pair_t:
    return mix_b(mix_a(p, x), x)


@hw_func
def mix_twice(p: pair_t, x: uint32_t) -> uint32_t:
    p = mix(mix(p, x), x)
    return p.a ^ p.b


def test_a_call_that_finishes_as_early_from_the_next_stage_waits_for_it():
    # The second mix could put its first addition behind the first mix. Its b would
    # still wait for the register that takes: no earlier than when all of it waits
    scheduler, state, root = _scheduler(mix_twice)
    schedule = scheduler.at_budget(9.0)
    assert schedule.latency == 1 and schedule.longest_stage_ns() == 5.0 + 1.0
    assert list(schedule.start_stages.values()) == [1]
    assert [called.latency for called in schedule.functions.values()] == [0, 0]
    _check_realized(schedule, 1, state, root)

    # The second xor_sum does finish earlier for starting at once
    scheduler, state, root = _scheduler(xor_sum_twice)
    schedule = scheduler.at_budget(9.0)
    assert schedule.latency == 1 and not schedule.start_stages
    assert [called.latency for called in schedule.functions.values()] == [0, 1]
    _check_realized(schedule, 1, state, root)


@hw_func
def add_to_b(p: pair_t, x: uint32_t) -> uint32_t:
    return p.b + x


@hw_func
def constant_beside_sum(x: uint32_t, y: uint32_t) -> uint32_t:
    p = pair_t(a=x + y, b=3)
    return p.a ^ add_to_b(p, x)


def test_a_constant_field_is_never_waited_for():
    scheduler, state, root = _scheduler(constant_beside_sum)
    # Both additions start from registers: add_to_b reads the constant field of a
    # struct whose other field is the result of the first
    schedule = scheduler.at_budget(math.inf)
    assert schedule.longest_stage_ns() == 5.0
    _check_realized(schedule, 0, state, root)


@hw_func
def divide(remainder: uint32_t, divisor: uint32_t) -> uint32_t:
    for _step in range(6):
        less: uint33_t = remainder - divisor
        if not less[32]:
            remainder = less
    return remainder


def test_a_row_of_equal_steps():
    """A divider's steps, each a subtraction of 4 ns and a MUX of 1 ns."""
    scheduler, state, root = _scheduler(divide)
    # Three, two and one of them per stage at 1, 2 and 5 registers. The depths between
    # those help as well: 8 registers are three in every two steps.
    most_ns = [30.0, 15.0, 10.0, 8.0, 7.0, 5.0, 5.0, 5.0, 4.0, 4.0, 4.0, 3.0]
    for latency, ns in enumerate(most_ns):
        schedule = scheduler.for_latency(latency)
        assert schedule.longest_stage_ns() <= ns, (latency, schedule.longest_paths)
        _check_realized(schedule, schedule.latency, state, root)
    # A little more time than one step takes doesn't move bits of the next one into
    # the stage
    schedule = scheduler.at_budget(5.2)
    assert schedule.latency == 5 and not schedule.pieces, schedule.pieces


@pipeline_latency(2)
@hw_func
def two_clocks(x: uint32_t) -> uint32_t:
    stages: Reg[uint32_t[2]]
    oldest: uint32_t = stages[1]
    stages[1] = stages[0]
    stages[0] = x
    return oldest


@hw_func
def around_two_clocks(x: uint32_t, y: uint32_t) -> uint32_t:
    return two_clocks(x) ^ uint32_t(x + y)


def test_pipeline_latency_calls_inside():
    scheduler, state, root = _scheduler(around_two_clocks)

    # The call takes both clocks: no register is added, not even beside it (#372)
    schedule = scheduler.for_latency(2)
    assert schedule.latency == 2 and not schedule.pieces and not schedule.start_stages
    _check_realized(schedule, 2, state, root)

    # One more: the addition runs beside the call, so its split costs no clock
    schedule = scheduler.for_latency(3)
    assert schedule.latency == 3 and _named(schedule.pieces, "BIN_OP_PLUS") > 1
    _check_realized(schedule, 3, state, root)

    # More than asked for: the caller refuses it
    assert scheduler.for_latency(1).latency == 2


@hw_func
def wires(p: pair_t) -> pair_t:
    return pair_t(a=p.b, b=p.a)


@hw_func
def one_and(a: uint32_t, b: uint32_t) -> uint32_t:
    return a & b


def test_leftover_registers_are_empty_stages_at_the_end():
    scheduler, state, root = _scheduler(wires)
    schedule = scheduler.for_latency(3)
    assert schedule.latency == 0 and schedule.longest_stage_ns() == 0.0
    table = _realize(schedule, 3, state, root)
    assert table[root].GET_TOTAL_LATENCY(state, table) == 3
    assert not table[root].IS_EMPTY()

    scheduler, state, root = _scheduler(one_and)
    schedule = scheduler.for_latency(4)
    assert schedule.latency == 0 and schedule.longest_stage_ns() == 1.0
    table = _realize(schedule, 4, state, root)
    assert table[root].GET_TOTAL_LATENCY(state, table) == 4


def test_delay_scale_moves_registers():
    """Sweep feedback on a function makes everything inside it cost more."""
    scheduler, state, root = _scheduler(passed_through)
    step_name = next(n for n in state.FuncLogicLookupTable if n.endswith("step"))
    scheduler.func_delay_scale = {step_name: 2.0}
    schedule = scheduler.at_budget(4.0)
    assert _named(_named(schedule.functions, "step").pieces, "BIN_OP_PLUS") == 2
    assert not schedule.pieces, schedule.pieces


def _placements(table):
    return {
        inst: AUTO_PIPELINE.REGISTER_PLACEMENT(params) for inst, params in table.items()
    }


def test_copies_of_a_pipeline_keep_all_of_it():
    """Held submodules and empty stages survive every way a pipeline is copied, and
    make another pipeline where they alone differ."""
    scheduler, state, root = _scheduler(add_then_pick)
    schedule = scheduler.at_budget(2.0)
    table = _realize(schedule, 5, state, root)  # 3 clocks and 2 empty stages
    placement = AUTO_PIPELINE.REGISTER_PLACEMENT(table[root])
    assert (
        len(placement["start_stages"]) == 2 and placement["least_stages"] == 6
    ), placement

    # A lock's or the latency memory's snapshot
    snapshot = AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(root, table, state)
    restored = AUTO_PIPELINE.RESTORE_CONCRETE_PIPELINE(
        root, snapshot, _empty_table(state), state
    )
    assert _placements(restored) == _placements(table)
    assert restored[root].GET_TOTAL_LATENCY(state, restored) == 5
    copied = {inst: params.DEEPCOPY() for inst, params in table.items()}
    assert _placements(copied) == _placements(table)

    # The next elaboration pass of the same design
    again = _elaborate()
    seeded, _unseeded = AUTO_PIPELINE.SEED_TIMING_PARAMS_FROM_PREVIOUS(
        state, table, again, _empty_table(again)
    )
    assert _placements(seeded) == _placements(table)
    name = table[root].GET_HASH_EXT(table, state)
    assert seeded[root].GET_HASH_EXT(seeded, again) == name

    contains = AUTO_PIPELINE.CONCRETE_PIPELINE_CONTAINS
    assert contains(snapshot, root, root, snapshot)
    for field, set_field, unset in (
        ("start_stages", "SET_SUBMODULE_START_STAGES", {}),
        ("least_stages", "SET_LEAST_STAGES", 1),
    ):
        other = {inst: params.DEEPCOPY() for inst, params in table.items()}
        getattr(other[root], set_field)(unset)
        assert other[root].GET_HASH_EXT(other, state) != name, field
        captured = AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(root, other, state)
        assert field not in captured[""] and not contains(
            captured, root, root, snapshot
        ), field


def _place_region(function, latency):
    """What a build does with AUTO_PIPELINE(function, latency=...)"""
    state = _elaborated()
    root = _root(function, state)
    region = AUTO_PIPELINE.AutoPipelineRegion(
        root, LOGIC.AutoPipelineLatency(latency=latency), "tag", root
    )
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        AUTO_PIPELINE.ENFORCE_AUTO_PIPELINE_REGIONS(
            [region], state, _empty_table(state)
        )
    return out.getvalue(), region


@pipeline_latency(1)
@hw_func
def one_clock(x: uint32_t) -> uint32_t:
    last: Reg[uint32_t]
    oldest: uint32_t = last
    last = x
    return oldest


def test_region_with_a_fixed_latency():
    out, region = _place_region(add_then_pick, 2)
    assert region.realized == region.cuts == 2
    assert "NOTE" not in out, out

    # Its longest stage is an XOR or the MUX from the sixth clock on. The note
    # comes once, however often the region is placed.
    AUTO_PIPELINE._REGISTERS_DONT_HELP_NOTES.clear()
    out, region = _place_region(add_then_pick, 9)
    assert region.realized == 9
    assert "NOTE: AUTO_PIPELINE tag latency=9: registers" in out, out
    assert "don't shorten its longest stage, a 32-bit" in out, out
    assert "auto_pipeline_schedule_test.py:" in out, out
    out, region = _place_region(add_then_pick, 9)
    assert region.realized == 9 and "NOTE" not in out, out

    try:
        _place_region(around_two_clocks, 1)
    except AUTO_PIPELINE.AutoPipelineLatencyInfeasible as err:
        assert "the @pipeline_latency calls inside take 2 clocks already" in str(
            err
        ), err
    else:
        raise AssertionError("latency=1 was built around a call that takes 2 clocks")

    # Its registers are its own: none are added
    out, region = _place_region(one_clock, 1)
    assert region.realized == 1 and not region.placements and "NOTE" not in out, out


def test_operators_that_stay_whole_are_a_floor():
    """The longest operator that no register can split limits every stage it is in. The
    sweep reports it, and stops there only if it is sure of it (`hard`)."""
    _scheduler_of, state, root = _scheduler(add_then_pick)
    plan = SWEEP.MainSweepPlan(root, 100.0)
    (mux,) = [n for n in state.FuncLogicLookupTable if n.startswith("MUX_uint32_t")]

    def longest(by_width):
        by_width = mock.patch.object(SYN, "MUX_DELAY_KEY_BY_WIDTH", by_width)
        with by_width, _delays(state, {mux: 2.0}):
            return SWEEP.LONGEST_WHOLE_OPERATORS(root, plan, state)

    # Not the addition of 4 ns, nor a MUX that is split like one
    any_operator, hard = longest(by_width=True)
    assert any_operator == hard and hard.func_name.startswith("BIN_OP_XOR"), hard
    assert hard.ns == 1.0 and hard.reason == "1ll_atomic"
    # A MUX that stays whole has the delay of every other one: no reason to stop
    any_operator, hard = longest(by_width=False)
    assert any_operator.func_name == mux and any_operator.ns == 2.0, any_operator
    assert any_operator.reason == "mux" and not any_operator.hard
    assert hard.func_name.startswith("BIN_OP_XOR"), hard


def test_a_slow_path_is_attributed_inside_a_scheduled_region():
    """Sweep feedback finds the function a path is in without a delay axis."""
    _out, region = _place_region(passed_through, 2)
    state = _elaborated()
    step_name = next(n for n in state.FuncLogicLookupTable if n.endswith("step"))
    plan = types.SimpleNamespace(main_inst=region.inst, subtrees=[], regions=[region])
    report = types.SimpleNamespace(
        start_reg_name=f"top/{step_name}/state_reg[3]",
        end_reg_name=f"top/{step_name}/plus/carry_reg",
        netlist_resources=set(),
    )
    # Only functions with a delay are candidates
    with mock.patch.object(state.FuncLogicLookupTable[step_name], "delay", 40):
        ranked = SWEEP.RANK_PATH_FUNC_CANDIDATES(report, plan, state)
    assert ranked and ranked[0] == step_name, ranked


ROOTS = [
    subtract_beside_add,
    add_then_pick,
    add_4_bits_to_32,
    add_to_running_difference,
    add_33_bits,
    pick_by_logic,
    xor_sum_twice,
    passed_through,
    mix_twice,
    constant_beside_sum,
    divide,
    two_steps,
    around_two_clocks,
    wires,
    one_and,
    one_clock,
]


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and isinstance(test, types.FunctionType):
            test()
            print(f"PASS {name}")
