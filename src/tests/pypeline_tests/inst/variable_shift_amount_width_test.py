# pyright: reportInvalidTypeForm=none
"""Exhaustive amounts at, below and above the default shifters' port widths."""

from pypeline import *


def make_shift_check(t, x, amount_bits):
    narrow_bits = max(1, amount_bits - 1)
    wide_bits = amount_bits + 1
    narrow_t = make_uint_t(narrow_bits)
    exact_t = make_uint_t(amount_bits)
    wide_t = make_uint_t(wide_bits)
    n = 1 << wide_bits
    mask = (1 << len(t)) - 1
    expected_t = make_uint_t(len(t))[n]
    expected_left = [(x << i) & mask for i in range(n)]
    expected_right = [(x >> i) & mask for i in range(n)]
    bits_t = make_uint_t(len(t))

    @hw_func
    def check(count: uint7_t):
        val: t = x
        narrow: narrow_t = count
        exact: exact_t = count
        wide: wide_t = count
        left: t = val << wide
        right: t = val >> wide
        exact_left: t = val
        exact_left <<= exact
        exact_right: t = val >> exact
        narrow_left: t = val << narrow
        narrow_right: t = val
        narrow_right >>= narrow
        left_answers: expected_t = expected_left
        right_answers: expected_t = expected_right
        sim_assert(bits_t(left) == left_answers[wide], "wide left")
        sim_assert(bits_t(right) == right_answers[wide], "wide right")
        sim_assert(bits_t(exact_left) == left_answers[exact], "exact left")
        sim_assert(bits_t(exact_right) == right_answers[exact], "exact right")
        sim_assert(bits_t(narrow_left) == left_answers[narrow], "narrow left")
        sim_assert(bits_t(narrow_right) == right_answers[narrow], "narrow right")
        sim_print(
            f"{count} {left} {right} {exact_left} {exact_right} {narrow_left} {narrow_right}",
            debug=True,
        )

    return check


SHIFT_CHECKS = tuple(
    make_shift_check(t, x, max(1, (width - 1).bit_length()))
    for width in (1, 3, 12, 32, 33)
    for t, x in (
        (make_uint_t(width), (1 << width) - 1),
        (make_int_t(width), -(1 << (width - 1)) + (1 if width > 1 else 0)),
    )
)


@hw_func
def registered_left(x: uint8_t, amount: uint3_t) -> uint8_t:
    # The zero-amount result distinguishes this implementation from the default.
    shifted: uint8_t = x
    for i in range(3):
        if amount[i]:
            shifted = shifted << (1 << i)
    if amount == 0:
        shifted = 3
    return shifted


@hw_func
def check_registered(count: uint7_t):
    x: uint8_t = 1
    narrow: uint2_t = count
    wide: uint4_t = count
    small_result: uint8_t = x << narrow
    large_result: uint8_t = x << wide
    sim_assert((narrow != 0) or (small_result == 3), "registered narrower shift")
    sim_assert((wide != 0) or (large_result == 3), "registered wider shift")
    sim_assert((wide < 8) or (large_result == 0), "registered wider shift past end")
    sim_print(f"{small_result} {large_result}", debug=True)


register_left_operator("SL", uint8_t, registered_left)


@MAIN
def test():
    count: Reg[uint7_t]
    for check in SHIFT_CHECKS:
        check(count)
    check_registered(count)
    if count == 127:
        sim_finish()
    count += 1
