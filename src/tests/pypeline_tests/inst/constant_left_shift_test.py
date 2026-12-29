# pyright: reportInvalidTypeForm=none
"""Plain integer operands keep their inferred width when the amount is a signal."""

from pypeline import *

FIVE = 5


@struct
class amount_t(NamedTuple):
    amount: uint2_t


@hw_func
def read_amount(value: amount_t) -> uint2_t:
    return value.amount


def make_shift(value):
    @hw_func
    def shift(amount: uint2_t) -> uint16_t:
        return value << amount

    return shift


shift_five = make_shift(5)


@hw_func
def shift_default(amount: uint2_t, value: uint8_t = 5) -> uint8_t:
    return value << amount


# Below, native simulation holds a plain integer where hardware has a uint8_t.
@hw_func
def shift_default_sum(amount: uint2_t, value: uint8_t = 5) -> uint8_t:
    return (value + 1) << amount


@hw_func
def shift_default_copy(amount: uint2_t, value: uint8_t = 5) -> uint8_t:
    copy = value
    return copy << amount


def plain_five() -> uint8_t:
    return 5


@hw_func
def shift_unpacked(amount: uint2_t) -> uint8_t:
    a: uint8_t
    b: uint8_t
    a, b = 5, 1
    return (a + b) << amount


shift_wire: Wire[uint2_t]


@MAIN
def drive_amount():
    count: Reg[uint2_t]
    shift_wire = count
    count += 1


@MAIN
def test():
    amount: uint2_t = shift_wire
    value: amount_t = amount_t(amount=amount)
    positive: uint16_t = 5 << shift_wire
    negative: int16_t = -4 << value.amount
    one: uint16_t = 1 << read_amount(value)
    right: uint16_t = 5 >> amount
    chained: uint16_t = (5 >> amount) << amount
    logical: uint16_t = (not value.amount[0]) << amount
    module_constant: uint16_t = FIVE << amount
    argument: uint16_t = shift_five(amount)
    for i in range(5, 6):
        index: uint16_t = i << amount
    five = 5
    local: uint16_t = five << amount
    both_const: uint16_t = 5 << 3
    default: uint8_t = shift_default(amount)
    default_sum: uint8_t = shift_default_sum(amount)
    default_copy: uint8_t = shift_default_copy(amount)
    # A plain helper is hardware inside an expression, and runs during
    # elaboration when an untyped local holds its result.
    helper: uint8_t = plain_five() << amount
    held = plain_five()
    helper_local: uint8_t = held << amount
    unpacked: uint8_t = shift_unpacked(amount)
    expected_left: uint8_t[4] = [5, 2, 4, 0]
    expected_right: uint8_t[4] = [5, 2, 1, 0]
    expected_chained: uint8_t[4] = [5, 4, 4, 0]
    expected_default: uint8_t[4] = [5, 10, 20, 40]
    expected_sum: uint8_t[4] = [6, 12, 24, 48]
    sim_assert(positive == expected_left[amount], "literal shift width")
    sim_assert(
        (amount == 0 and negative == -4) or (amount != 0 and negative == 0),
        "signed literal shift",
    )
    sim_assert(one == (amount == 0), "one-bit literal shift")
    sim_assert(logical == (amount == 0), "boolean shift")
    sim_assert(right == expected_right[amount], "constant right shift")
    sim_assert(chained == expected_chained[amount], "right shift result width")
    sim_assert(
        module_constant == positive and argument == positive,
        "module and factory constants",
    )
    sim_assert(index == positive and local == positive, "loop index and untyped local")
    sim_assert(
        both_const == 40 and default == expected_default[amount],
        "constant expression and typed default",
    )
    sim_assert(
        default_sum == expected_sum[amount] and default_copy == default,
        "expression and copy of a typed default",
    )
    sim_assert(
        helper == default and helper_local == positive,
        "plain helper in an expression and in an untyped local",
    )
    sim_assert(unpacked == expected_sum[amount], "unpacked typed locals")
    sim_print(
        f"{amount} {positive} {negative} {one} {right} {chained} {logical} {default}"
        f" {default_sum} {default_copy} {helper} {helper_local} {unpacked}",
        debug=True,
    )
    if amount == 3:
        sim_finish()
