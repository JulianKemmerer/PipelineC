# pyright: reportInvalidTypeForm=none
"""Keyword calls bind to the correct ports in native and VHDL simulation.

Without keyword binding, a call can leave an input undriven and fail much
later in duplicate-submodule collapsing. Issue #423 left the binding broken
when a parameter's Python name differed from its VHDL port name. Weighted
results make swapped inputs observable for both the plain and renamed cases.
"""

from pypeline import MAIN, Reg, hw_func, sim_assert, sim_finish, sim_print, uint8_t


@hw_func
def weighted_sum(a: uint8_t, b: uint8_t, c: uint8_t) -> uint8_t:
    return (a << 2) + (b << 1) + c


@hw_func
def renamed_weighted_sum(
    report: uint8_t, value_: uint8_t = 2, c: uint8_t = 1
) -> uint8_t:
    return (report << 2) + (value_ << 1) + c


@hw_func
def kw_in_order(x: uint8_t, y: uint8_t, z: uint8_t) -> uint8_t:
    return weighted_sum(a=x, b=y, c=z)


@hw_func
def kw_reversed(x: uint8_t, y: uint8_t, z: uint8_t) -> uint8_t:
    return weighted_sum(c=z, a=x, b=y)


@hw_func
def kw_mixed(x: uint8_t, y: uint8_t, z: uint8_t) -> uint8_t:
    return weighted_sum(x, c=z, b=y)


def make_adder(offset):
    @hw_func
    def add(_value: uint8_t) -> uint8_t:
        return _value + offset

    return add


add_nine = make_adder(9)


@MAIN(50.0)
def check_keyword_calls():
    cycle: Reg[uint8_t]
    x: uint8_t = 3 + cycle
    y: uint8_t = 2 + cycle
    z: uint8_t = 1 + cycle

    in_order = kw_in_order(x, y, z)
    reversed_order = kw_reversed(x, y, z)
    mixed = kw_mixed(x, y, z)
    # report maps to report_v and value_ maps to value in VHDL.
    renamed = renamed_weighted_sum(c=z, value_=y, report=x)
    defaulted = renamed_weighted_sum(x, c=z)
    closure = add_nine(_value=z)

    expected: uint8_t = 17 + 7 * cycle
    expected_default: uint8_t = 17 + 5 * cycle
    expected_closure: uint8_t = 10 + cycle
    sim_assert(in_order == expected, "all keywords in declaration order")
    sim_assert(reversed_order == expected, "all keywords in a different order")
    sim_assert(mixed == expected, "positional prefix followed by keywords")
    sim_assert(renamed == expected, "explicitly supplied renamed keywords")
    sim_assert(defaulted == expected_default, "omitted renamed keyword default")
    sim_assert(closure == expected_closure, "renamed keyword in a factory callee")
    sim_print(
        f"{in_order} {reversed_order} {mixed} {renamed} {defaulted} {closure}",
        debug=True,
    )
    if cycle == 1:
        sim_finish()
    cycle += 1
