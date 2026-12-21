# pyright: reportInvalidTypeForm=none
"""Error tests of hs_*, hs_wave, INTRF_ASSIGN and unpacking onto fields: each form
elaboration rejects (PY_TO_LOGIC.PARSE_FILE of a generated design), then the forms
native simulation rejects, with the same messages where both check a form.

- test_elab_hs_errors / test_native_hs_errors: operands hs_* doesn't take (a bare
  stream, a wire without .stream, a wide ready, two forward halves, a wrong count),
  hs_wave's prefix and count, and the shorter form `hs_*(o, X_if)` naming a field
  the struct doesn't have.
- test_elab_intrf_assign_errors / test_native_intrf_assign_errors: argument forms,
  interfaces that differ, feedback halves, a wire driven from a port, and an
  instance's output as the source.
- test_elab_unpack_errors / test_native_unpack_errors: a count that doesn't match
  the targets.

The signals hs_wave records are checked by waves_test.py (waves_design.py).
"""

import os
import sys
import tempfile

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

import PY_TO_LOGIC
import pypeline
from pypeline import (
    INTRF_ASSIGN,
    Feedback,
    Input,
    NamedTuple,
    Wire,
    hs_idle,
    hs_stall,
    hs_waiting,
    hs_wave,
    hs_xfer,
    hw_func,
    make_reset,
    sim_call,
    sim_reset,
    struct,
    uint1_t,
    uint4_t,
    uint8_t,
    uint16_t,
)
from interface import interface
from stream import make_stream_interface

INST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(INST_DIR, "..", "..", ".."))
INCLUDE_DIR = os.path.abspath(os.path.join(REPO_ROOT, "..", "include", "pypeline"))

_HEADER = f"""
import sys
sys.path.insert(0, {REPO_ROOT!r})
sys.path.insert(0, {INCLUDE_DIR!r})
from typing import NamedTuple
from pypeline import (
    INTRF_ASSIGN, MAIN, Feedback, Input, NamedTuple, Wire,
    hs_idle, hs_stall, hs_waiting, hs_wave, hs_xfer, hw_func,
    make_reset, struct, uint1_t, uint4_t, uint8_t, uint16_t,
)
from interface import interface
from stream import make_stream_interface

u8_if_t = make_stream_interface(uint8_t)
u16_if_t = make_stream_interface(uint16_t)

@interface
class wide_ready_if_t(NamedTuple):
    stream: u8_if_t.stream_t
    ready: Feedback[uint4_t]

@interface
class no_stream_if_t(NamedTuple):
    tag: uint8_t
    ready: Feedback[uint1_t]

@struct
class bad_port_holder_t(NamedTuple):
    other_if: uint8_t

w_u8_if: Wire[u8_if_t]
w_u16_if: Wire[u16_if_t]
w_wide_if: Wire[wide_ready_if_t]
w_nostream_if: Wire[no_stream_if_t]
rst: Input[uint1_t] = make_reset()
"""


def _expect_elab_error(
    body_src, tag, *expected_substrings, exc_types=(PY_TO_LOGIC.ElaborationError,)
):
    src = _HEADER + "\n" + body_src
    with tempfile.NamedTemporaryFile("w", suffix=f"_{tag}.py", delete=False) as tf:
        tf.write(src)
        path = tf.name
    try:
        try:
            PY_TO_LOGIC.PARSE_FILE(path)
        except exc_types as exc:
            msg = str(exc)
            for sub in expected_substrings:
                assert sub in msg, f"{tag}: expected {sub!r} in {msg!r}"
            return
        raise AssertionError(f"{tag}: expected {exc_types}, but PARSE_FILE succeeded")
    finally:
        if os.path.exists(path):
            os.unlink(path)


