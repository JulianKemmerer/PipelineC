#!/usr/bin/env python3
"""SYN.PrimitiveDelayModel: built-in primitive delays at a new width are
estimated from the widths a tool/part has measured, and AUTO_FSM measures an
estimate only where it could change a fits-in-a-state decision.

On WireGuard's 256-bit build, 76 cold primitive runs (about 1.3 minutes each,
mostly Vivado start-up) took 1.6 hours."""

import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../"))

import LOGIC
import SYN
import AUTO
import AUTO_FSM

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../../")
VIVADO_200T = os.path.join(REPO, "cache/delay/vivado/xc7a200tffg1156-2/syn")
SKY130 = os.path.join(
    REPO, "cache/delay/device_models_sky130_fd_sc_hvl_tt_025C_3v30_v4/syn"
)


def _cache(entries):
    tmp = tempfile.mkdtemp(prefix="primitive_delay_model_test_")
    for name, delay_ns in entries.items():
        with open(os.path.join(tmp, name + ".delay"), "w") as f:
            f.write(str(delay_ns))
    return tmp


def test_names_parse_to_family_and_width():
    shape = SYN.PRIMITIVE_DELAY_SHAPE
    assert shape("BIN_OP_PLUS_uint37_t_uint3_t") == ("PLUS", False, False, 37)
    assert shape("BIN_OP_MINUS_int11_t_int11_t") == ("MINUS", True, True, 11)
    assert shape("UNARY_OP_NOT_uint9_t") == ("NOT", False, True, 9)
    for name in (
        "BIN_OP_INFERRED_MULT_uint34_t_uint34_t",
        "BIN_OP_GT_uint8_t_uint8_t",
        "soft_cmp_prefix_n_leaves_3_level_6_s9c4ee2fa95a6",
        "MUX_uint8_t",
    ):
        assert SYN.PRIMITIVE_DELAY_SHAPE(name) is None, name


def test_nearest_measured_widths_and_nothing_outside_them():
    model = SYN.PrimitiveDelayModel(
        _cache(
            {
                "BIN_OP_PLUS_uint8_t_uint8_t": 1.4,
                "BIN_OP_PLUS_uint16_t_uint16_t": 1.8,
                "BIN_OP_PLUS_uint32_t_uint32_t": 2.6,
                # Linear in log2 width
                "BIN_OP_EQ_uint4_t_uint4_t": 1.2,
                "BIN_OP_EQ_uint16_t_uint16_t": 1.6,
                "BIN_OP_EQ_uint64_t_uint64_t": 2.0,
                # Constant
                "BIN_OP_AND_uint1_t_uint1_t": 1.019,
                "BIN_OP_AND_uint8_t_uint8_t": 1.019,
                "BIN_OP_AND_uint32_t_uint32_t": 1.019,
                # Too few widths
                "BIN_OP_XOR_uint1_t_uint1_t": 1.019,
                "BIN_OP_XOR_uint8_t_uint8_t": 1.019,
            }
        )
    )
    delay, error = model.estimate("BIN_OP_PLUS_uint24_t_uint24_t")
    assert abs(delay - (1.8 + 0.8 * math.log2(24 / 16))) < 1e-9, delay
    assert abs(error - 0.2) < 1e-9, error  # 16 bits from 8 and 32 would be 2.0
    delay, error = model.estimate("BIN_OP_EQ_uint32_t_uint32_t")
    assert abs(delay - 1.8) < 1e-9 and error < 1e-9, (delay, error)
    assert model.estimate("BIN_OP_AND_uint20_t_uint20_t") == (1.019, 0.0)
    # Never outside the measured widths, nor from too few of them, nor for a
    # signedness that was never measured.
    assert model.estimate("BIN_OP_PLUS_uint64_t_uint64_t") is None
    assert model.estimate("BIN_OP_PLUS_uint4_t_uint4_t") is None
    assert model.estimate("BIN_OP_XOR_uint4_t_uint4_t") is None
    assert model.estimate("BIN_OP_PLUS_int16_t_int16_t") is None


def test_unequal_operands_are_a_family_of_their_own():
    """A 32-bit count plus a 4-bit step, say, against the sum of two 32-bit operands"""
    equal = {f"BIN_OP_PLUS_uint{n}_t_uint{n}_t": n / 8.0 for n in (8, 16, 32)}
    slower = {"BIN_OP_PLUS_uint16_t_uint4_t": 9.0}
    sum_of_12 = "BIN_OP_PLUS_uint12_t_uint12_t"
    alone = SYN.PrimitiveDelayModel(_cache(equal)).estimate(sum_of_12)
    model = SYN.PrimitiveDelayModel(_cache({**equal, **slower}))
    assert model.estimate(sum_of_12) == alone
    # One width isn't enough for a family, so all operands at 8 and 16 bits count
    delay, _error = model.estimate("BIN_OP_PLUS_uint12_t_uint4_t")
    assert abs(delay - (1.0 + 8.0 * math.log2(12 / 8))) < 1e-9, delay


def test_a_logarithmic_adder_is_estimated_from_its_neighbors():
    """The committed sky130 cache has a subtract at 32 and at 34 bits: 3.78 and 3.85 ns.
    A line through all widths from 1 to 260 bits gave 3.00 ns at 33."""
    model = SYN.PrimitiveDelayModel(SKY130)
    delay, _error = model.estimate("BIN_OP_MINUS_uint33_t_uint33_t")
    assert 3.7 < delay < 3.9, delay


def test_committed_vivado_cache_is_within_the_reported_errors():
    model = SYN.PrimitiveDelayModel(VIVADO_200T)
    for op, worst_ns in (("PLUS", 0.5), ("MINUS", 0.5), ("EQ", 0.3), ("AND", 0.0)):
        _measured, error = model.families[op, False, True]
        assert error <= worst_ns + 1e-9, (op, error)
    # A cached width is predicted within that family's bound.
    with open(os.path.join(VIVADO_200T, "BIN_OP_PLUS_uint64_t_uint64_t.delay")) as f:
        measured = float(f.readline())
    delay, error = model.estimate("BIN_OP_PLUS_uint64_t_uint64_t")
    assert abs(delay - measured) <= error, (delay, measured, error)


def test_auto_fsm_measures_only_estimates_near_the_budget():
    parser_state = LOGIC.ParserState()
    for name, delay, estimated, model_error in (
        ("far", 40, True, 6),  # 4.0 ns + 1 ns mux against an 11.2 ns state
        ("near", 103, True, 6),  # 10.3 + 1 within 0.6 ns of 11.2
        ("derived", 40, True, None),  # a sum of children: always measured
        ("measured", 40, False, None),
    ):
        logic = LOGIC.Logic()
        logic.func_name = name
        logic.delay = delay
        logic.delay_is_estimated = estimated
        logic.delay_model_error = model_error
        parser_state.FuncLogicLookupTable[name] = logic
    budget_du = 112
    assert AUTO.MUX_PENALTY_DU == 10
    decide = AUTO_FSM._estimate_could_decide
    assert not decide(parser_state, "far", budget_du)
    assert decide(parser_state, "near", budget_du)
    assert decide(parser_state, "derived", budget_du)


if __name__ == "__main__":
    test_names_parse_to_family_and_width()
    test_nearest_measured_widths_and_nothing_outside_them()
    test_unequal_operands_are_a_family_of_their_own()
    test_a_logarithmic_adder_is_estimated_from_its_neighbors()
    test_committed_vivado_cache_is_within_the_reported_errors()
    test_auto_fsm_measures_only_estimates_near_the_budget()
    print("All primitive delay model tests passed.")
