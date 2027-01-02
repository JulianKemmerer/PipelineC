#!/usr/bin/env python3
# In-process unit tests for three bugs found (but not originally fixed)
# during this session's audit of the auto-pipelining slice-placement work:
#
#   - SWEEP.AT_PREDICTED_FLOOR (3a): the floor-stop check used to have no
#     upper bound - curr_mhz >= tolerance*floor was satisfied by ANY fmax
#     above the floor, however far above. Seen for real: a sweep stopped at
#     124.18 MHz citing a ~71.6 MHz predicted floor (73% above it, nowhere
#     near stagnating) and reported TIMING NOT MET despite comfortably
#     beating its own 147 MHz goal. Fixed with a symmetric tolerance band.
#   - SWEEP.BEST_SNAPSHOT_MET_ALL_GOALS (3b): restoring best_tpl (the best
#     iteration seen) never re-checked whether that snapshot actually met
#     its goal before writing it out - a build could restore a snapshot
#     that measured 244.72 MHz against a 147.00 MHz target and still exit
#     TIMING NOT MET, because met_timing was last written by a later,
#     worse iteration (e.g. one a floor-stop landed on afterward).
#   - RAW_VHDL.GET_LEAF_BIT_WIDTH, the most pieces a leaf is split into (3c):
#     a narrow "bits"-kind leaf used to accept far more cuts than its own
#     width could usefully support (a 4-bit op accepted
#     14 cuts), producing interior zero-bit stages - bare registers around
#     no logic. The scheduler asks for at most one piece per bit
#     (auto_pipeline_schedule_test.py), backstopped by a hard error in
#     RAW_VHDL.GET_BITS_PER_STAGE_DICT if more ever slip through anyway.
import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../")
)

import RAW_VHDL
import SWEEP


# ─── 3a: AT_PREDICTED_FLOOR ──────────────────────────────────────────────


def test_far_above_floor_is_not_at_floor():
    # The exact real-world case: 124.18 MHz achieved, ~71.6 MHz predicted
    # floor, 147.0 MHz goal. 73% above the floor - must NOT count as "at
    # the floor".
    assert not SWEEP.AT_PREDICTED_FLOOR(124.18, 71.6, 147.0)


def test_near_floor_from_above_is_at_floor():
    # Genuinely stagnated just above the floor (within FLOOR_TOLERANCE).
    floor = 100.0
    curr = floor * SWEEP.FLOOR_TOLERANCE  # exactly at the lower edge
    assert SWEEP.AT_PREDICTED_FLOOR(curr, floor, 200.0)
    assert SWEEP.AT_PREDICTED_FLOOR(floor, floor, 200.0)  # exactly at floor


def test_below_floor_is_not_at_floor():
    assert not SWEEP.AT_PREDICTED_FLOOR(50.0, 100.0, 200.0)


def test_floor_above_target_never_triggers():
    # A floor above the goal isn't a reason to stop, regardless of curr_mhz.
    assert not SWEEP.AT_PREDICTED_FLOOR(150.0, 150.0, 100.0)


def test_none_floor_never_triggers():
    assert not SWEEP.AT_PREDICTED_FLOOR(100.0, None, 200.0)


def test_at_predicted_floor_stress_symmetry():
    # For any floor < target, curr_mhz must be accepted iff it falls in the
    # closed band [tolerance*floor, floor/tolerance].
    import random

    rng = random.Random(99)
    for _ in range(300):
        floor = rng.uniform(1.0, 500.0)
        target = floor + rng.uniform(0.01, 500.0)
        curr = rng.uniform(0.0, 1000.0)
        got = SWEEP.AT_PREDICTED_FLOOR(curr, floor, target)
        expected = (
            curr >= SWEEP.FLOOR_TOLERANCE * floor
            and curr <= floor / SWEEP.FLOOR_TOLERANCE
        )
        assert got == expected, (curr, floor, target, got, expected)