def test_elab_hs_errors():
    _expect_elab_error(
        """
@MAIN(reset=rst)
def m() -> uint1_t:
    s: u8_if_t.stream_t
    return hs_xfer(s)
""",
        "single_arg_non_wire",
        "expects a Wire[stream_if_t]",
    )
    _expect_elab_error(
        """
@MAIN(reset=rst)
def m() -> uint1_t:
    return hs_xfer(w_nostream_if)
""",
        "wire_missing_stream",
        "stream interface with .stream and .ready",
    )
    _expect_elab_error(
        """
@MAIN(reset=rst)
def m() -> uint1_t:
    return hs_xfer(w_wide_if)
""",
        "wire_wide_ready",
        "1-bit (uint1_t)",
    )
    _expect_elab_error(
        """
@MAIN(reset=rst)
def m() -> uint1_t:
    return hs_xfer(w_u8_if, w_u8_if)
""",
        "two_arg_wire",
        "takes 1 argument, not 2",
    )
    _expect_elab_error(
        """
@struct
class pair_t(NamedTuple):
    in_if: u8_if_t.fb_t

@MAIN(reset=rst)
def m(in_if: u8_if_t.fwd_t) -> pair_t:
    o: pair_t
    x: uint1_t = hs_stall(in_if, in_if)
    o.in_if.ready = x
    return o
""",
        "fwd_plus_fwd",
        "incompatible handshake operands",
    )
    _expect_elab_error(
        """
@struct
class pair_t(NamedTuple):
    in_if: u8_if_t.fb_t

@MAIN(reset=rst)
def m(in_if: u8_if_t.fwd_t) -> pair_t:
    o: pair_t
    other: bad_port_holder_t
    o.in_if.ready = hs_waiting(other, in_if)
    return o
""",
        "shorter_port_missing_field",
        "has no port field 'in_if'",
    )
    _expect_elab_error(
        """
@MAIN(reset=rst)
def m() -> uint1_t:
    s: u8_if_t.stream_t
    bad_ready: uint4_t = 1
    return hs_idle(s, bad_ready)
""",
        "non_1bit_ready",
        "1-bit (uint1_t)",
    )
    _expect_elab_error(
        """
@MAIN(reset=rst)
def m() -> uint1_t:
    return hs_xfer(uint1_t(1), uint4_t(1))
""",
        "non_1bit_pair",
        "1-bit (uint1_t)",
    )
    _expect_elab_error(
        """
@MAIN(reset=rst)
def m() -> uint1_t:
    x: uint1_t = hs_wave("/bad", w_u8_if)
    return x
""",
        "hs_wave_as_value",
        "hs_wave",
        exc_types=(PY_TO_LOGIC.ElaborationError, pypeline.SimOnlyCallSiteError),
    )


def test_elab_intrf_assign_errors():
    _expect_elab_error(
        """
@MAIN(reset=rst)
def m():
    INTRF_ASSIGN(w_u8_if)
""",
        "intrf_assign_arity",
        "expects exactly 2 positional arguments",
    )
    _expect_elab_error(
        """
@MAIN(reset=rst)
def m():
    INTRF_ASSIGN(dst=w_u16_if, src=w_u8_if)
""",
        "intrf_assign_kwargs",
        "expects exactly 2 positional arguments",
    )
    _expect_elab_error(
        """
@MAIN(reset=rst)
def m() -> uint1_t:
    x: uint1_t = INTRF_ASSIGN(w_u8_if, w_u8_if)
    return x
""",
        "intrf_assign_as_expr",
        "INTRF_ASSIGN",
    )
    _expect_elab_error(
        """
w_b_u8_if: Wire[u8_if_t]
@MAIN(reset=rst)
def m():
    INTRF_ASSIGN(w_u16_if, w_b_u8_if)
""",
        "intrf_assign_mismatch_wire",
        "same @interface",
    )
    _expect_elab_error(
        """
@struct
class bad_out_t(NamedTuple):
    out_if: u16_if_t.fwd_t
    in_if: u8_if_t.fb_t

@MAIN(reset=rst)
def m(in_if: u8_if_t.fwd_t, out_if: u16_if_t.fb_t) -> bad_out_t:
    o: bad_out_t
    INTRF_ASSIGN(o.out_if, in_if)
    return o
""",
        "intrf_assign_mismatch_port",
        "same @interface",
    )
    _expect_elab_error(
        """
@struct
class relay_t(NamedTuple):
    in_if: u8_if_t.fb_t
    out_if: u8_if_t.fwd_t

@MAIN(reset=rst)
def m(in_if: u8_if_t.fwd_t, out_if: u8_if_t.fb_t) -> relay_t:
    o: relay_t
    INTRF_ASSIGN(o.in_if, out_if)
    return o
""",
        "intrf_assign_fb_halves",
        "expects forward halves or Wire",
    )
    _expect_elab_error(
        """
@struct
class relay_t(NamedTuple):
    in_if: u8_if_t.fb_t

@MAIN(reset=rst)
def m(in_if: u8_if_t.fwd_t) -> relay_t:
    o: relay_t
    INTRF_ASSIGN(w_u8_if, in_if)
    return o
""",
        "intrf_assign_wire_from_port",
        "cannot infer return struct",
    )
    _expect_elab_error(
        """
@struct
class sub_t(NamedTuple):
    in_if: u8_if_t.fb_t
    out_if: u8_if_t.fwd_t

@hw_func
def sub(in_if: u8_if_t.fwd_t, out_if: u8_if_t.fb_t) -> sub_t:
    o: sub_t
    INTRF_ASSIGN(o.out_if, in_if)
    return o

@MAIN(reset=rst)
def m(in_if: u8_if_t.fwd_t, out_if: u8_if_t.fb_t) -> sub_t:
    o: sub_t
    r = sub(in_if, out_if)
    INTRF_ASSIGN(o.out_if, r.out_if)
    return o
""",
        "intrf_assign_inst_output_src",
        "not an instance output field",
    )


