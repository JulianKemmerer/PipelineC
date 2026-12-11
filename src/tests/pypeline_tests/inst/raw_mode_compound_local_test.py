# pyright: reportInvalidTypeForm=none
"""Known issue: raw-mode native simulation (--mode raw, SIM_RAW_INTS) crashes
on struct and array locals that strict and loose modes run.

Raw mode skips _TypedAnnAssignRewriter, which zero-initializes a declaration
without a value and turns a field or element write into a whole-value update.
Without it a bare `o: pair_t`, `arr: uint8_t[4]` or `unset: uint8_t` binds no
name (UnboundLocalError), and a field write to a NamedTuple struct raises
AttributeError. Library code uses the first form: make_stream_fifo's
stream_fifo declares `o: stream_fifo_t`, so raw mode can't run a design that
calls it.

SIM_RAW_INTS is read at @hw_func decoration time, so this module sets it
before defining its functions. Each test asserts the hardware's answer for
one form. Registered in known_issues_tests.py with expect_fail=True: the
module exits nonzero while the bug is present (XFAIL).
"""

import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)

import pypeline

pypeline.SIM_STRICT_ARITH = False
pypeline.SIM_RAW_INTS = True

from pypeline import NamedTuple, hw_func, sim_call, struct, uint8_t  # noqa: E402


@struct
class pair_t(NamedTuple):
    lo: uint8_t
    hi: uint8_t


@hw_func
def bare_struct_field_write(x: uint8_t) -> pair_t:
    o: pair_t
    o.lo = x
    return o


@hw_func
def valued_struct_field_write(x: uint8_t) -> pair_t:
    o: pair_t = pair_t(lo=1, hi=2)
    o.lo = x
    return o


@hw_func
def bare_array_element_write(x: uint8_t) -> uint8_t:
    arr: uint8_t[4]
    arr[1] = x
    return arr[1] + arr[0]


@hw_func
def bare_scalar_read(x: uint8_t) -> uint8_t:
    unset: uint8_t
    return unset + x


@hw_func
def valued_struct_named_field_write(x: uint8_t) -> pair_t:
    o: pair_t = pair_t(lo=1, hi=2)
    o["lo"] = x
    return o


def test_struct_local_named_field_write_updates_the_value():
    r = sim_call(valued_struct_named_field_write, 3)
    assert (int(r.lo), int(r.hi)) == (3, 2), r


def test_bare_struct_local_is_zero_initialized():
    r = sim_call(bare_struct_field_write, 3)
    assert (int(r.lo), int(r.hi)) == (3, 0), r


def test_struct_local_field_write_updates_the_value():
    r = sim_call(valued_struct_field_write, 3)
    assert (int(r.lo), int(r.hi)) == (3, 2), r


def test_bare_array_local_is_zero_initialized():
    assert int(sim_call(bare_array_element_write, 3)) == 3


def test_bare_scalar_local_is_zero_initialized():
    assert int(sim_call(bare_scalar_read, 3)) == 3


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
