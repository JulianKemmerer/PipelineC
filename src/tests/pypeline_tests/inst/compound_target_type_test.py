"""Known issue #359: a value of another type written to an array or struct target
is accepted by elaboration.

An array or struct target takes only a value of its own type. Each form below
should stop elaboration with an error naming the target and its type (and the
value's type, when the value is an array):

- an array of another length, assigned to a local or returned (#359's report):
  elaboration passes, and GHDL rejects the VHDL ("type of element not
  compatible with the expected type");
- a plain integer written to an array or struct local, an initializer, an
  array-typed element, a struct field, a Reg or a return value: elaboration
  passes, VHDL generation exits with "Cant support this assignment in vhdl?",
  and native simulation raises a TypeError or AttributeError at a later read
  of the target, which names neither the write nor its type.

Each test parses one form in process (PY_TO_LOGIC.PARSE_FILE) and asserts the
error. Registered in known_issues_tests.py as compound_target_type_known_issue
with expect_fail=True: the module exits nonzero while the bug is present.
Inventory: issues_inventory.md#issue-359
"""

import sys
import tempfile
from pathlib import Path
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import PY_TO_LOGIC

_HEADER = """
from pypeline import *

@struct
class pair_t(NamedTuple):
    lo: uint4_t
    hi: uint4_t

@struct
class holder_t(NamedTuple):
    arr: uint4_t[3]
    pair: pair_t

"""

_MAIN = """
@MAIN
def top(data: uint4_t, narrow: uint2_t[4]) -> uint4_t:
"""

# Helper functions for the return forms, each given only to the form that calls it,
# so no other form's parse stops on them.
_WIDEN = """
@hw_func
def widen(narrow: uint2_t[4]) -> uint2_t[16]:
    return narrow
"""

_ZEROS = """
@hw_func
def zeros(x: uint4_t) -> uint4_t[3]:
    return 0
"""


def _assert_rejected(body, *names, helper=""):
    """Parse `body` as top's statements, after `helper`'s functions; the error
    must name every one of `names`."""
    with tempfile.TemporaryDirectory() as tmp:
        design = Path(tmp) / "compound_target_type_form.py"
        design.write_text(_HEADER + helper + _MAIN + body)
        with TestCase().assertRaises(PY_TO_LOGIC.ElaborationError) as caught:
            PY_TO_LOGIC.PARSE_FILE(str(design))
    message = str(caught.exception)
    missing = [name for name in names if name not in message]
    assert not missing, f"error does not name {missing}: {message}"


def test_shorter_array_assigned_to_a_local_is_rejected():
    _assert_rejected(
        """
    wide: uint2_t[16] = narrow
    return wide[15]
""",
        "'wide'",
        "uint2_t[16]",
        "uint2_t[4]",
    )


def test_shorter_array_returned_is_rejected():
    _assert_rejected(
        """
    wide: uint2_t[16] = widen(narrow)
    return wide[15]
""",
        "widen",
        "uint2_t[16]",
        "uint2_t[4]",
        helper=_WIDEN,
    )


def test_integer_assigned_to_an_array_local_is_rejected():
    _assert_rejected(
        """
    x: uint4_t[3]
    x = 0
    return x[1]
""",
        "'x'",
        "uint4_t[3]",
    )


def test_integer_initializing_an_array_is_rejected():
    _assert_rejected(
        """
    y: uint4_t[3] = 0
    return y[1]
""",
        "'y'",
        "uint4_t[3]",
    )


def test_integer_assigned_to_an_array_element_is_rejected():
    # make_serializer's and make_deserializer's zero writes, before they used
    # a zero-initialized local, with an array element type.
    _assert_rejected(
        """
    a: uint4_t[2][3]
    a[1] = 0
    return a[1][2]
""",
        "a[1]",
        "uint4_t[3]",
    )


def test_integer_assigned_to_a_struct_local_is_rejected():
    _assert_rejected(
        """
    s: pair_t
    s = 0
    return s.hi
""",
        "'s'",
        "pair_t",
    )


def test_integer_assigned_to_a_struct_field_is_rejected():
    _assert_rejected(
        """
    h: holder_t
    h.pair = 0
    return h.pair.hi
""",
        "h.pair",
        "pair_t",
    )


def test_integer_assigned_to_an_array_register_is_rejected():
    _assert_rejected(
        """
    r: Reg[uint4_t[3]]
    r = 0
    return r[1]
""",
        "'r'",
        "uint4_t[3]",
    )


def test_integer_returned_as_an_array_is_rejected():
    _assert_rejected(
        """
    got: uint4_t[3] = zeros(data)
    return got[1]
""",
        "zeros",
        "uint4_t[3]",
        helper=_ZEROS,
    )


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