def test_elab_unpack_errors():
    _expect_elab_error(
        """
@struct
class pair8_t(NamedTuple):
    a: uint8_t
    b: uint8_t

@MAIN(reset=rst)
def m(x: uint8_t) -> pair8_t:
    o: pair8_t
    o.a, o.b = x, x, x
    return o
""",
        "unpack_count",
        "cannot unpack 3 value(s) into 2 target(s)",
    )


def _expect_native_error(exc_types, fn, tag, *expected_substrings):
    sim_reset()
    try:
        fn()
    except exc_types as exc:
        msg = str(exc)
        for sub in expected_substrings:
            assert sub in msg, f"{tag}: expected {sub!r} in {msg!r}"
        return
    raise AssertionError(f"{tag}: expected {exc_types}, succeeded")


w1_native: Wire[make_stream_interface(uint8_t)]
w2_native: Wire[make_stream_interface(uint16_t)]

u8_if_t = make_stream_interface(uint8_t)
u16_if_t = make_stream_interface(uint16_t)
s = u8_if_t.stream_t(data=1, valid=1)
fwd = u8_if_t.fwd_t(stream=s)
fb = u8_if_t.fb_t(ready=1)


@struct
class relay_t(NamedTuple):
    in_if: u8_if_t.fb_t
    out_if: u8_if_t.fwd_t


def test_native_hs_errors():
    w_a = u8_if_t.wire_t(stream=s, ready=1)
    _expect_native_error(
        TypeError,
        lambda: hs_xfer(s),
        "native_single_arg_non_wire",
        "Wire[stream_if_t]",
    )
    _expect_native_error(
        TypeError,
        lambda: hs_xfer(w_a, w_a),
        "native_unrewritten_struct",
        "Wire[stream_if_t]",
    )
    _expect_native_error(
        TypeError,
        lambda: hs_stall(fwd, fwd),
        "native_fwd_fwd",
        "incompatible handshake operands",
    )
    _expect_native_error(
        TypeError,
        lambda: hs_waiting(s, uint4_t(1)),
        "native_wide_ready",
        "1-bit",
    )
    _expect_native_error(
        TypeError,
        lambda: hs_idle(fwd),
        "native_single_arg_fwd",
        "Wire[stream_if_t]",
    )
    _expect_native_error(
        TypeError,
        lambda: hs_wave(123, fwd, fb),
        "native_wave_bad_prefix",
        "string prefix",
    )
    _expect_native_error(
        TypeError,
        lambda: hs_wave("/ok"),
        "native_wave_arity",
        "1 or 2",
    )

    # The shorter form names a field the struct doesn't have
    @struct
    class holder_t(NamedTuple):
        other_if: uint8_t

    @struct
    class ready_t(NamedTuple):
        in_if: u8_if_t.fb_t

    @hw_func
    def short_missing(in_if: u8_if_t.fwd_t) -> ready_t:
        o: ready_t
        other: holder_t
        o.in_if.ready = hs_waiting(other, in_if)
        return o

    _expect_native_error(
        TypeError,
        lambda: sim_call(short_missing, fwd),
        "native_shorter_port_missing_field",
        "has no port field 'in_if'",
    )
    sim_reset()


