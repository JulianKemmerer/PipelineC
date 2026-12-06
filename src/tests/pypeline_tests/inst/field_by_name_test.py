"""In-process diagnostics and global wire ownership for field by name."""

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
    left: uint8_t
    right: uint8_t

packet_wire: Wire[pair_t]
"""


def _parse(dir_path, source):
    design = Path(dir_path) / "field_by_name_design.py"
    design.write_text(_HEADER + source)
    return PY_TO_LOGIC.PARSE_FILE(str(design))


def test_invalid_field_calls_name_the_source_expression():
    for statement, diagnostic in (
        ("return arg[field]", r"field name known at elaboration.*field"),
        ("arg[field] = 2", r"field name known at elaboration.*field"),
        ("return arg[1]", r"field name known at elaboration.*1"),
        ("return arg['missing']", r"pair_t.*has no field 'missing'"),
        ("packet_wire['missing'] = 2", r"pair_t.*has no field 'missing'"),
    ):
        with (
            tempfile.TemporaryDirectory() as tmp,
            TestCase().assertRaisesRegex(PY_TO_LOGIC.ElaborationError, diagnostic),
        ):
            _parse(
                tmp,
                f"\n@MAIN\ndef top(arg: pair_t, field: uint8_t) -> uint8_t:\n"
                f"    {statement}\n"
                + (
                    "    return arg.left\n"
                    if not statement.startswith("return")
                    else ""
                ),
            )


def test_named_subscript_only_writer_does_not_get_readback():
    with tempfile.TemporaryDirectory() as tmp:
        state = _parse(
            tmp,
            """
@MAIN
def writer(enable: uint1_t):
    if enable:
        packet_wire['left'] = 7

@MAIN
def reader() -> uint8_t:
    return packet_wire['left']
""",
        )
    writer = state.global_wire_access["packet_wire"]["writer"]
    assert writer.writes and not writer.reads
    assert writer.driven == frozenset({("left",)})
    assert writer.readback is None


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
