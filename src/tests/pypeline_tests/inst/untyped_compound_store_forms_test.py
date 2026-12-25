"""In native simulation a store through a struct or array local bound without
an annotation gives the value, or the error, that the same store through a
typed local gives (issue #438).

These forms have no hardware to compare against: elaboration rejects the
errors, a slice of an array and a tuple row. A store into a plain Python list
or tuple keeps Python's own semantics.
"""

import functools
import importlib.util
import os
import sys
import tempfile

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
sys.path.insert(0, os.path.abspath(SRC))

import pypeline
from pypeline import sim_call

DESIGN = """
from typing import NamedTuple

from pypeline import *

RESULT = []

@struct
class rec_t(NamedTuple):
    value: uint8_t

@hw_func
def store(a: uint8_t) -> uint8_t:
    {source}
    {binding}
    {statement}
    RESULT.append((x, src))
    return a
"""


def _run(source, binding, statement):
    with tempfile.TemporaryDirectory(prefix="untyped_compound_store_") as tmpdir:
        path = os.path.join(tmpdir, "design.py")
        with open(path, "w") as f:
            f.write(DESIGN.format(source=source, binding=binding, statement=statement))
        spec = importlib.util.spec_from_file_location("untyped_store_design", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        try:
            sim_call(module.store, 1)
        except (AttributeError, TypeError, ValueError) as e:
            return type(e), str(e)
        x, src = module.RESULT[0]
        return _plain(x), _plain(src)


def _plain(value):
    if isinstance(value, pypeline.CharArray):
        return "chars", str(value)
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return int(value) if isinstance(value, int) else value


@functools.cache
def _both(ctype, init, statement):
    source = f"src: {ctype} = {init}"
    return (
        _run(source, "x = src", statement),
        _run(source, f"x: {ctype} = src", statement),
    )


BYTE_GRID = ("uint8_t[2][2]", "[[1, 2], [3, 4]]")
CHAR_GRID = ("char_t[2][2]", '["ab", "cd"]')


def test_rows_and_elements_are_cast_like_typed():
    for array, statement, row in (
        (CHAR_GRID, 'x[0] = "xy"', ("chars", "xy")),
        (CHAR_GRID, 'x[0] = "q"', ("chars", "q")),
        (BYTE_GRID, 'x[0] = "xy"', [120, 121]),
        (BYTE_GRID, "x[0] = (300, 400)", [44, 144]),
        (BYTE_GRID, "x[0] = [300, a + 400]", [44, 145]),
    ):
        untyped, typed = _both(*array, statement)
        assert untyped == typed, (statement, untyped, typed)
        assert untyped[0][0] == row, (statement, untyped)
        assert untyped[0] != untyped[1], (statement, untyped)


def test_bad_values_raise_like_typed():
    for array, statement, error, message in (
        (("uint8_t[2]", "[1, 2]"), 'x[0] = "x"', TypeError, "use ord('x')"),
        (("char_t[2]", '"ab"'), 'x[0] = "x"', TypeError, "use ord('x')"),
        (CHAR_GRID, 'x[0][0] = "x"', TypeError, "use ord('x')"),
        (BYTE_GRID, 'x[0][0] = "x"', TypeError, "use ord('x')"),
        (CHAR_GRID, 'x[0] = "xyz"', ValueError, "exceeds array size 2"),
        (BYTE_GRID, "x[0] = 3", TypeError, "not iterable"),
    ):
        for kind, got in zip(("untyped", "typed"), _both(*array, statement)):
            assert got[0] is error and message in got[1], (statement, kind, got)


def test_array_slice_stores_raise():
    grid = ("uint8_t[2][4]", "[[1, 2, 3, 4], [5, 6, 7, 8]]")
    for statement in (
        "x[0:1] = [[9, 9, 9, 9]]",
        "x[0][1:2] = [20, 30]",
        "x[0][1:2] += [20]",
        "x[0:1][0] = [9, 9, 9, 9]",
        "x[0][1:2][0] = 9",
        "x[0][3:0] = 0",
    ):
        untyped, typed = _both(*grid, statement)
        assert typed[0] is TypeError, (statement, typed)
        assert untyped[0] is TypeError, (statement, untyped)
        assert "slice store" in untyped[1], (statement, untyped)


def test_misspelled_field_raises_like_typed():
    for statement in ("x.valeu = 1", 'x["valeu"] = 1', "x.valeu += 1"):
        untyped, typed = _both("rec_t", "rec_t(value=a)", statement)
        assert untyped[0] is AttributeError, (statement, untyped)
        if statement == "x.valeu = 1":
            assert untyped == typed, (statement, untyped, typed)


def test_element_without_a_ctype():
    untyped = _run("src = [SimVal(1)]", "x = src", "x[0] = 2")
    assert untyped == ([2], [1]), untyped


def test_plain_python_values_keep_python_semantics():
    for init, statement, expected in (
        ("[0, 0, 0, 0]", "x[1:3] = [7, 7]", [0, 7, 7, 0]),
        ("[0, 0, 0, 0]", "x[::2] = [5, 5]", [5, 0, 5, 0]),
        ("[[0, 0]]", "x[0][::2] = [5]", [[5, 0]]),
        ("[[0, 0]]", "x[0:1][0] = [9]", [[0, 0]]),
        ("[[0], [0]]", "x[0:2][1][0] = 3", [[0], [3]]),
        ("([0], 1)", "x[0][0] = 4", [[4], 1]),
    ):
        got = _run(f"src = {init}", "x = src", statement)
        assert got == (expected, expected), (statement, got)


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
