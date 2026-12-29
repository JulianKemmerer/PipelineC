# pyright: reportInvalidTypeForm=none
"""Registered shift ports with postponed annotations accept wide amounts."""

from __future__ import annotations

from pypeline import *


@hw_func
def registered_shift(value: uint8_t, amount: uint3_t) -> uint8_t:
    return value


register_left_operator("SL", uint8_t, registered_shift)


def make_registered_shift(value_t, amount_t):
    @hw_func
    def shift(value: value_t, amount: amount_t) -> value_t:
        return value

    return shift


register_left_operator("SR", uint8_t, make_registered_shift(uint8_t, uint3_t))


@MAIN
def test():
    amount: Reg[uint4_t]
    value: uint8_t = 165
    result: uint8_t = value << amount
    factory_result: uint8_t = value >> amount
    if amount < 8:
        sim_assert(
            result == value and factory_result == value,
            "registered shifters for in-range amount",
        )
    else:
        sim_assert(
            result == 0 and factory_result == 0, "registered shifters for wide amount"
        )
    sim_print(f"{amount} {result} {factory_result}", debug=True)
    if amount == 15:
        sim_finish()
    amount += 1
