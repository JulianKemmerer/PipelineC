# pyright: reportInvalidTypeForm=none
"""Known issue: raw-mode native simulation (--mode raw, SIM_RAW_INTS) crashes
on struct and array locals that strict and loose modes run.

Raw mode skips _TypedAnnAssignRewriter, which zero-initializes a declaration
without a value and turns a field or element write into a whole-value update.
Without it a bare `o: pair_t`, `arr: uint8_t[4]` or `unset: uint8_t` binds no
name (UnboundLocalError), and a field write to a NamedTuple struct raises
AttributeError. Library code uses the first form: make_stream_fifo's
stream_fifo declares `o: stream_fifo_t`, so raw mode can't run a design that
calls it. The rewriter also lowers unpacking onto fields (`o.lo, o.hi = ...`),
the port form of INTRF_ASSIGN and the shorter hs_*(o, X_if) form, which raw
mode leaves to Python too; their tests start from a valued local, so each
fails on its own form.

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
sys.path.insert(
    0,
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..",
        "..",
        "..",
        "..",
        "include",
        "pypeline",
    ),
)

import pypeline

pypeline.SIM_STRICT_ARITH = False
pypeline.SIM_RAW_INTS = True

from pypeline import (  # noqa: E402
    INTRF_ASSIGN,
    NamedTuple,
    hs_xfer,
    hw_func,
    sim_call,
    struct,
    uint1_t,
    uint8_t,
)
from stream import make_stream_interface  # noqa: E402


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


u8_if_t = make_stream_interface(uint8_t)


@struct
class relay_t(NamedTuple):
    in_if: u8_if_t.fb_t
    out_if: u8_if_t.fwd_t


def _relay_zero():
    return relay_t(
        in_if=u8_if_t.fb_t(ready=0),
        out_if=u8_if_t.fwd_t(stream=u8_if_t.stream_t(data=0, valid=0)),
    )


@hw_func
def valued_struct_unpack_fields(x: uint8_t) -> pair_t:
    o: pair_t = pair_t(lo=1, hi=2)
    o.lo, o.hi = x, x + 1
    return o


@hw_func
def intrf_assign_port(in_if: u8_if_t.fwd_t, out_if: u8_if_t.fb_t) -> relay_t:
    o: relay_t = _relay_zero()
    INTRF_ASSIGN(o.out_if, in_if)
    return o


@struct
class took_t(NamedTuple):
    in_if: u8_if_t.fb_t
    took: uint1_t


@hw_func
def shorter_hs_xfer(in_if: u8_if_t.fwd_t) -> took_t:
    o: took_t = took_t(in_if=u8_if_t.fb_t(ready=1), took=0)
    return took_t(in_if=o.in_if, took=hs_xfer(o, in_if))


def _fwd(data, valid):
    return u8_if_t.fwd_t(stream=u8_if_t.stream_t(data=data, valid=valid))


def test_unpacking_onto_struct_fields_updates_the_value():
    r = sim_call(valued_struct_unpack_fields, 3)
    assert (int(r.lo), int(r.hi)) == (3, 4), r


def test_intrf_assign_port_connects_both_directions():
    r = sim_call(intrf_assign_port, _fwd(5, 1), u8_if_t.fb_t(ready=1))
    got = (int(r.out_if.stream.data), int(r.out_if.stream.valid), int(r.in_if.ready))
    assert got == (5, 1, 1), r


def test_shorter_hs_xfer_reads_the_paired_field():
    assert int(sim_call(shorter_hs_xfer, _fwd(5, 1)).took) == 1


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
