# pyright: reportInvalidTypeForm=none
"""Float and fixed-point values expose numeric conversion methods."""

import sys
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "include/pypeline")]

from fixed_point import make_fixed_t
from floating_point import float32_t
from pypeline import (
    MAIN,
    sim_assert,
    sim_finish,
    sim_print,
    struct,
    uint8_t,
    uint16_t,
    uint32_t,
)

q4_12_t = make_fixed_t(4, 12)
q8_8_t = make_fixed_t(8, 8)
uq4_4_t = make_fixed_t(4, 4, signed=False)


@struct
class numeric_result_t(NamedTuple):
    float_uint: uint32_t
    float_narrow: uint8_t
    float_bits: uint32_t
    fixed_uint: uint16_t
    fixed_bits: uint16_t
    negative_uint: uint16_t


@MAIN(50.0)
def check_numeric_struct_methods() -> numeric_result_t:
    value: float32_t = float32_t.as_const(12.75)
    fixed: q4_12_t = q4_12_t.as_const(3.75)
    negative: q4_12_t = q4_12_t.as_const(-3.75)
    negative_float: float32_t = float32_t.as_const(-3.75)
    small: q4_12_t = q4_12_t.as_const(-0.75)
    other_scale: q8_8_t = q8_8_t.as_const(60.0)
    unsigned: uq4_4_t = uq4_4_t.as_const(15.75)
    result: numeric_result_t
    result.float_uint = value.to_uint()
    result.float_narrow = value.to_uint(uint8_t)
    result.float_bits = value.to_bits()
    result.fixed_uint = fixed.to_uint()
    result.fixed_bits = fixed.to_bits()
    result.negative_uint = negative.to_uint(uint16_t)
    sim_assert(result.float_uint == 12, "float conversion truncates toward zero")
    sim_assert(
        result.float_narrow == 12, "float conversion accepts a destination width"
    )
    sim_assert(result.float_bits == 0x414C0000, "float bits preserve the packed fields")
    sim_assert(result.fixed_uint == 3, "fixed conversion truncates toward zero")
    sim_assert(result.fixed_bits == 0x3C00, "fixed bits preserve raw storage")
    sim_assert(
        result.negative_uint == 0xFFFD,
        "negative fixed conversion wraps after truncation",
    )
    sim_assert(
        negative_float.to_uint(uint16_t) == 0xFFFD,
        "negative float wraps after truncation",
    )
    sim_assert(small.to_uint() == 0, "a negative fraction truncates to zero")
    sim_assert(negative.to_bits() == 0xC400, "negative fixed bits retain the sign")
    sim_assert(
        other_scale.to_uint() == 60, "the same stored bits can have another scale"
    )
    sim_assert(
        unsigned.to_uint(uint32_t) == 15, "widen unsigned values without sign extension"
    )
    sim_assert(q4_12_t.as_const(2.75).to_uint() == 2, "convert a temporary fixed value")
    sim_print(
        f"{result.float_uint},{result.float_narrow},{result.float_bits},{result.fixed_uint},{result.fixed_bits},{result.negative_uint}",
        debug=True,
    )
    sim_finish()
    return result
