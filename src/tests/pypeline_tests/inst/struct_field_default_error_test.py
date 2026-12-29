"""`@struct` and `@interface` refuse a field default other than 0, by exception type
and message, and accept every way to write a 0 default."""

import os
import sys

INST_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.abspath(os.path.join(INST_DIR, "..", "..", ".."))
INCLUDE_DIR = os.path.abspath(os.path.join(SRC_DIR, "..", "include", "pypeline"))
sys.path[:0] = [SRC_DIR, INCLUDE_DIR]

from interface import interface  # noqa: E402
from pypeline import (  # noqa: E402
    Feedback,
    NamedTuple,
    char_t,
    enum,
    int8_t,
    struct,
    uint1_t,
    uint8_t,
)


@enum
class state_t:
    IDLE = 0
    BUSY = 1


@struct
class point_t(NamedTuple):
    x: uint8_t
    y: uint8_t


def _declare(decorator, field_t, default):
    class config_t(NamedTuple):
        first: uint8_t
        gain: field_t = default

    return decorator(config_t)


REFUSED = [
    (uint8_t, 5),
    (int8_t, -1),
    (uint1_t, True),
    (state_t, state_t.BUSY),
    (uint8_t[2], [0, 1]),
    (char_t[4], "ab"),
    (point_t, point_t(x=0, y=3)),
    (uint8_t, None),
]
ACCEPTED = [
    (uint8_t, 0),
    (uint1_t, False),
    (state_t, state_t.IDLE),
    (uint8_t[2], [0, 0]),
    (char_t[4], ""),
    (point_t, point_t(x=0, y=0)),
]


def test_refused():
    for name, decorator in (("@struct", struct), ("@interface", interface)):
        for field_t, default in REFUSED:
            try:
                _declare(decorator, field_t, default)
            except TypeError as e:
                msg = str(e)
                for part in (f"{name} 'config_t' field 'gain'", repr(default), "is 0"):
                    assert part in msg, f"{part!r} is not in: {msg}"
            else:
                raise AssertionError(f"{name} accepted the default {default!r}")


def test_accepted():
    for decorator in (struct, interface):
        for field_t, default in ACCEPTED:
            _declare(decorator, field_t, default)


def test_interface_feedback_field():
    class bus_if_t(NamedTuple):
        data: uint8_t
        ready: Feedback[uint1_t] = 1

    try:
        interface(bus_if_t)
    except TypeError as e:
        assert "@interface 'bus_if_t' field 'ready'" in str(e), e
    else:
        raise AssertionError("@interface accepted a default on a Feedback field")


if __name__ == "__main__":
    test_refused()
    test_accepted()
    test_interface_feedback_field()
    print("struct_field_default_error_test: PASS")
