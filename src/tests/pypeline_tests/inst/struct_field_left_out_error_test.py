"""Leaving fields out of a struct's constructor doesn't hide a mistake in the call: a
misspelled field, a field given twice, too many values and a cast that isn't registered
are errors, in native simulation and in elaboration. The fields left out count as
written: another function can't drive them on a global wire."""

import os
import sys
import tempfile

INST_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.abspath(os.path.join(INST_DIR, "..", "..", ".."))
sys.path.insert(0, SRC_DIR)

import PY_TO_LOGIC
from pypeline import NamedTuple, struct, uint8_t

DESIGN = """
from pypeline import *


@struct
class config_t(NamedTuple):
    gain: uint8_t
    offset: uint8_t


@MAIN
def main(n: uint8_t) -> config_t:
    return {call}
"""

TWO_WRITERS_DESIGN = """
from pypeline import *


@struct
class config_t(NamedTuple):
    gain: uint8_t
    offset: uint8_t


config: Wire[config_t]


@MAIN
def write_offset(n: uint8_t):
    config.offset = n


@MAIN
def write_config(n: uint8_t):
    config = config_t(gain=n)


@MAIN
def read_config() -> config_t:
    return config
"""


@struct
class config_t(NamedTuple):
    gain: uint8_t
    offset: uint8_t


def _elaborate(design):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "design.py")
        with open(path, "w") as f:
            f.write(design)
        PY_TO_LOGIC.PARSE_FILE(path)


def _check_refused(call, error, expected):
    try:
        call()
    except error as e:
        assert expected in str(e), f"{expected!r} is not in: {e}"
    else:
        raise AssertionError(f"no error with {expected!r}")


def test_misspelled_field():
    _check_refused(
        lambda: config_t(offst=1), TypeError, "unexpected keyword argument 'offst'"
    )
    _check_refused(
        lambda: _elaborate(DESIGN.format(call="config_t(offst=n)")),
        PY_TO_LOGIC.ElaborationError,
        "has no field 'offst'",
    )


def test_field_given_twice():
    message = "config_t() got multiple values for field 'gain'"
    _check_refused(lambda: config_t(1, gain=2), TypeError, message)
    _check_refused(
        lambda: _elaborate(DESIGN.format(call="config_t(n, gain=2)")),
        PY_TO_LOGIC.ElaborationError,
        message,
    )


def test_too_many_values():
    message = "config_t() has 2 fields, but is given 3 positional values"
    _check_refused(lambda: config_t(1, 2, 3), TypeError, message)
    _check_refused(
        lambda: _elaborate(DESIGN.format(call="config_t(n, 2, 3)")),
        PY_TO_LOGIC.ElaborationError,
        message,
    )


def test_unregistered_cast():
    _check_refused(
        lambda: config_t(uint8_t(1)),
        TypeError,
        "missing 1 required positional argument",
    )
    _check_refused(
        lambda: _elaborate(DESIGN.format(call="config_t(n)")),
        PY_TO_LOGIC.ElaborationError,
        "No cast registered",
    )


def test_overlapping_global_writers():
    _check_refused(
        lambda: _elaborate(TWO_WRITERS_DESIGN),
        PY_TO_LOGIC.ElaborationError,
        "Global Wire 'config' has multiple writer functions with overlapping",
    )


if __name__ == "__main__":
    test_misspelled_field()
    test_field_given_twice()
    test_too_many_values()
    test_unregistered_cast()
    test_overlapping_global_writers()
    print("struct_field_left_out_error_test: PASS")