def test_native_intrf_assign_errors():
    @struct
    class out_t(NamedTuple):
        in_if: u8_if_t.fb_t

    # The forms with a wire, which _GlobalWireRewriter lowers
    @hw_func
    def bad_mismatch():
        INTRF_ASSIGN(w2_native, w1_native)

    @hw_func
    def bad_wire_port(in_if: u8_if_t.fwd_t) -> out_t:
        o: out_t
        INTRF_ASSIGN(w1_native, in_if)
        return o

    _expect_native_error(
        TypeError,
        lambda: sim_call(bad_mismatch),
        "native_intrf_assign_mismatch",
        "same @interface",
    )
    _expect_native_error(
        TypeError,
        lambda: sim_call(bad_wire_port, fwd),
        "native_intrf_assign_wire_port",
        "cannot infer return struct",
    )

    # The port form, which _TypedAnnAssignRewriter lowers: the same forms and
    # messages as test_elab_intrf_assign_errors
    @struct
    class mixed_t(NamedTuple):
        in_if: u8_if_t.fb_t
        out_if: u16_if_t.fwd_t

    @hw_func
    def port_mismatch(in_if: u8_if_t.fwd_t, out_if: u16_if_t.fb_t) -> mixed_t:
        o: mixed_t
        INTRF_ASSIGN(o.out_if, in_if)
        return o

    @hw_func
    def port_fb_halves(in_if: u8_if_t.fwd_t, out_if: u8_if_t.fb_t) -> relay_t:
        o: relay_t
        INTRF_ASSIGN(o.in_if, out_if)
        return o

    @hw_func
    def port_relay(in_if: u8_if_t.fwd_t, out_if: u8_if_t.fb_t) -> relay_t:
        o: relay_t
        INTRF_ASSIGN(o.out_if, in_if)
        return o

    @hw_func
    def port_inst_src(in_if: u8_if_t.fwd_t, out_if: u8_if_t.fb_t) -> relay_t:
        o: relay_t
        r = port_relay(in_if, out_if)
        INTRF_ASSIGN(o.out_if, r.out_if)
        return o

    _expect_native_error(
        TypeError,
        lambda: sim_call(port_mismatch, fwd, u16_if_t.fb_t(ready=1)),
        "native_intrf_assign_mismatch_port",
        "same @interface",
    )
    _expect_native_error(
        TypeError,
        lambda: sim_call(port_fb_halves, fwd, fb),
        "native_intrf_assign_fb_halves",
        "expects forward halves or Wire",
    )
    _expect_native_error(
        TypeError,
        lambda: sim_call(port_inst_src, fwd, fb),
        "native_intrf_assign_inst_output_src",
        "not an instance output field",
    )
    sim_reset()


def test_native_unpack_errors():
    # Python's own count check, as elaboration's "cannot unpack" error
    @struct
    class pair8_t(NamedTuple):
        a: uint8_t
        b: uint8_t

    @hw_func
    def unpack_count(x: uint8_t) -> pair8_t:
        o: pair8_t
        o.a, o.b = x, x, x
        return o

    _expect_native_error(
        ValueError,
        lambda: sim_call(unpack_count, 1),
        "native_unpack_count",
        "too many values to unpack",
    )
    sim_reset()


if __name__ == "__main__":
    test_elab_hs_errors()
    test_elab_intrf_assign_errors()
    test_elab_unpack_errors()
    test_native_hs_errors()
    test_native_intrf_assign_errors()
    test_native_unpack_errors()
    print("handshake_syntax_error_test: PASS")
