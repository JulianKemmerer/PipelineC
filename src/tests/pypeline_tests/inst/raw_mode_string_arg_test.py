# pyright: reportInvalidTypeForm=none
"""A string passed to or returned from a hardware function in raw-mode native
simulation (--mode raw, SIM_RAW_INTS) becomes the array's elements, as in
strict and loose modes and in hardware (issue #476).

Raw mode's hw_func wrapper converts no arguments or results, so the callee
gets the Python string: s[0] is 'a', not 97, a comparison with it is silently
false, and an element past the string's end or a store into it raises.

SIM_RAW_INTS is read at @hw_func decoration time, so this module sets it
before defining its functions.

Registered in known_issues_tests.py.
"""

import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)

import pypeline

pypeline.SIM_STRICT_ARITH = False
pypeline.SIM_RAW_INTS = True

from pypeline import (  # noqa: E402
    NamedTuple,
    char_t,
    hw_func,
    sim_call,
    struct,
    uint1_t,
    uint8_t,
)


@struct
class name_t(NamedTuple):
    text: char_t[4]

    def starts_like(self, s: char_t[4]) -> uint1_t:
        return self.text[0] == s[0]


@hw_func
def starts_with_a(s: char_t[4]) -> uint1_t:
    return s[0] == 97


@hw_func
def bytes_start_with_a(s: uint8_t[4]) -> uint1_t:
    return s[0] == 97


@hw_func
def is_padded(s: char_t[4]) -> uint1_t:
    return s[3] == 0


@hw_func
def set_second(s: char_t[4], x: uint8_t) -> char_t[4]:
    s[1] = x
    return s


@hw_func
def ab_text(x: uint8_t) -> char_t[4]:
    return "ab"


@hw_func
def positional_argument(x: uint8_t) -> uint1_t:
    return starts_with_a("ab")


@hw_func
def keyword_argument(x: uint8_t) -> uint1_t:
    return starts_with_a(s="ab")


@hw_func
def byte_array_argument(x: uint8_t) -> uint1_t:
    return bytes_start_with_a("ab")


@hw_func
def padding_read(x: uint8_t) -> uint1_t:
    return is_padded("ab")


@hw_func
def parameter_store(x: uint8_t) -> char_t[4]:
    return set_second("ab", x)


@hw_func
def method_argument(x: uint8_t) -> uint1_t:
    n: name_t
    n.text[0] = x
    return n.starts_like("ab")


@hw_func
def returned_string(x: uint8_t) -> uint1_t:
    s = ab_text(x)
    return s[0] == 97


def test_positional_argument():
    assert sim_call(positional_argument, 0) == 1


def test_keyword_argument():
    assert sim_call(keyword_argument, 0) == 1


def test_byte_array_argument():
    assert sim_call(byte_array_argument, 0) == 1


def test_padding_read():
    assert sim_call(padding_read, 0) == 1


def test_parameter_store():
    r = sim_call(parameter_store, 65)
    assert [int(c) for c in r] == [97, 65, 0, 0], r


def test_method_argument():
    assert sim_call(method_argument, 97) == 1


def test_returned_string():
    assert sim_call(returned_string, 0) == 1


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