def test_hard_floor_stop_needs_the_failing_path_to_reach_the_span():
    # WireGuard standalone 80 MHz: an estimated 46.5 MHz "hard" ceiling from
    # a MUX inside the MAC's state container, while the measured design
    # reached 81.5 MHz. A result near 46.5 MHz on a ChaCha path is no
    # evidence of that ceiling.
    from types import SimpleNamespace

    import LOGIC

    M = LOGIC.SUBMODULE_MARKER
    logic = lambda f: SimpleNamespace(func_name=f)
    ps = SimpleNamespace(LogicInstLookupTable={
        "main": logic("main"),
        "main" + M + "region": logic("region_func"),
        "main" + M + "region" + M + "mac": logic("poly1305_mac_state"),
        "main" + M + "region" + M + "mac" + M + "mux": logic("MUX_uint1_t"),
    })
    blame = SimpleNamespace(inst_path="main" + M + "region" + M + "mac" + M + "mux", reason="inside_state_regs_container", hard=True)
    plan = SimpleNamespace(main_inst="main", subtrees=["main" + M + "region"], same_mhz_count=0,
                           predicted_hard_floor=lambda: (46.5, blame))
    chacha = SimpleNamespace(start_reg_name="region_func/chacha20_block_step/reg_a", end_reg_name="region_func/chacha20_block_step/reg_b", netlist_resources=[])
    mac = SimpleNamespace(start_reg_name="region_func/poly1305_mac_state/acc_reg", end_reg_name="region_func/poly1305_mac_state/out_reg", netlist_resources=[])
    assert not SWEEP.AT_EVIDENCED_HARD_FLOOR(plan, 45.0, 80.0, chacha, ps, delays_measured=False)
    assert SWEEP.AT_EVIDENCED_HARD_FLOOR(plan, 45.0, 80.0, mac, ps, delays_measured=False)
    # Soft-floor evidence rule: measured delays and a repeated result.
    plan.same_mhz_count = 1
    assert not SWEEP.AT_EVIDENCED_HARD_FLOOR(plan, 45.0, 80.0, chacha, ps, delays_measured=False)
    assert SWEEP.AT_EVIDENCED_HARD_FLOOR(plan, 45.0, 80.0, chacha, ps, delays_measured=True)
    # Outside the band nothing changes.
    assert not SWEEP.AT_EVIDENCED_HARD_FLOOR(plan, 70.0, 80.0, mac, ps, delays_measured=True)
    # A span directly in a subtree root can't be told apart: old behavior.
    blame.inst_path = "main" + M + "region" + M + "mux2"
    plan.same_mhz_count = 0
    assert SWEEP.AT_EVIDENCED_HARD_FLOOR(plan, 45.0, 80.0, chacha, ps, delays_measured=False)


def test_soft_floor_stops_a_sweep_that_repeats_a_result_near_it():
    # No register can split the 20 ns adder in an accumulator: 50 MHz. The same result
    # twice near that ends the sweep. Far from it the prediction is wrong, and the
    # sweep only ends at a plateau, one build later.
    from pypeline import Reg, hw_func, uint32_t
    from scripted_sweep_backend import (
        ELABORATED,
        SCRIPTED_SWEEP,
        ScriptedBackend,
        make_steps,
        path,
    )

    steps = make_steps(8)

    @hw_func
    def accumulate(x: uint32_t) -> uint32_t:
        total: Reg[uint32_t]
        total = total + x
        return total

    def main(x: uint32_t) -> uint32_t:
        return accumulate(steps(x))

    def stop_at(measured_mhz):
        delays_ns = {"BIN_OP_XOR": 2.0, "BIN_OP_PLUS": 20.0, "accumulate": 20.0}
        state = ELABORATED([main], delays_ns, goal_mhz=100)
        (inst,) = state.main_mhz
        backend = ScriptedBackend(lambda *_: [path(inst, 1000 / measured_mhz)], True)
        ((_, _, _, reason),) = SCRIPTED_SWEEP(state, backend).sweep_timing_failures
        return reason.split(":")[0], len(backend.calls)

    assert stop_at(51) == ("empirical_floor", 2)
    assert stop_at(80) == stop_at(25) == ("plateau", 3)


# ─── 3b: BEST_SNAPSHOT_MET_ALL_GOALS ─────────────────────────────────────


def test_best_score_above_one_met_all_goals():
    # The exact real-world case: 244.72 MHz achieved vs 147.00 MHz target
    # -> score 1.664..., comfortably >= 1.0.
    assert SWEEP.BEST_SNAPSHOT_MET_ALL_GOALS(244.72 / 147.00)


def test_best_score_exactly_one_met_all_goals():
    assert SWEEP.BEST_SNAPSHOT_MET_ALL_GOALS(1.0)


def test_best_score_below_one_did_not_meet():
    assert not SWEEP.BEST_SNAPSHOT_MET_ALL_GOALS(0.999)


def test_best_score_none_did_not_meet():
    assert not SWEEP.BEST_SNAPSHOT_MET_ALL_GOALS(None)


