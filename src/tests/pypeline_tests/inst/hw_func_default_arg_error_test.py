# pyright: reportInvalidTypeForm=none
"""An @hw_func call that omits an argument with no usable default is an
ElaborationError naming the argument (#386).

PY_TO_LOGIC.FuncElaborator._elab_call fills an omitted input from the callee's
Python signature default (hw_func_default_arg_design.py). With no default, or a
default that is not an int or str constant, it stops with an error naming the
argument instead of the KeyError in trimming that an undriven input caused. The
error names the Python parameter even when its port was renamed: `report` is a
VHDL reserved word, so its port is `report_v`.

Registered in elab_introspect: each design is written to a temp dir and parsed
in process with PY_TO_LOGIC.PARSE_FILE, with no synthesis.
"""

import os
import sys
import tempfile
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", ".."))

import PY_TO_LOGIC as py  # noqa: E402
import SYN  # noqa: E402

TMP = tempfile.mkdtemp(prefix="hw_func_default_arg_error_")
SYN.SYN_OUTPUT_DIRECTORY = os.path.join(TMP, "syn_out")


def _parse_error(name, callee_params):
    path = os.path.join(TMP, name + "_design.py")
    with open(path, "w") as fh:
        fh.write(
            textwrap.dedent(
                f"""\
                from pypeline import MAIN, hw_func, uint1_t, uint8_t


                @hw_func
                def callee(data: uint8_t, {callee_params}) -> uint8_t:
                    return data


                @MAIN(50.0)
                def top(x: uint8_t) -> uint8_t:
                    return callee(x)
                """
            )
        )
    try:
        py.PARSE_FILE(path)
    except py.ElaborationError as e:
        return str(e)
    raise AssertionError("a call with an omitted argument elaborated")


def test_omitted_argument_without_default_is_an_elaboration_error():
    msg = _parse_error("no_default", "rst: uint1_t")
    for part in ("call to 'callee'", "missing argument 'rst'", "has no default"):
        assert part in msg, (part, msg)
    print("test_omitted_argument_without_default_is_an_elaboration_error PASS")


def test_omitted_argument_with_non_constant_default_is_an_elaboration_error():
    msg = _parse_error("none_default", "rst: uint1_t = None")
    for part in (
        "call to 'callee'",
        "missing argument 'rst'",
        "default that is not an int or str constant",
    ):
        assert part in msg, (part, msg)
    print(
        "test_omitted_argument_with_non_constant_default_is_an_elaboration_error PASS"
    )


def test_omitted_renamed_argument_error_names_the_python_parameter():
    msg = _parse_error("renamed_no_default", "report: uint1_t")
    for part in ("call to 'callee'", "missing argument 'report'", "has no default"):
        assert part in msg, (part, msg)
    print("test_omitted_renamed_argument_error_names_the_python_parameter PASS")


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
