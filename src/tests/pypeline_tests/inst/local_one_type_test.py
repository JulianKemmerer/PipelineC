"""Known issue: binding or declaring a local with a second type is not rejected.

A local has one type: its first annotation, or the type of the value first
bound to it. A struct value of another type can't be converted, and a
declaration must repeat the local's type, so each form below should stop
elaboration with an error naming the local and both types:

- a struct local bound to another struct type: elaboration stops, but the
  error names only the first struct's internal name and the missing field;
- a scalar local declared again with another width: accepted, and the
  hardware uses the new type;
- a struct local declared again with another struct type: elaboration passes,
  and VHDL generation exits with "Cant support this assignment in vhdl?".

Each test parses one form in process (PY_TO_LOGIC.PARSE_FILE) and asserts the
error. Registered in known_issues_tests.py as local_one_type_errors_known_issue
with expect_fail=True: the module exits nonzero while the bug is present. The
forms that simulate wrongly are in inst/local_one_type_design.py. Inventory:
issues_inventory.md#45-425i425-a-local-declared-again-does-not-start-fresh-and-a-binding-of-another-type-is-not-rejected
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
    lo: uint8_t
    hi: uint8_t

@struct
class other_t(NamedTuple):
    another: uint16_t

@MAIN
def top(data: uint8_t) -> uint16_t:
"""


def _assert_rejected(body, *names):
    """Parse `body` as top's statements; the error must name every one of `names`."""
    with tempfile.TemporaryDirectory() as tmp:
        design = Path(tmp) / "local_one_type_form.py"
        design.write_text(_HEADER + body)
        with TestCase().assertRaises(PY_TO_LOGIC.ElaborationError) as caught:
            PY_TO_LOGIC.PARSE_FILE(str(design))
    message = str(caught.exception)
    missing = [name for name in names if name not in message]
    assert not missing, f"error does not name {missing}: {message}"


def test_binding_another_struct_type_is_rejected():
    _assert_rejected(
        """
    result = pair_t(lo=data, hi=data)
    result = other_t(another=data)
    return result.another
""",
        "'result'",
        "pair_t",
        "other_t",
    )


def test_declaring_a_scalar_again_with_another_type_is_rejected():
    _assert_rejected(
        """
    count: uint4_t = uint4_t(data)
    count: uint8_t = data
    return count
""",
        "'count'",
        "uint4_t",
        "uint8_t",
    )


def test_declaring_a_struct_again_with_another_type_is_rejected():
    _assert_rejected(
        """
    record: pair_t = pair_t(lo=data, hi=data)
    record: other_t = other_t(another=data)
    return record.another
""",
        "'record'",
        "pair_t",
        "other_t",
    )


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