# ─── 3c: leaf bit-width cap on the pieces of a split ─────────────────────


class FakeLogic:
    def __init__(self, func_name, inputs, outputs, wire_to_c_type):
        self.func_name = func_name
        self.inputs = inputs
        self.outputs = outputs
        self.wire_to_c_type = wire_to_c_type


def test_get_leaf_bit_width_uses_widest_wire():
    logic = FakeLogic(
        "BIN_OP_MINUS_uint34_t_uint34_t",
        inputs=["left", "right"],
        outputs=["out"],
        wire_to_c_type={"left": "uint34_t", "right": "uint10_t", "out": "uint1_t"},
    )
    assert RAW_VHDL.GET_LEAF_BIT_WIDTH(logic, None) == 34


def test_get_leaf_bit_width_uses_binary_inputs_not_carry_output():
    logic = FakeLogic(
        "BIN_OP_PLUS_uint2_t_uint2_t",
        inputs=["left", "right"],
        outputs=["out"],
        wire_to_c_type={"left": "uint2_t", "right": "uint2_t", "out": "uint3_t"},
    )
    assert RAW_VHDL.GET_LEAF_BIT_WIDTH(logic, None) == 2


def test_get_leaf_bit_width_none_when_no_types_resolve():
    logic = FakeLogic("mystery", inputs=["x"], outputs=[], wire_to_c_type={})
    assert RAW_VHDL.GET_LEAF_BIT_WIDTH(logic, None) is None


def test_bits_per_stage_dict_rejects_interior_zero_bit_stage():
    class FakeTimingParams:
        def __init__(self, slices):
            self._slices = list(slices)

    # 14 slices (15 chunks) on a 4-bit op is exactly the documented bad
    # case ([0,1,0,0,0,1,0,0,0,1,0,0,0,1,0]) - must now raise.
    tp = FakeTimingParams([i / 15.0 for i in range(1, 15)])
    try:
        RAW_VHDL.GET_BITS_PER_STAGE_DICT(4, tp)
        assert False, "expected an Exception for an interior zero-bit stage"
    except Exception as e:
        assert "interior zero-bit stage" in str(e), e


def test_bits_per_stage_dict_allows_leading_trailing_zero_bit_stage():
    class FakeTimingParams:
        def __init__(self, slices):
            self._slices = list(slices)

    # 1 bit split into 2 chunks: one stage is necessarily 0 bits, but it's
    # a boundary (leading/trailing) stage, not interior - must not raise.
    tp = FakeTimingParams([0.5])
    d = RAW_VHDL.GET_BITS_PER_STAGE_DICT(1, tp)
    assert sum(d.values()) == 1, d


def test_bits_per_stage_dict_within_cap_never_raises():
    # One piece per bit, the most the scheduler asks for, stays safely
    # under the hard-error threshold.
    for num_bits in range(1, 40):
        class FakeTimingParams:
            def __init__(self, slices):
                self._slices = list(slices)

        max_slices = max(0, num_bits - 1)
        tp = FakeTimingParams([(i + 1) / (max_slices + 1.0) for i in range(max_slices)])
        d = RAW_VHDL.GET_BITS_PER_STAGE_DICT(num_bits, tp)  # must not raise
        assert sum(d.values()) == num_bits


if __name__ == "__main__":
    test_far_above_floor_is_not_at_floor()
    test_near_floor_from_above_is_at_floor()
    test_below_floor_is_not_at_floor()
    test_floor_above_target_never_triggers()
    test_none_floor_never_triggers()
    test_at_predicted_floor_stress_symmetry()
    test_hard_floor_stop_needs_the_failing_path_to_reach_the_span()
    test_soft_floor_stops_a_sweep_that_repeats_a_result_near_it()
    test_best_score_above_one_met_all_goals()
    test_best_score_exactly_one_met_all_goals()
    test_best_score_below_one_did_not_meet()
    test_best_score_none_did_not_meet()
    test_get_leaf_bit_width_uses_widest_wire()
    test_get_leaf_bit_width_none_when_no_types_resolve()
    test_get_leaf_bit_width_uses_binary_inputs_not_carry_output()
    test_bits_per_stage_dict_rejects_interior_zero_bit_stage()
    test_bits_per_stage_dict_allows_leading_trailing_zero_bit_stage()
    test_bits_per_stage_dict_within_cap_never_raises()
    print("All floor-tolerance/best-snapshot/bits-cap unit tests passed.")
