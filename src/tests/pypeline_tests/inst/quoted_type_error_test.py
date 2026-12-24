"""A hardware type written as a string (`x: "uint8_t"`) is an error (issue #461).

Each form is refused where it is written, naming what has the quoted type and the
text. Without that, some built (a misspelled `y: "uint8"` too), some gave an unrelated
error, and native simulation cast to none of them. pypeline raises QuotedTypeError
when the design's module runs, which native simulation and elaboration both start
with, so `_refused` checks both. Python runs a function with no decorator as it is, so
only elaboration refuses those forms (`_refused_by_elaboration`).

A string is legal where it is no hardware type: the annotations of host Python code,
and every annotation under `from __future__ import annotations`, where Python makes
them strings. A type that is quoted there is refused like anywhere else.

Registered in elab_introspect: the designs are written to a temp dir and parsed in
process with PY_TO_LOGIC.PARSE_FILE, with no synthesis.
"""

import os
import runpy
import sys
import tempfile
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "..", "include", "pypeline"))

import PY_TO_LOGIC as py  # noqa: E402
import SYN  # noqa: E402
import pypeline  # noqa: E402

TMP = tempfile.mkdtemp(prefix="quoted_type_error_")
SYN.SYN_OUTPUT_DIRECTORY = os.path.join(TMP, "syn_out")
FUTURE = "from __future__ import annotations\n"
_count = 0


def _design(source, future=False):
    """Write `source` as a design module of its own, returning its path."""
    global _count
    _count += 1
    path = os.path.join(TMP, f"quoted_{_count}_design.py")
    with open(path, "w") as f:
        f.write(FUTURE if future else "")
        f.write("from pypeline import *\n")
        f.write(textwrap.dedent(source))
    return path


def _error(run, path):
    try:
        run(path)
    except (pypeline.QuotedTypeError, py.ElaborationError) as e:
        return e
    raise AssertionError(f"{run.__name__} accepted {path}")


def _check(error, what, text):
    assert f"{what} is the string {text!r}, not a type" in str(error), error


def _refused(source, what, text):
    for future in (False, True):
        path = _design(source, future)
        error = _error(runpy.run_path, path)
        assert isinstance(error, pypeline.QuotedTypeError), repr(error)
        _check(error, what, text)
        _check(_error(py.PARSE_FILE, path), what, text)


def _refused_by_elaboration(source, what, text):
    for future in (False, True):
        _check(_error(py.PARSE_FILE, _design(source, future)), what, text)


def test_a_parameter():
    source = """
        @struct
        class point_t(NamedTuple):
            x: uint8_t

        @MAIN(50.0)
        def top(p: "point_t") -> uint8_t:
            return p.x
        """
    _refused(source, "the type of parameter 'p' of 'top'", "point_t")


def test_a_return_type():
    source = """
        @MAIN(50.0)
        def top(x: uint8_t) -> "uint8_t[2]":
            return [x, x]
        """
    _refused(source, "the return type of 'top'", "uint8_t[2]")


def test_a_function_with_no_decorator():
    source = """
        def helper(x: "uint8_t") -> uint8_t:
            return x

        @MAIN(50.0)
        def top(x: uint8_t) -> uint8_t:
            return helper(x)
        """
    _refused_by_elaboration(source, "the type of parameter 'x' of 'helper'", "uint8_t")


def test_a_local():
    # A misspelled type, which built with no error
    source = """
        @MAIN(50.0)
        def top(x: uint8_t) -> uint8_t:
            y: "uint8" = x
            return y
        """
    _refused(source, "the type of local 'y'", "uint8")


def test_a_local_of_a_function_with_no_decorator():
    source = """
        def helper(x: uint8_t) -> uint8_t:
            y: "uint8_t" = x
            return y

        @MAIN(50.0)
        def top(x: uint8_t) -> uint8_t:
            return helper(x)
        """
    _refused_by_elaboration(source, "the type of local 'y'", "uint8_t")


