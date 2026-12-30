"""Leaving fields out of a struct's constructor doesn't hide a mistake in the call: a
misspelled field and a cast that isn't registered stay errors, in native simulation
and in elaboration."""

import os
import sys
import tempfile

INST_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.abspath(os.path.join(INST_DIR, "..", "..", ".."))
sys.path.insert(0, SRC_DIR)

import PY_TO_LOGIC  # noqa: E402
from pypeline import NamedTuple, struct, uint8_t  # noqa: E402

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


@struct
class config_t(NamedTuple):
    gain: uint8_t
    offset: uint8_t


def _elaborate(call):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "design.py")
        with open(path, "w") as f:
            f.write(DESIGN.format(call=call))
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
        lambda: _elaborate("config_t(offst=n)"),
        PY_TO_LOGIC.ElaborationError,
        "has no field 'offst'",
    )


def test_unregistered_cast():
    _check_refused(
        lambda: config_t(uint8_t(1)),
        TypeError,
        "missing 1 required positional argument",
    )
    _check_refused(
        lambda: _elaborate("config_t(n)"),
        PY_TO_LOGIC.ElaborationError,
        "No cast registered",
    )


if __name__ == "__main__":
    test_misspelled_field()
    test_unregistered_cast()
    print("struct_field_left_out_error_test: PASS")
