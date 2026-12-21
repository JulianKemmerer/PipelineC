# pyright: reportInvalidTypeForm=none
"""Definition-site hard error for a half-declared interface port.

A port's two halves share the port's name -- the feedforward half on one side of
a hw_func's signature (an argument or a return field), the reverse half on the
other. Declaring one without the other is (almost) always an unfinished port,
so `@hw_func` raises `InterfacePortError` at decoration time.

The one legitimate lone-half shape -- an intentional valid-only / data-only
stream (data + valid, no backpressure) -- is not an exception carved out of
this check: it is built as a genuinely one-directional type
(`stream.make_stream_t(...)` / `axi.make_axis_t(...)`, whose derived feedback
half is `None`), so it is exempt by construction, the same way any other
one-directional `@interface` is. The hard error at composition time (an
interface function instantiating a module and leaving its reverse half
undriven) is a separate, pre-existing check -- see `interface_mixing_rules_test.py`.
"""
import sys, os, warnings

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
from pypeline import (
    hw_func,
    struct,
    NamedTuple,
    Feedback,
    uint1_t,
    uint8_t,
    uint16_t,
    InterfacePortError,
)
from interface import interface
from interface_func import make_hw_func_from_interface_func
from stream import make_stream_interface, make_stream_t


@interface
class chan_if_t(NamedTuple):
    data: uint8_t
    valid: uint1_t
    ready: Feedback[uint1_t]


# a one-directional (feedforward-only) interface: a single half IS complete
@interface
class oneway_if_t(NamedTuple):
    data: uint8_t
    valid: uint1_t


assert oneway_if_t.fb_t is None  # no reverse half exists


def _expect_error(build):
    try:
        build()
    except InterfacePortError as e:
        return str(e)
    raise AssertionError("expected InterfacePortError, none was raised")


def test_lone_feedforward_half_errors():
    """An input port's feedforward half in the args, but no reverse half in the
    return -- the exact 'forgot the other half' shape. (The plain `uint8_t`
    output is not an interface, so `stream_in` is the only port here.)"""

    def build():
        @hw_func
        def m(stream_in: chan_if_t.fwd_t) -> uint8_t:  # no `stream_in` fb returned
            return stream_in.data

    msg = _expect_error(build)
    assert "stream_in" in msg
    assert "feedforward" in msg and "reverse" in msg  # present + missing named
    assert "return field" in msg  # the missing half's side is pointed out
    assert "make_stream_t" in msg  # the valid-only route is named


def test_lone_reverse_half_errors():
    """A bare reverse half with no forward -- backpressure for a stream that
    isn't there. Almost always a real bug, so it errors too."""

    def build():
        @struct
        class lone_rev_t(NamedTuple):
            stream_out: chan_if_t.fb_t  # reverse half, but no forward half anywhere

        @hw_func
        def m(x: uint8_t) -> lone_rev_t:
            o: lone_rev_t
            o.stream_out.ready = 1
            return o

    msg = _expect_error(build)
    assert "stream_out" in msg and "reverse" in msg and "feedforward" in msg
    assert "argument" in msg  # the missing forward half belongs on the arg side


def test_first_lone_half_errors():
    """A function that leaves *both* an input and an output port half-declared
    raises on the first one found -- confirming the check runs, not that both
    are enumerated (a hard error stops at the first problem)."""

    def build():
        @struct
        class two_lone_t(NamedTuple):
            stream_out: chan_if_t.fwd_t  # output port fwd half, no fb arg -> lone

        @hw_func
        def m(stream_in: chan_if_t.fwd_t) -> two_lone_t:  # input fwd half, no fb ret -> lone
            o: two_lone_t
            o.stream_out = stream_in
            return o

    msg = _expect_error(build)
    assert "stream_in" in msg or "stream_out" in msg


def test_complete_port_is_silent():
    """Both halves present (input port: fwd arg + fb return) -- no error."""

    @struct
    class ok_t(NamedTuple):
        stream_in: chan_if_t.fb_t
        stream_out: chan_if_t.fwd_t

    @hw_func
    def m(stream_in: chan_if_t.fwd_t, stream_out: chan_if_t.fb_t) -> ok_t:
        o: ok_t
        o.stream_out = stream_in
        o.stream_in.ready = stream_out.ready
        return o


def test_one_directional_interface_is_silent():
    """A feedforward-only interface has no reverse half to pair, so a lone
    forward half is complete and must not error."""

    @hw_func
    def m(x: oneway_if_t.fwd_t) -> oneway_if_t.fwd_t:
        return x


def test_plain_signals_are_silent():
    """A hw_func with no interface types at all never errors."""

    @hw_func
    def m(a: uint8_t, b: uint8_t) -> uint8_t:
        return a + b


def test_valid_only_stream_is_silent():
    """The structural escape hatch: a lone port typed as a genuinely
    one-directional valid-only stream (`make_stream_t`, no reverse half at
    all) never errors, in place of the old suppressible warning."""

    plain_t = make_stream_t(uint8_t)

    @struct
    class vonly_t(NamedTuple):
        stream_out: plain_t

    @hw_func
    def m(stream_in: plain_t) -> vonly_t:
        o: vonly_t
        o.stream_out = stream_in
        return o


# Two stream interfaces of different payloads, and a twin of the first: a
# second make_stream_interface call with the same payload type.
byte_if_t = make_stream_interface(uint8_t)
byte_twin_if_t = make_stream_interface(uint8_t)
word_if_t = make_stream_interface(uint16_t)