def test_a_type_in_brackets():
    for kind in ("Reg", "Feedback"):
        source = f"""
            @MAIN(50.0)
            def top(x: uint8_t) -> uint8_t:
                y: {kind}["uint8_t"]
                z: uint8_t = y
                y = x
                return z
            """
        _refused(source, f"T in {kind}[T]", "uint8_t")
    for kind in ("Wire", "Input", "Output"):
        source = f"""
            w: {kind}["uint8_t"]

            @MAIN(50.0)
            def top(x: uint8_t) -> uint8_t:
                return x
            """
        _refused(source, f"T in {kind}[T]", "uint8_t")
    source = """
        q: Fifo["uint8_t"] = global_fifo(16)

        @MAIN(50.0)
        def top(x: uint8_t) -> uint8_t:
            return x
        """
    _refused(source, "T in Fifo[T]", "uint8_t")


def test_a_global_declaration():
    source = """
        w: "Wire[uint8_t]"

        @MAIN(50.0)
        def top(x: uint8_t):
            w = x
        """
    _refused(source, "the type of global 'w'", "Wire[uint8_t]")


def test_a_struct_or_interface_field():
    source = """
        @struct
        class point_t(NamedTuple):
            x: "uint8_t"
        """
    _refused(source, "the type of @struct 'point_t' field 'x'", "uint8_t")
    source = """
        from interface import interface

        @interface
        class link_if(NamedTuple):
            data: uint8_t
            ready: "Feedback[uint1_t]"
        """
    _refused(
        source, "the type of @interface 'link_if' field 'ready'", "Feedback[uint1_t]"
    )


def test_a_struct_method():
    source = """
        @struct
        class point_t(NamedTuple):
            x: uint8_t

            def plus(self, other: "point_t") -> uint8_t:
                return self.x + other.x
        """
    _refused(source, "the type of parameter 'other' of 'plus'", "point_t")


def test_a_type_passed_to_a_factory():
    source = """
        from stream import make_stream_t
        bytes_t = make_stream_t("uint8_t")
        """
    _refused(source, "the type of @struct 'stream_t' field 'data'", "uint8_t")
    source = """
        def make(elem_t):
            @hw_func
            def f(x: elem_t) -> uint8_t:
                return x
            return f

        f8 = make("uint8_t")
        """
    _refused(source, "the type of parameter 'x' of 'f'", "uint8_t")


def test_host_python_annotations_may_be_strings():
    source = """
        class Config:
            step = 3

        def step_of(config: "Config", scale: "int" = 1) -> "int":
            return config.step * scale

        limit: "int | None" = None
        unknown: "NotImportedHere" = None
        STEP = step_of(Config())

        @MAIN(50.0)
        def top(x: uint8_t) -> uint8_t:
            return x + STEP
        """
    for future in (False, True):
        path = _design(source, future)
        runpy.run_path(path)
        py.PARSE_FILE(path)


def test_a_half_port_is_rejected_under_the_future_import():
    # The check for a port's other half reads the parameter types (issue #467)
    source = """
        from stream import make_stream_interface
        byte_if = make_stream_interface(uint8_t)

        @hw_func
        def half(a_if: byte_if.fwd_t) -> uint8_t:
            return a_if.stream.data
        """
    for future in (False, True):
        try:
            runpy.run_path(_design(source, future))
        except pypeline.InterfacePortError as e:
            assert "interface port 'a_if'" in str(e), e
        else:
            raise AssertionError(f"accepted a half port (future import: {future})")


def test_a_lost_factory_variable_asks_for_hw_func():
    # Python keeps no value for elem_t once make() returns
    source = """
        def make(elem_t):
            def f(x: elem_t) -> uint8_t:
                return x
            return f

        f8 = make(uint8_t)

        @MAIN(50.0)
        def top(x: uint8_t) -> uint8_t:
            return f8(x)
        """
    py.PARSE_FILE(_design(source))
    message = str(_error(py.PARSE_FILE, _design(source, future=True)))
    assert "'elem_t' in the annotation of 'x'" in message, message
    assert "Decorate 'f' with @hw_func" in message, message


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
