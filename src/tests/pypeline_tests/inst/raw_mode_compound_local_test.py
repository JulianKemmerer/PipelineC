# pyright: reportInvalidTypeForm=none
"""Raw-mode native simulation (--mode raw, SIM_RAW_INTS) runs struct, array and
bare locals with the hardware's answer, as strict and loose modes do.

Raw mode skips the width casts only: _TypedAnnAssignRewriter still
zero-initializes a declaration without a value, turns a field or element write
into a whole-value update and lowers unpacking onto fields and the port form of
INTRF_ASSIGN. make_stream_fifo's stream_fifo declares `o: stream_fifo_t`.

SIM_RAW_INTS is read at @hw_func decoration time, so this module sets it
before defining its functions.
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
    char_t,
    hw_func,
    sim_call,
    struct,
    uint8_t,
)
from interface import interface  # noqa: E402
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


@interface
class pair_if_t(NamedTuple):
    a_if: u8_if_t
    b_if: u8_if_t


@struct
class partial_relay_t(NamedTuple):
    in_if: pair_if_t.fb_t
    out_if: pair_if_t.fwd_t


@hw_func
def intrf_assign_parts(
    in_if: pair_if_t.fwd_t, out_if: pair_if_t.fb_t
) -> partial_relay_t:
    o: partial_relay_t
    INTRF_ASSIGN(o.out_if.a_if, in_if.a_if)
    for name in ("b_if",):
        INTRF_ASSIGN(o.out_if[name], in_if[name])
    return o


def test_intrf_assign_parts_connect_in_raw_mode():
    incoming = pair_if_t.fwd_t(a_if=_fwd(11, 1), b_if=_fwd(22, 1))
    ready = pair_if_t.fb_t(a_if=u8_if_t.fb_t(ready=1), b_if=u8_if_t.fb_t(ready=0))
    r = sim_call(intrf_assign_parts, incoming, ready)
    assert (int(r.out_if.a_if.stream.data), int(r.out_if.b_if.stream.data)) == (11, 22)
    assert (int(r.in_if.a_if.ready), int(r.in_if.b_if.ready)) == (1, 0)


@hw_func
def dynamic_field_store(x: uint8_t) -> pair_t:
    o: pair_t
    for k in ("lo", "hi"):
        o[k] = x
    return o


@hw_func
def string_array_store(x: uint8_t) -> char_t[4]:
    s: char_t[4] = "ab"
    s[1] = x
    return s


@hw_func
def string_assigned_later(x: uint8_t) -> uint8_t:
    s: uint8_t[4]
    s = "ab"
    s[1] = x
    return s[0] + s[1] + s[3]


@hw_func
def scalar_no_cast(x: uint8_t) -> uint8_t:
    y: uint8_t = x
    return y


def _fwd(data, valid):
    return u8_if_t.fwd_t(stream=u8_if_t.stream_t(data=data, valid=valid))


def test_unpacking_onto_struct_fields_updates_the_value():
    r = sim_call(valued_struct_unpack_fields, 3)
    assert (int(r.lo), int(r.hi)) == (3, 4), r


def test_intrf_assign_port_connects_both_directions():
    r = sim_call(intrf_assign_port, _fwd(5, 1), u8_if_t.fb_t(ready=1))
    got = (int(r.out_if.stream.data), int(r.out_if.stream.valid), int(r.in_if.ready))
    assert got == (5, 1, 1), r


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


def test_method_receiver_write_happens_once():
    real, writes = pypeline._sim_lens_set, []

    def spy(obj, path, value):
        writes.append(list(path))
        pypeline._sim_lens_set = real  # don't record its own recursion
        try:
            return real(obj, path, value)
        finally:
            pypeline._sim_lens_set = spy

    pypeline._sim_lens_set = spy
    try:
        # A method's sim body binds _sim_lens_set when it is decorated.
        @struct
        class spied_t(NamedTuple):
            x: uint8_t
            y: uint8_t

            def move(self, dx: uint8_t):
                self.x += dx

            def swap_fields(self):
                self.x, self.y = self.y, self.x

        @hw_func
        def spied_write(x: uint8_t) -> spied_t:
            p: spied_t = spied_t(x=1, y=2)
            p.move(x)
            p.swap_fields()
            return p

        writes.clear()
        r = sim_call(spied_write, 3)
    finally:
        pypeline._sim_lens_set = real
    # A second wrap of an already lowered write would add a [] path.
    assert writes == [["x"], ["x"], ["y"]], writes
    assert (int(r.x), int(r.y)) == (2, 4), r


def test_dynamic_field_store_is_not_truncated():
    r = sim_call(dynamic_field_store, 300)
    assert (r.lo, r.hi) == (300, 300), r


def test_string_value_becomes_the_arrays_elements():
    r = sim_call(string_array_store, 65)
    assert [int(c) for c in r] == [97, 65, 0, 0], r
    assert sim_call(string_assigned_later, 1) == 98


def test_scalar_local_is_not_cast():
    r = sim_call(scalar_no_cast, 300)
    assert (type(r), r) == (int, 300), r


@hw_func
def raw_reversed_slice(x: uint8_t) -> uint8_t:
    o: pair_t = pair_t(lo=x, hi=0)
    return o.lo[0:7]


def test_raw_field_reverses_low_first_slice():
    assert sim_call(raw_reversed_slice, 0x12) == 0x48


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