def test_halves_of_two_interfaces_error():
    """An argument and a return field of one name holding halves of two
    different interfaces are not one port, though each side alone looks like
    half of a port."""

    def build():
        @struct
        class two_ifs_t(NamedTuple):
            x_if: word_if_t.fb_t

        @hw_func
        def m(x_if: byte_if_t.fwd_t) -> two_ifs_t:
            o: two_ifs_t
            o.x_if.ready = 1
            return o

    msg = _expect_error(build)
    assert "'x_if'" in msg and "two interfaces" in msg
    assert "uint8_t" in msg and "uint16_t" in msg  # both written types named


def test_same_payload_interfaces_pair():
    """Interfaces compare by their halves' type names, so the halves of two
    make_stream_interface calls with one payload type pair."""

    @struct
    class twins_t(NamedTuple):
        x_if: byte_twin_if_t.fb_t

    @hw_func
    def m(x_if: byte_if_t.fwd_t) -> twins_t:
        o: twins_t
        o.x_if.ready = 1
        return o


def test_one_half_on_both_sides_errors():
    """The same half as the argument and the return field: one port can't
    hold it twice, and the error says so instead of asking for a half that
    is already declared."""

    def build():
        @struct
        class same_half_t(NamedTuple):
            x_if: byte_if_t.fwd_t

        @hw_func
        def m(x_if: byte_if_t.fwd_t) -> same_half_t:
            o: same_half_t
            o.x_if = x_if
            return o

    msg = _expect_error(build)
    assert "'x_if'" in msg and "both its argument and its return field" in msg


def test_array_port_dimensions_must_match():
    """An array port's halves have the same dimensions: a scalar against an
    array, and two different lengths, are both errors."""
    for arg_t, ret_t, arg_text, ret_text in (
        (byte_if_t.fb_t, byte_if_t.fwd_t[2], "_t as an argument", "_t[2] as a"),
        (byte_if_t.fb_t[3], byte_if_t.fwd_t[2], "_t[3] as an argument", "_t[2] as a"),
    ):

        def build():
            @struct
            class fan_t(NamedTuple):
                x_if: ret_t

            @hw_func
            def m(x_if: arg_t) -> fan_t:
                o: fan_t
                return o

        msg = _expect_error(build)
        assert "'x_if'" in msg and "same dimensions" in msg
        assert arg_text in msg and ret_text in msg


def test_two_dimensional_lone_half_errors():
    """A port half in a 2-D array is checked like a scalar or 1-D one: alone,
    it is a half-declared port."""

    def build():
        @hw_func
        def m(x_if: chan_if_t.fwd_t[2][2]) -> uint8_t:
            return x_if[0][0].data

    msg = _expect_error(build)
    assert "'x_if'" in msg and "declares only its feedforward half" in msg


def test_port_names_without_if_warn():
    """Naming lint: a name holding an interface or a port half, at any array
    depth, warns unless it ends in '_if'; names that do are silent. Covered:
    a hw_func argument, a struct field (here a field of an argument struct,
    which is no port of its own), an @interface field (an interface, an array
    of them, a half in a Feedback[...]) and an interface function's
    parameter. Each name warns once: a port's return field where its struct
    is declared, its argument only when no return field has its name; an
    @interface's field where the @interface is declared, not again in its
    derived halves or in an @interface nesting it; an interface function's
    parameter, not again in the module generated from it."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")

        @struct
        class carried_t(NamedTuple):
            carried: byte_if_t.fwd_t
            carried_if: byte_if_t.fb_t

        @struct
        class named_t(NamedTuple):
            x_if: byte_if_t.fb_t
            y: byte_if_t.fb_t[2]

        @interface
        class outer_if_t(NamedTuple):
            inner: byte_if_t
            chans: byte_if_t[2][2]
            back: Feedback[byte_if_t.fb_t]
            plain_if: byte_if_t

        @interface
        class outer2_if_t(NamedTuple):
            nested_if: outer_if_t

        @hw_func
        def m(
            x_if: byte_if_t.fwd_t,
            y: byte_if_t.fwd_t[2],
            c: carried_t,
            z: oneway_if_t.fwd_t,
        ) -> named_t:
            o: named_t
            return o

        @struct
        class pass_t(NamedTuple):
            stream_in_if: byte_if_t.fb_t
            stream_out_if: byte_if_t.fwd_t

        @hw_func
        def pass_on(
            stream_in_if: byte_if_t.fwd_t, stream_out_if: byte_if_t.fb_t
        ) -> pass_t:
            o: pass_t
            o.stream_in_if.ready = stream_out_if.ready
            o.stream_out_if = stream_in_if
            return o

        def wiring(w: byte_if_t) -> byte_if_t:
            p = pass_on(w)
            return p.stream_out_if

        make_hw_func_from_interface_func(wiring)

    texts = [str(w.message) for w in caught]
    flagged = sorted(t.split("'")[3] for t in texts if "does not end in '_if'" in t)
    assert flagged == ["back", "carried", "chans", "inner", "w", "y", "z"], texts


if __name__ == "__main__":
    test_lone_feedforward_half_errors()
    test_lone_reverse_half_errors()
    test_first_lone_half_errors()
    test_complete_port_is_silent()
    test_one_directional_interface_is_silent()
    test_plain_signals_are_silent()
    test_valid_only_stream_is_silent()
    test_halves_of_two_interfaces_error()
    test_same_payload_interfaces_pair()
    test_one_half_on_both_sides_errors()
    test_array_port_dimensions_must_match()
    test_two_dimensional_lone_half_errors()
    test_port_names_without_if_warn()
    print("OK: def-site interface-half pairing hard error behaves correctly")
